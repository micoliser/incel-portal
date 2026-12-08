from datetime import date
from uuid import UUID, uuid4

from django.conf import settings
from django.db.models import Count, Q, TextField
from django.db.models.functions import Cast
from django.http import HttpResponse
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from audit import log_audit
from audit.actions import AuditAction
from common.exceptions import Conflict, ServiceUnavailable
from common.pagination import StandardPagination, paginate
from common.params import bool_param, choice_param, date_param, int_param
from common.storage import file_suffix, presigned_download_url, s3_client
from common.viewsets import GenericViewSet, ListModelMixin, RetrieveModelMixin

from . import access, export, review, services
from .models import HotelDetails, OtherServiceDetails, RequestEvent, Service, ServiceRequest, TicketDetails, VisaDetails
from .serializers import (
    CommentSerializer,
    EvidenceUploadSerializer,
    ReasonSerializer,
    RequestEventSerializer,
    ReviewAllSerializer,
    ReviewDaySerializer,
    ServiceRequestDetailSerializer,
    ServiceRequestListSerializer,
)
from .validation import EVIDENCE_MAX_BYTES, EVIDENCE_TYPES, SERIALIZERS


def _token(value):
    """The form's client_token as a UUID, or None (a bad one is reported by the serializer)."""
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


class CanViewRequests(BasePermission):
    def has_permission(self, request, _view):
        return access.can_view_requests(request.user)


def awaiting(user):
    """Requests at a stage this user approves (per service), not their own."""
    condition = Q()
    involved = access.involvement(user)
    for service in Service.values:
        for stage in ('first', 'final'):
            if access.can_approve(user, stage, service, involved=involved):
                condition |= Q(service=service, approval_stage=stage)
    if not condition:
        return ServiceRequest.objects.none()
    return ServiceRequest.objects.filter(condition, status=ServiceRequest.Status.PENDING_APPROVAL).exclude(submitted_by=user)


DETAILS = ('ticket', 'visa', 'hotel', 'other_service', 'package')
PEOPLE = ('relationship_manager', 'referrer')


class ServiceRequestViewSet(ListModelMixin, RetrieveModelMixin, GenericViewSet):
    """Every request, for everyone involved. Creating goes through each
    service's own endpoint (`tickets`, `visas`, `hotels`, `other-services`);
    changes are the actions below."""

    permission_classes = [IsAuthenticated, CanViewRequests]
    pagination_class = StandardPagination
    lookup_value_converter = 'uuid'

    def get_queryset(self):
        # Only the services this user is involved in (and their own requests):
        # any other request is "not found", whether listed, opened or acted on.
        visible = ServiceRequest.objects.filter(access.visible_condition(self.request.user))
        if self.action != 'list':
            # Opening or acting on a request ignores the list's filters.
            return visible.select_related('submitted_by', 'client', *PEOPLE, *DETAILS).prefetch_related(
                'decisions__decided_by', 'components',
            )
        params = self.request.query_params
        queryset = visible & awaiting(self.request.user) if bool_param(params, 'awaiting_me') else visible
        queryset = queryset.select_related('submitted_by', *DETAILS)
        search = (params.get('search') or '').strip()
        if search:
            # Every passenger, applicant and guest, not only the first one in the
            # title: each list is searched as text (["OKAFOR/NGOZI MRS", ...]).
            queryset = queryset.annotate(
                passenger_text=Cast('ticket__passengers', TextField()),
                applicant_text=Cast('visa__applicants', TextField()),
                guest_text=Cast('hotel__guests', TextField()),
                traveller_text=Cast('package__travellers', TextField()),
            ).filter(
                Q(reference__icontains=search) | Q(client_name__icontains=search) | Q(title__icontains=search)
                | Q(ticket__pnr__icontains=search.replace(' ', '')) | Q(passenger_text__icontains=search)
                | Q(applicant_text__icontains=search) | Q(guest_text__icontains=search)
                | Q(traveller_text__icontains=search) | Q(pnr_claims__pnr__icontains=search.replace(' ', ''))
            ).distinct()
        service = choice_param(params, 'service', set(Service.values))
        if service:
            queryset = queryset.filter(service=service)
        status = choice_param(params, 'status', set(ServiceRequest.Status.values))
        if status:
            queryset = queryset.filter(status=status)
        payment_type = choice_param(params, 'payment_type', set(ServiceRequest.PaymentType.values))
        if payment_type:
            queryset = queryset.filter(payment_type=payment_type)
        if bool_param(params, 'mine'):
            queryset = queryset.filter(submitted_by=self.request.user)
        day = date_param(params, 'review_day')
        if day:
            # The day's transactions: what was cancelled or rejected is not part of it.
            queryset = queryset.filter(review_day=day).exclude(
                status__in=ServiceRequest.CLOSED_STATUSES,
            )
        review_status = choice_param(params, 'review_status', {value for value in ServiceRequest.ReviewStatus.values if value})
        if review_status:
            queryset = queryset.filter(review_status=review_status)
        for person in ('relationship_manager', 'referrer'):
            person_id = int_param(params, f'{person}_id')
            if person_id:
                queryset = queryset.filter(**{f'{person}_id': person_id})
        return queryset.order_by('-created_at')

    def get_serializer_class(self):
        return ServiceRequestDetailSerializer if self.action != 'list' else ServiceRequestListSerializer

    def _detail(self, obj):
        obj = ServiceRequest.objects.select_related('submitted_by', 'client', *PEOPLE, *DETAILS).prefetch_related(
            'decisions__decided_by', 'components',
        ).get(pk=obj.pk)
        return Response(ServiceRequestDetailSerializer(obj, context={'request': self.request}).data)

    def _submit(self, request, service):
        if not access.can_submit(request.user, service):
            raise PermissionDenied(f'Only Tourism / Operations can submit {Service(service).label.lower()} requests.')
        # A retry of a form that was already submitted (its response was lost):
        # return that request rather than checking or making it again.
        earlier = services.submitted_with_token(request.user, _token(request.data.get('client_token')))
        if earlier:
            if earlier.service != service:
                raise ValidationError({'client_token': ['This token belongs to another request.']})
            return self._detail(earlier)
        serializer = SERIALIZERS[service](data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if service == Service.TICKET:
            services.check_pnr_free(data['pnr'])
        if data.get('check_only'):
            return Response({'ok': True})
        names = data.get(serializer.names_field, []) if serializer.names_field else []
        created = services.create_request(service, data, user=request.user, request=request, names=names)
        response = self._detail(created)
        response.status_code = 201
        return response

    @action(detail=False, methods=['post'])
    def tickets(self, request):
        return self._submit(request, Service.TICKET)

    @action(detail=False, methods=['post'])
    def visas(self, request):
        return self._submit(request, Service.VISA)

    @action(detail=False, methods=['post'])
    def hotels(self, request):
        return self._submit(request, Service.HOTEL)

    @action(detail=False, methods=['post'], url_path='other-services', url_name='other-services')
    def other_services(self, request):
        return self._submit(request, Service.OTHER)

    @action(detail=False, methods=['post'], url_path='travel-packages', url_name='travel-packages')
    def travel_packages(self, request):
        return self._submit(request, Service.PACKAGE)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        return self._detail(services.approve(self.get_object(), user=request.user, request=request))

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(
            services.reject(self.get_object(), user=request.user, reason=body.validated_data['reason'], request=request)
        )

    @action(detail=True, methods=['post'])
    def resubmit(self, request, pk=None):
        """The submitter's changes after the reviewer asked for them: the whole form
        again, checked by the same rules (`check_only` checks without saving)."""
        obj = self.get_object()
        if obj.submitted_by_id != request.user.pk:
            raise PermissionDenied('Only the person who submitted this request can change it.')
        if not services.can_resubmit(request.user, obj):
            raise Conflict('This request can be changed only after the reviewer asks for changes.')
        serializer = SERIALIZERS[obj.service](data=request.data, context={'editing': obj})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services._check_unchangeable(obj, data)
        if obj.service == Service.TICKET:
            services.check_pnr_free(data['pnr'], editing=obj)
        if data.get('check_only'):
            return Response({'ok': True})
        names = data.get(serializer.names_field, []) if serializer.names_field else []
        return self._detail(services.resubmit(obj, data, user=request.user, names=names, request=request))

    @action(detail=True, methods=['post'])
    def review(self, request, pk=None):
        return self._detail(review.mark_reviewed(self.get_object(), user=request.user, request=request))

    @action(detail=True, methods=['post'], url_path='request-change', url_name='request-change')
    def request_change(self, request, pk=None):
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(review.request_change(
            self.get_object(), user=request.user, reason=body.validated_data['reason'], request=request,
        ))

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(
            services.cancel(self.get_object(), user=request.user, reason=body.validated_data['reason'], request=request)
        )

    @action(detail=True, methods=['post'])
    def void(self, request, pk=None):
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(
            services.void(self.get_object(), user=request.user, reason=body.validated_data['reason'], request=request)
        )

    @action(detail=True, methods=['post'])
    def comments(self, request, pk=None):
        """Anyone who can see the request may comment on it, closed days included."""
        body = CommentSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        event = services.comment(self.get_object(), user=request.user, text=body.validated_data['text'], request=request)
        return Response(RequestEventSerializer(event).data, status=201)

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        obj = self.get_object()
        events = RequestEvent.objects.filter(request=obj).select_related('actor')
        return paginate(events, request, RequestEventSerializer, view=self)

    @action(detail=True, methods=['get'])
    def evidence(self, request, pk=None):
        obj = self.get_object()
        if not obj.evidence_key:
            raise ValidationError({'evidence': 'This request has no payment evidence.'})
        url = presigned_download_url(obj.evidence_key, file_name=obj.evidence_name, content_type=obj.evidence_type)
        if not url:
            raise ServiceUnavailable('The file cannot be opened right now. Please try again.')
        return Response({'url': url})

    @action(detail=False, methods=['get'], url_path='awaiting-count')
    def awaiting_count(self, request):
        return Response({'count': awaiting(request.user).count()})


class CanSeeReview(BasePermission):
    def has_permission(self, request, _view):
        return access.can_see_review(request.user)


def _day(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError({'day': 'Must be a date in YYYY-MM-DD format.'})


class ReviewDaysView(APIView):
    """The days with transactions, newest first, with their review counts."""

    permission_classes = [IsAuthenticated, CanSeeReview]

    def get(self, request):
        rows = review.day_summaries()
        day = date_param(request.query_params, 'day')
        if day:
            rows = rows.filter(review_day=day)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        days = review.describe_days(page, request.user)
        return paginator.get_paginated_response(ReviewDaySerializer(days, many=True).data)


class ReviewDayAllView(APIView):
    """Mark every transaction of the day awaiting review reviewed, if it is still
    the number the reviewer confirmed."""

    permission_classes = [IsAuthenticated, CanSeeReview]

    def post(self, request, day):
        body = ReviewAllSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        count = review.review_day(_day(day), user=request.user, expected=body.validated_data['count'], request=request)
        return Response({'reviewed': count})


class ReviewDayCloseView(APIView):
    permission_classes = [IsAuthenticated, CanSeeReview]

    def post(self, request, day):
        day = _day(day)
        review.close_day(day, user=request.user, request=request)
        rows = review.day_summaries().filter(review_day=day)
        return Response(ReviewDaySerializer(review.describe_days(rows, request.user)[0]).data)


class CanExport(BasePermission):
    message = 'Only Tourism Accounts and Internal Control export transactions.'

    def has_permission(self, request, _view):
        return export.can_export(request.user)


class ExportView(APIView):
    """The reviewed transactions of a day (`start`) or of up to 31 days
    (`start` to `end`), as an .xlsx workbook. Every export is audit-logged."""

    permission_classes = [IsAuthenticated, CanExport]

    def get(self, request):
        start = date_param(request.query_params, 'start')
        end = date_param(request.query_params, 'end') or start
        problems = export.check_range(start, end)
        if problems:
            raise ValidationError(problems)
        exported = export.exportable_services(request.user)
        content, count = export.build(start, end, user=request.user, services=exported)
        log_audit(
            action=AuditAction.SERVICE_REQUESTS_EXPORTED, request=request, actor_user=request.user,
            target_type='service_request_export', target_id=f'{start.isoformat()}..{end.isoformat()}',
            metadata={'start': start.isoformat(), 'end': end.isoformat(), 'count': count, 'services': exported},
        )
        response = HttpResponse(content, content_type=export.CONTENT_TYPE)
        response['Content-Disposition'] = f'attachment; filename="{export.file_name(start, end)}"'
        response['Cache-Control'] = 'no-store'
        return response


class EvidenceUploadUrlView(APIView):
    """A short-lived link to upload payment evidence before submitting."""

    permission_classes = [IsAuthenticated]
    throttle_scope = 'service_request_upload'

    def post(self, request):
        if not access.can_submit(request.user):
            raise PermissionDenied('Only Tourism / Operations can submit service requests.')
        body = EvidenceUploadSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        content_type = body.validated_data['content_type'].split(';')[0].strip().lower()
        if content_type not in EVIDENCE_TYPES:
            raise ValidationError({'content_type': 'Payment evidence must be an image or a PDF.'})
        if body.validated_data['size'] > EVIDENCE_MAX_BYTES:
            raise ValidationError({'size': 'Payment evidence must be 5 MB or smaller.'})
        bucket = getattr(settings, 'AWS_S3_BUCKET_NAME', '').strip()
        if not bucket:
            raise ServiceUnavailable('File storage is not configured.')
        key = f'{services.evidence_prefix(request.user)}{uuid4().hex}{file_suffix(body.validated_data["file_name"])}'
        try:
            url = s3_client().generate_presigned_url(
                ClientMethod='put_object',
                Params={'Bucket': bucket, 'Key': key, 'ContentType': content_type},
                ExpiresIn=900,
            )
        except Exception:
            raise ServiceUnavailable('An upload link could not be created. Please try again.')
        return Response({'upload_url': url, 'object_key': key, 'content_type': content_type})


# Fields the forms offer earlier values for: (service, field) -> details model.
SUGGESTED = {
    ('ticket', 'airline'): TicketDetails,
    ('ticket', 'vendor'): TicketDetails,
    ('visa', 'country'): VisaDetails,
    ('visa', 'visa_type'): VisaDetails,
    ('visa', 'vendor'): VisaDetails,
    ('hotel', 'hotel_name'): HotelDetails,
    ('hotel', 'location'): HotelDetails,
    ('hotel', 'vendor'): HotelDetails,
    ('other_service', 'service_type'): OtherServiceDetails,
    ('other_service', 'provider'): OtherServiceDetails,
    ('other_service', 'vendor'): OtherServiceDetails,
}


class SuggestionsView(APIView):
    """Values used on earlier requests of a service, most used first, for the form's suggestions."""

    permission_classes = [IsAuthenticated, CanViewRequests]

    def get(self, request):
        service = request.query_params.get('service') or 'ticket'
        field = request.query_params.get('field') or ''
        model = SUGGESTED.get((service, field))
        if model is None:
            raise ValidationError({'field': 'There are no suggestions for this field.'})
        # The values a package's components use come from the standalone services'
        # requests, so submitting packages also opens their suggestions.
        allowed = set(access.viewable_services(request.user))
        if service not in allowed and Service.PACKAGE not in allowed:
            raise PermissionDenied('You are not involved in this service.')
        queryset = model.objects.all()
        search = (request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(**{f'{field}__icontains': search})
        values = queryset.values(field).annotate(uses=Count('request')).order_by('-uses', field)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(values, request, view=self)
        return paginator.get_paginated_response([row[field] for row in page])
