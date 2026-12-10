from datetime import date
from uuid import UUID, uuid4

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, TextField
from django.db.models.functions import Cast
from django.http import HttpResponse
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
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

from . import access, export, refunds, review, services
from .models import (
    EvidenceFile, ExportPreset, HotelDetails, OtherServiceDetails, RequestEvent, RequestPayment, Service, ServiceRequest, TicketDetails, VisaDetails,
)
from .serializers import (
    CommentSerializer,
    CustomExportSerializer,
    EvidenceUploadSerializer,
    ExportPresetSerializer,
    NoteSerializer,
    ReasonSerializer,
    RequestEventSerializer,
    ReviewAllSerializer,
    ReviewDaySerializer,
    ServiceRequestDetailSerializer,
    ServiceRequestListSerializer,
)
from .validation import EVIDENCE_MAX_BYTES, EVIDENCE_TYPES, SERIALIZERS, PaymentSerializer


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
    if access.can_recommend(user, involved=involved):
        # Internal Control's check of refunds (stage G).
        condition |= Q(service=Service.REFUND, approval_stage='recommend')
    if not condition:
        return ServiceRequest.objects.none()
    # A transaction that went through can wait for approval of a change to it (HeldChange).
    waiting = (ServiceRequest.Status.PENDING_APPROVAL, *ServiceRequest.THROUGH_STATUSES)
    return ServiceRequest.objects.filter(condition, status__in=waiting).exclude(submitted_by=user)


DETAILS = ('ticket', 'visa', 'hotel', 'other_service', 'package', 'refund')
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
            return visible.select_related('submitted_by', 'client', *PEOPLE, *DETAILS, 'refund__original').prefetch_related(
                'decisions__decided_by', 'components', 'refund__original__payments',
            )
        params = self.request.query_params
        queryset = visible & awaiting(self.request.user) if bool_param(params, 'awaiting_me') else visible
        queryset = queryset.select_related('submitted_by', *DETAILS, 'refund__original')  # L-10
        search = (params.get('search') or '').strip()
        if search:
            # Every passenger, applicant, guest and beneficiary, not only the first
            # one in the title: each list is searched as text (["OKAFOR/NGOZI MRS", ...]).
            queryset = queryset.annotate(
                passenger_text=Cast('ticket__passengers', TextField()),
                applicant_text=Cast('visa__applicants', TextField()),
                guest_text=Cast('hotel__guests', TextField()),
                traveller_text=Cast('package__travellers', TextField()),
                beneficiary_text=Cast('other_service__beneficiaries', TextField()),
            ).filter(
                Q(reference__icontains=search) | Q(client_name__icontains=search) | Q(title__icontains=search)
                | Q(ticket__pnr__icontains=search.replace(' ', '')) | Q(passenger_text__icontains=search)
                | Q(applicant_text__icontains=search) | Q(guest_text__icontains=search)
                | Q(traveller_text__icontains=search) | Q(beneficiary_text__icontains=search) | Q(pnr_claims__pnr__icontains=search.replace(' ', ''))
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
        edit_status = choice_param(params, 'edit_status', {value for value in ServiceRequest.EditStatus.values if value})
        if edit_status:
            queryset = queryset.filter(edit_status=edit_status)
        # Cash payment status (stage F); "unpaid" is not paid or partially paid.
        payment_status = choice_param(
            params, 'payment_status', {*(value for value in ServiceRequest.PaymentStatus.values if value), 'unpaid'},
        )
        if payment_status == 'unpaid':
            queryset = queryset.filter(payment_status__in=['not_paid', 'partially_paid'])
        elif payment_status:
            queryset = queryset.filter(payment_status=payment_status)
        refund_status = choice_param(
            params, 'refund_status', {value for value in ServiceRequest.RefundStatus.values if value},
        )
        if refund_status:
            queryset = queryset.filter(refund_status=refund_status)
        for person in ('relationship_manager', 'referrer'):
            person_id = int_param(params, f'{person}_id')
            if person_id:
                queryset = queryset.filter(**{f'{person}_id': person_id})
        return queryset.order_by('-created_at')

    def get_serializer_class(self):
        return ServiceRequestDetailSerializer if self.action != 'list' else ServiceRequestListSerializer

    def _detail(self, obj):
        obj = ServiceRequest.objects.select_related(
            'submitted_by', 'client', 'cash_client', 'held_change__created_by', *PEOPLE, *DETAILS, 'refund__original', 'refund__paid_out_by',
        ).prefetch_related(
            'decisions__decided_by', 'components', 'payments__recorded_by', 'refunds__request',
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

    @action(detail=False, methods=['post'])
    def refunds(self, request):
        """A refund of a transaction that went through (stage G); `check_only`
        checks it before the supporting document is uploaded."""
        if not access.can_submit(request.user, Service.REFUND):
            raise PermissionDenied('Only Tourism / Operations can make refund requests.')
        earlier = services.submitted_with_token(request.user, _token(request.data.get('client_token')))
        if earlier:
            if earlier.service != Service.REFUND:
                raise ValidationError({'client_token': ['This token belongs to another request.']})
            return self._detail(earlier)
        serializer = refunds.RefundSerializer(data=request.data, context={'user': request.user})
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get('check_only'):
            return Response({'ok': True})
        created = refunds.create(serializer.validated_data, user=request.user, request=request)
        response = self._detail(created)
        response.status_code = 201
        return response

    @action(detail=True, methods=['get'], url_path='refund-info', url_name='refund-info')
    def refund_info(self, request, pk=None):
        """What a refund of this transaction starts from: what was paid, what is
        already refunded, what is left, and why it cannot be refunded if so."""
        if not access.can_submit(request.user, Service.REFUND):
            raise PermissionDenied('Only Tourism / Operations can make refund requests.')
        original = self.get_object()
        # ?editing=<refund id>: the submitter's own refund, sent back for changes.
        editing_id = _token(request.query_params.get('editing'))
        editing = (
            ServiceRequest.objects.filter(pk=editing_id, refund__original=original, submitted_by=request.user).first()
            if editing_id else None
        )
        return Response(refunds.info(original, exclude=editing))

    @action(detail=True, methods=['post'])
    def recommend(self, request, pk=None):
        """Internal Control recommends the refund to the ED, with its comment."""
        body = CommentSerializer(data={'text': request.data.get('note', '')})
        body.is_valid(raise_exception=True)
        return self._detail(refunds.recommend(
            self.get_object(), user=request.user, note=body.validated_data['text'], request=request,
        ))

    @action(detail=True, methods=['post'], url_path='send-back', url_name='send-back')
    def send_back(self, request, pk=None):
        """Internal Control sends the refund back to its submitter for changes."""
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(refunds.send_back(
            self.get_object(), user=request.user, reason=body.validated_data['reason'], request=request,
        ))

    @action(detail=True, methods=['post'], url_path='pay-out', url_name='pay-out')
    def pay_out(self, request, pk=None):
        """Tourism Accounts marks a refund transfer paid out, with the proof
        (`check_only` checks before the proof is uploaded)."""
        obj = self.get_object()
        if not access.can_pay_out(request.user):
            raise PermissionDenied('Only Tourism Accounts marks refunds paid out.')
        if not refunds.can_pay_out(request.user, obj):
            raise Conflict('This refund is not waiting to be paid out.')
        body = refunds.PayoutSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        if body.validated_data.get('check_only'):
            return Response({'ok': True})
        return self._detail(refunds.pay_out(
            obj, dict(body.validated_data['evidence']), user=request.user, request=request,
            extras=body.validated_data.get('extra_evidence'),
        ))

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
        # A retry of a change already saved (its response was lost): what was saved,
        # unless a new change is open, which the same form may then make (L-7).
        token = _token(request.data.get('client_token'))
        changeable = refunds.can_change if obj.service == Service.REFUND else services.can_resubmit
        if token and obj.change_token == token and not changeable(request.user, obj):
            return Response({'ok': True}) if request.data.get('check_only') is True else self._detail(obj)
        if obj.service == Service.REFUND:
            if not refunds.can_change(request.user, obj):
                raise Conflict('A refund can be changed only after Internal Control sends it back.')
            serializer = refunds.RefundSerializer(data=request.data, context={'user': request.user, 'editing': obj})
            serializer.is_valid(raise_exception=True)
            if serializer.validated_data.get('check_only'):
                return Response({'ok': True})
            return self._detail(refunds.resubmit(obj, serializer.validated_data, user=request.user, request=request))
        if not services.can_resubmit(request.user, obj):
            raise Conflict(
                'This request can be changed only after the reviewer asks for changes, '
                'or once the reviewer grants an edit you asked for.'
            )
        serializer = SERIALIZERS[obj.service](data=request.data, context={'editing': obj})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services._check_unchangeable(obj, data)
        if obj.service == Service.TICKET:
            services.check_pnr_free(data['pnr'], editing=obj)
        if data.get('check_only'):
            return Response({'ok': True})
        names = data.get(serializer.names_field, []) if serializer.names_field else []
        return self._detail(
            services.resubmit(obj, data, user=request.user, names=names, raw=request.data, request=request)
        )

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

    @action(detail=True, methods=['post'], url_path='request-edit', url_name='request-edit')
    def request_edit(self, request, pk=None):
        """The submitter asks to edit a reviewed transaction (its day closed or not)."""
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(services.request_edit(
            self.get_object(), user=request.user, reason=body.validated_data['reason'], request=request,
        ))

    @action(detail=True, methods=['post'], url_path='request-payment', url_name='request-payment')
    def request_payment(self, request, pk=None):
        """The submitter asks to add a later payment (an optional `note`)."""
        body = NoteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(services.request_payment(
            self.get_object(), user=request.user, note=body.validated_data.get('note', ''), request=request,
        ))

    @action(detail=True, methods=['post'])
    def payments(self, request, pk=None):
        """Add the later payment the head of Operations granted (`check_only`
        checks it before the proof is uploaded)."""
        obj = self.get_object()
        if obj.submitted_by_id != request.user.pk:
            raise PermissionDenied('Only the person who submitted this transaction can add a payment.')
        # A retry of a payment already saved (its response was lost): the request as it is now (L-7).
        token = _token(request.data.get('client_token'))
        if token and not services.can_add_payment(request.user, obj) and obj.payments.filter(client_token=token).exists():
            return Response({'ok': True}) if request.data.get('check_only') is True else self._detail(obj)
        if not services.can_add_payment(request.user, obj):
            raise Conflict('A payment can be added once the head of Operations grants it.')
        serializer = PaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get('check_only'):
            return Response({'ok': True})
        return self._detail(services.add_payment(obj, serializer.validated_data, user=request.user, request=request))

    @action(detail=True, methods=['post'], url_path='grant-edit', url_name='grant-edit')
    def grant_edit(self, request, pk=None):
        return self._detail(services.grant_edit(self.get_object(), user=request.user, request=request))

    @action(detail=True, methods=['post'], url_path='decline-edit', url_name='decline-edit')
    def decline_edit(self, request, pk=None):
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._detail(services.decline_edit(
            self.get_object(), user=request.user, reason=body.validated_data['reason'], request=request,
        ))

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
        """A link to open a proof file: the request's evidence, a later payment's
        (`payment`) or a refund's payout proof (`payout`). `file` (1 to 5, by
        default 1) picks one of several (2026-12-09)."""
        obj = self.get_object()
        payment_id = request.query_params.get('payment')
        try:
            number = int(request.query_params.get('file') or 1)
        except ValueError:
            raise ValidationError({'file': 'Give the file number, 1 to 5.'})
        if bool_param(request.query_params, 'payout'):
            # A refund transfer's proof (stage G).
            details = getattr(obj, 'refund', None) if obj.service == Service.REFUND else None
            if details is None or not details.payout_key:
                raise ValidationError({'payout': 'This refund has no payout proof.'})
            first = (details.payout_key, details.payout_name, details.payout_type)
            extras = obj.extra_files.filter(kind=EvidenceFile.Kind.PAYOUT)
        elif payment_id:
            # A later payment's proof.
            try:
                payment = obj.payments.get(pk=UUID(payment_id))
            except (ValueError, RequestPayment.DoesNotExist):
                raise ValidationError({'payment': 'This payment is not on this request.'})
            first = (payment.evidence_key, payment.evidence_name, payment.evidence_type)
            extras = payment.extra_files.filter(kind=EvidenceFile.Kind.PAYMENT)
        else:
            if not obj.evidence_key:
                raise ValidationError({'evidence': 'This request has no payment evidence.'})
            first = (obj.evidence_key, obj.evidence_name, obj.evidence_type)
            extras = obj.extra_files.filter(kind=EvidenceFile.Kind.EVIDENCE)
        if number == 1:
            key, name, content_type = first
        else:
            extra = extras.filter(position=number).first()
            if extra is None:
                raise ValidationError({'file': 'There is no such file.'})
            key, name, content_type = extra.object_key, extra.file_name, extra.content_type
        url = presigned_download_url(key, file_name=name, content_type=content_type)
        if not url:
            raise ServiceUnavailable('The file cannot be opened right now. Please try again.')
        return Response({'url': url})

    @action(detail=False, methods=['get'], url_path='last-rates', url_name='last-rates')
    def last_rates(self, request):
        """The last rate used for each foreign currency, for the forms' soft
        warning on a rate far from it (audit 2026-12-09 I-2)."""
        if not access.can_submit(request.user):
            raise PermissionDenied('Only Tourism / Operations submit service requests.')
        return Response({'rates': {
            currency: {'rate': f'{rate.normalize():f}', 'at': when.isoformat()}
            for currency, (rate, when) in services.last_rates().items()
        }})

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
        return _workbook(request, start, end)


def _workbook(request, start, end, sheets=None, fields=None):
    """The export as a download, recorded in the audit log."""
    exported = export.exportable_services(request.user)
    content, count = export.build(start, end, user=request.user, services=exported, sheets=sheets, fields=fields)
    metadata = {'start': start.isoformat(), 'end': end.isoformat(), 'count': count, 'services': exported}
    if sheets is not None:
        metadata.update(sheets=sheets, fields=fields)
    log_audit(
        action=AuditAction.SERVICE_REQUESTS_EXPORTED, request=request, actor_user=request.user,
        target_type='service_request_export', target_id=f'{start.isoformat()}..{end.isoformat()}',
        metadata=metadata,
    )
    response = HttpResponse(content, content_type=export.CONTENT_TYPE)
    response['Content-Disposition'] = f'attachment; filename="{export.file_name(start, end)}"'
    response['Cache-Control'] = 'no-store'
    return response


class ExportChoicesView(APIView):
    """The sheets and fields this exporter can choose from (2026-12-09)."""

    permission_classes = [IsAuthenticated, CanExport]

    def get(self, request):
        return Response(export.choices(export.exportable_services(request.user)))


class CustomExportView(APIView):
    """The export with only the chosen sheets and fields. A POST, as a long
    list of fields does not fit in a link. Reference is always kept."""

    permission_classes = [IsAuthenticated, CanExport]

    def post(self, request):
        body = CustomExportSerializer(
            data=request.data, context={'services': export.exportable_services(request.user)},
        )
        body.is_valid(raise_exception=True)
        start = body.validated_data['start']
        end = body.validated_data.get('end') or start
        problems = export.check_range(start, end)
        if problems:
            raise ValidationError(problems)
        return _workbook(request, start, end, body.validated_data['sheets'], body.validated_data['fields'])


class ExportPresetsView(APIView):
    """Named choices of sheets and fields, shared by everyone who exports."""

    permission_classes = [IsAuthenticated, CanExport]

    def context(self, request):
        return {'request': request, 'services': export.exportable_services(request.user)}

    def get(self, request):
        presets = ExportPreset.objects.select_related('created_by')
        return paginate(presets, request, ExportPresetSerializer, view=self, context=self.context(request))

    def post(self, request):
        body = ExportPresetSerializer(data=request.data, context=self.context(request))
        body.is_valid(raise_exception=True)
        preset = _save_preset(body, created_by=request.user)
        _log_preset(request, AuditAction.SERVICE_REQUESTS_EXPORT_PRESET_SAVED, preset)
        return Response(ExportPresetSerializer(preset, context=self.context(request)).data, status=201)


def _save_preset(body, **extra):
    """Saved, or the name's message when someone saved the same name a moment
    earlier (the database caught it, not the check; audit 2026-12-09 L-10)."""
    try:
        with transaction.atomic():
            return body.save(**extra)
    except IntegrityError:
        raise ValidationError({'name': ['A preset with this name already exists.']})


def _log_preset(request, action, preset):
    log_audit(
        action=action, request=request, actor_user=request.user, target_type='service_request_export_preset',
        target_id=str(preset.pk), metadata={'name': preset.name, 'sheets': preset.sheets, 'fields': preset.fields},
    )


class ExportPresetView(APIView):
    """Rename, change or delete a preset: only whoever saved it."""

    permission_classes = [IsAuthenticated, CanExport]
    http_method_names = ['patch', 'delete', 'options']

    def context(self, request):
        return {'request': request, 'services': export.exportable_services(request.user)}

    def preset(self, request, pk):
        preset = ExportPreset.objects.select_related('created_by').filter(pk=pk).first()
        if preset is None:
            raise NotFound('No such preset.')
        if preset.created_by_id != request.user.id:
            raise PermissionDenied('Only whoever saved this preset can change it.')
        return preset

    def patch(self, request, pk):
        preset = self.preset(request, pk)
        body = ExportPresetSerializer(preset, data=request.data, partial=True, context=self.context(request))
        body.is_valid(raise_exception=True)
        preset = _save_preset(body)
        _log_preset(request, AuditAction.SERVICE_REQUESTS_EXPORT_PRESET_CHANGED, preset)
        return Response(ExportPresetSerializer(preset, context=self.context(request)).data)

    def delete(self, request, pk):
        preset = self.preset(request, pk)
        _log_preset(request, AuditAction.SERVICE_REQUESTS_EXPORT_PRESET_DELETED, preset)
        preset.delete()
        return Response(status=204)


class EvidenceUploadUrlView(APIView):
    """A short-lived link to upload payment evidence before submitting."""

    permission_classes = [IsAuthenticated]
    throttle_scope = 'service_request_upload'

    def post(self, request):
        if not access.can_submit(request.user) and not access.can_pay_out(request.user):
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
