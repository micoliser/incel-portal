import json

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse
from django.utils.dateparse import parse_datetime
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from audit import log_audit
from audit.actions import AuditAction
from common.exceptions import Conflict
from common.pagination import StandardPagination, paginate
from common.params import choice_param
from common.viewsets import (
    CreateModelMixin,
    GenericViewSet,
    ListModelMixin,
    PartialUpdateModelMixin,
    RetrieveModelMixin,
)

from common.serializers import UserSummarySerializer

from . import importer, people
from .models import (
    CashClient, CashClientChange, CashClientImport, CreditClient, CreditClientChange, CreditClientImport, Currency,
)
from .permissions import (
    CanManageCashClients,
    CanManageClients,
    CanViewOrManageCashClients,
    CanViewOrManageClients,
    can_view_cash_clients,
    can_view_clients,
)
from .serializers import (
    CashClientChangeSerializer,
    CashClientImportSerializer,
    CashClientSerializer,
    CashClientWriteSerializer,
    CreditClientChangeSerializer,
    CreditClientImportSerializer,
    CreditClientSerializer,
    CreditClientWriteSerializer,
)

DUPLICATE_MESSAGE = 'A client with this name or TIN already exists.'
STALE_MESSAGE = (
    'This client changed while you were editing it (for example a request was charged to it). '
    'Close the form, open it again and re-enter your change.'
)
# Fields whose meaning depends on the client's current figures, so a change made
# from an out-of-date form must be refused rather than written over them.
FIGURE_FIELDS = ('credit_utilization', 'credit_limit', 'currency')


def _check_unchanged(client, data, sent_updated_at):
    """Refuse a change to the client's figures made from a form opened before its last change.

    The form sends the `updated_at` it loaded. It is required when the
    utilization is set, since that is an absolute figure.
    """
    if not any(field in data for field in FIGURE_FIELDS):
        return
    if not sent_updated_at:
        if 'credit_utilization' in data:
            raise ValidationError({'updated_at': ['Send the updated_at of the client you edited.']})
        return
    loaded = parse_datetime(str(sent_updated_at))
    if loaded is None:
        raise ValidationError({'updated_at': ['Not a valid date and time.']})
    if loaded != client.updated_at:
        raise Conflict(STALE_MESSAGE)


class CreditClientViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PartialUpdateModelMixin, GenericViewSet):
    """Credit clients. Viewers can list and open them; managers can also add and edit.
    There is no delete: a client that is no longer used is set to inactive."""

    permission_classes = [IsAuthenticated, CanViewOrManageClients]
    pagination_class = StandardPagination
    lookup_value_converter = 'uuid'

    def get_queryset(self):
        queryset = CreditClient.objects.select_related('created_by', 'updated_by', 'relationship_manager', 'referrer')
        params = self.request.query_params
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(tin__icontains=search) | Q(contact_person__icontains=search)
                | Q(email__icontains=search)
            )
        status = choice_param(params, 'status', set(CreditClient.Status.values))
        if status:
            queryset = queryset.filter(status=status)
        currency = choice_param(params, 'currency', set(Currency.values))
        if currency:
            queryset = queryset.filter(currency=currency)
        return queryset.order_by('name')

    def get_serializer_class(self):
        if self.action in ('create', 'partial_update'):
            return CreditClientWriteSerializer
        return CreditClientSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                client = serializer.save(created_by=request.user, updated_by=request.user)
                CreditClientChange.objects.create(
                    client=client, changed_by=request.user, source=CreditClientChange.Source.CREATED,
                )
        except IntegrityError:
            raise Conflict(DUPLICATE_MESSAGE)
        log_audit(
            action=AuditAction.CREDIT_CLIENT_CREATED, request=request, target_type='credit_client',
            target_id=client.id, metadata={'name': client.name, 'credit_limit': client.credit_limit},
        )
        return Response(CreditClientSerializer(client).data, status=201)

    def partial_update(self, request, *args, **kwargs):
        unlocked = self.get_object()  # permission and 404 checks
        try:
            with transaction.atomic():
                # Lock the client and work from its current values, so a request
                # charged while the form was open is never written over.
                client = CreditClient.objects.select_for_update().get(pk=unlocked.pk)
                serializer = self.get_serializer(client, data=request.data, partial=True)
                serializer.is_valid(raise_exception=True)
                data = serializer.validated_data
                _check_unchanged(client, data, request.data.get('updated_at'))
                if 'currency' in data and data['currency'] != client.currency:
                    problem = client.currency_change_problem(sets_utilization='credit_utilization' in data)
                    if problem:
                        raise ValidationError({'currency': [problem]})
                before = importer.client_values(client)
                for field, value in data.items():
                    setattr(client, field, value)
                client.updated_by = request.user
                # Only the fields that were sent: nothing else is written back.
                client.save(update_fields=[*data, 'updated_by', 'updated_at'])
                changes = importer.changes_between(before, importer.client_values(client))
                if changes:
                    CreditClientChange.objects.create(
                        client=client, changed_by=request.user, source=CreditClientChange.Source.EDITED,
                        changes=changes,
                    )
        except IntegrityError:
            raise Conflict(DUPLICATE_MESSAGE)
        if changes:
            log_audit(
                action=AuditAction.CREDIT_CLIENT_UPDATED, request=request, target_type='credit_client',
                target_id=client.id, metadata={'name': client.name, 'changes': changes},
            )
        return Response(CreditClientSerializer(client).data)

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        client = self.get_object()
        queryset = client.changes.select_related('changed_by', 'client_import')
        return paginate(queryset, request, CreditClientChangeSerializer, view=self)


def _decisions(request):
    raw = request.data.get('decisions') or '{}'
    try:
        decisions = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        raise ValidationError({'decisions': 'Must be JSON.'})
    if not isinstance(decisions, dict):
        raise ValidationError({'decisions': 'Must be an object of {duplicate id: "reject" or a row number}.'})
    return {str(key): value for key, value in decisions.items()}


def _upload(request):
    upload = request.FILES.get('file')
    if upload is None:
        raise ValidationError({'file': 'Choose a spreadsheet to upload.'})
    return upload


class CreditClientImportPreviewView(APIView):
    """Check a spreadsheet and say what importing it would do. Saves nothing."""

    permission_classes = [IsAuthenticated, CanManageClients]
    parser_classes = [MultiPartParser]
    throttle_scope = 'credit_client_import'
    kind = importer.CREDIT

    def post(self, request):
        try:
            analysis = importer.analyse(_upload(request), self.kind)
        except importer.ImportFileError as error:
            raise ValidationError({'file': str(error)})
        return Response(analysis.as_dict())


class CreditClientImportConfirmView(APIView):
    """Import the same file with the uploader's decisions; all of it or nothing."""

    permission_classes = [IsAuthenticated, CanManageClients]
    parser_classes = [MultiPartParser]
    throttle_scope = 'credit_client_import'
    kind = importer.CREDIT
    audit_action = AuditAction.CREDIT_CLIENTS_IMPORTED
    target_type = 'credit_client_import'
    serializer_class = CreditClientImportSerializer

    def post(self, request):
        if str(request.data.get('confirmed', '')).lower() != 'true':
            raise ValidationError({'confirmed': 'Confirm the notices before importing.'})
        try:
            record = importer.apply(
                _upload(request), decisions=_decisions(request), user=request.user,
                expected_fingerprint=str(request.data.get('fingerprint') or ''), kind=self.kind,
            )
        except importer.ImportFileError as error:
            raise ValidationError({'file': str(error)})
        except importer.ImportNotReady as error:
            raise Conflict(str(error))
        log_audit(
            action=self.audit_action, request=request, target_type=self.target_type,
            target_id=record.id,
            metadata={
                'file_name': record.file_name, 'created': record.created_count,
                'updated': record.updated_count, 'rejected': record.rejected_count,
            },
        )
        return Response(self.serializer_class(record).data, status=201)


class CreditClientImportTemplateView(APIView):
    permission_classes = [IsAuthenticated, CanManageClients]
    kind = importer.CREDIT
    file_name = 'credit-clients-template.xlsx'

    def get(self, request):
        response = HttpResponse(
            importer.template_workbook(self.kind),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{self.file_name}"'
        return response


class CanPickPeople(IsAuthenticated):
    """Whoever fills in a client (client viewers and managers) or a service
    request (anyone involved in a service) picks from these lists."""

    def has_permission(self, request, view):
        from service_requests import access

        return super().has_permission(request, view) and (
            can_view_clients(request.user) or can_view_cash_clients(request.user)
            or access.can_view_requests(request.user)
        )


class PeopleView(APIView):
    """The staff who can be a relationship manager or a referrer (clients.people),
    for the form pickers: `?kind=relationship_manager|referrer&search=`."""

    permission_classes = [CanPickPeople]

    def get(self, request):
        kind = choice_param(request.query_params, 'kind', set(people.KINDS))
        if kind is None:
            raise ValidationError({'kind': f'Must be one of: {", ".join(people.KINDS)}.'})
        queryset = people.choices(kind)
        search = (request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(first_name__icontains=search) | Q(last_name__icontains=search) | Q(email__icontains=search)
            )
        return paginate(queryset.order_by('first_name', 'last_name', 'email'), request, UserSummarySerializer)


class CreditClientImportListView(APIView):
    """Past imports: who uploaded what, when, and how many clients it added, updated and rejected."""

    permission_classes = [IsAuthenticated, CanViewOrManageClients]
    model = CreditClientImport
    serializer_class = CreditClientImportSerializer

    def get(self, request):
        queryset = self.model.objects.select_related('uploaded_by')
        return paginate(queryset, request, self.serializer_class)


# Cash clients (2026-12-09) ---------------------------------------------------

CASH_DUPLICATE_MESSAGE = 'A cash client with this name or TIN already exists.'


class CashClientViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PartialUpdateModelMixin, GenericViewSet):
    """Cash clients. Viewers, and whoever submits service requests (to pick one),
    can list and open them; managers can also add and edit. No delete: a client
    no longer used is set to inactive."""

    permission_classes = [IsAuthenticated, CanViewOrManageCashClients]
    pagination_class = StandardPagination
    lookup_value_converter = 'uuid'

    def get_queryset(self):
        queryset = CashClient.objects.select_related('created_by', 'updated_by', 'relationship_manager', 'referrer')
        params = self.request.query_params
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(tin__icontains=search) | Q(contact_person__icontains=search)
                | Q(email__icontains=search) | Q(phone__icontains=search)
            )
        status = choice_param(params, 'status', set(CashClient.Status.values))
        if status:
            queryset = queryset.filter(status=status)
        return queryset.order_by('name')

    def get_serializer_class(self):
        if self.action in ('create', 'partial_update'):
            return CashClientWriteSerializer
        return CashClientSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                client = serializer.save(created_by=request.user, updated_by=request.user)
                CashClientChange.objects.create(
                    client=client, changed_by=request.user, source=CashClientChange.Source.CREATED,
                )
        except IntegrityError:
            raise Conflict(CASH_DUPLICATE_MESSAGE)
        log_audit(
            action=AuditAction.CASH_CLIENT_CREATED, request=request, target_type='cash_client',
            target_id=client.id, metadata={'name': client.name},
        )
        return Response(CashClientSerializer(client).data, status=201)

    def partial_update(self, request, *args, **kwargs):
        unlocked = self.get_object()
        try:
            with transaction.atomic():
                client = CashClient.objects.select_for_update().get(pk=unlocked.pk)
                serializer = self.get_serializer(client, data=request.data, partial=True)
                serializer.is_valid(raise_exception=True)
                data = serializer.validated_data
                before = importer.client_values(client)
                for field, value in data.items():
                    setattr(client, field, value)
                client.updated_by = request.user
                client.save(update_fields=[*data, 'updated_by', 'updated_at'])
                changes = importer.changes_between(before, importer.client_values(client))
                if changes:
                    CashClientChange.objects.create(
                        client=client, changed_by=request.user, source=CashClientChange.Source.EDITED,
                        changes=changes,
                    )
        except IntegrityError:
            raise Conflict(CASH_DUPLICATE_MESSAGE)
        if changes:
            log_audit(
                action=AuditAction.CASH_CLIENT_UPDATED, request=request, target_type='cash_client',
                target_id=client.id, metadata={'name': client.name, 'changes': changes},
            )
        return Response(CashClientSerializer(client).data)

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        client = self.get_object()
        queryset = client.changes.select_related('changed_by', 'client_import')
        return paginate(queryset, request, CashClientChangeSerializer, view=self)


class CashClientImportPreviewView(CreditClientImportPreviewView):
    permission_classes = [IsAuthenticated, CanManageCashClients]
    kind = importer.CASH


class CashClientImportConfirmView(CreditClientImportConfirmView):
    permission_classes = [IsAuthenticated, CanManageCashClients]
    kind = importer.CASH
    audit_action = AuditAction.CASH_CLIENTS_IMPORTED
    target_type = 'cash_client_import'
    serializer_class = CashClientImportSerializer


class CashClientImportTemplateView(CreditClientImportTemplateView):
    permission_classes = [IsAuthenticated, CanManageCashClients]
    kind = importer.CASH
    file_name = 'cash-clients-template.xlsx'


class CashClientImportListView(CreditClientImportListView):
    permission_classes = [IsAuthenticated, CanManageCashClients]
    model = CashClientImport
    serializer_class = CashClientImportSerializer

