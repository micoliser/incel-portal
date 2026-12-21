from django.core.exceptions import ObjectDoesNotExist
from rest_framework import serializers

from common.serializers import UserSummarySerializer

from . import access, export, refunds, review, services
from .validation import PlainCharField
from .models import (
    ApprovalDecision,
    EvidenceFile,
    ExportPreset,
    RefundDetails,
    HotelDetails,
    OtherServiceDetails,
    PackageComponent,
    PackageDetails,
    RequestEvent,
    RequestPayment,
    ServiceRequest,
    TicketDetails,
    VisaDetails,
)


def _money(value):
    return None if value is None else f'{value:.2f}'


def _rate(value):
    return None if value is None else f'{value.normalize():f}'


class MoneyField(serializers.Field):
    """An amount as text with 2 decimals (null when empty)."""

    def __init__(self, **kwargs):
        super().__init__(read_only=True, **kwargs)

    def to_representation(self, value):
        return _money(value)


class RateField(MoneyField):
    """An exchange rate as text, without trailing zeros."""

    def to_representation(self, value):
        return _rate(value)


class TicketDetailsSerializer(serializers.ModelSerializer):
    published_fare = serializers.SerializerMethodField()
    net_commission = serializers.SerializerMethodField()
    commission_given = serializers.SerializerMethodField()
    balance_commission = serializers.SerializerMethodField()

    class Meta:
        model = TicketDetails
        fields = [
            'passengers', 'airline', 'pnr', 'departure_date', 'return_date', 'route', 'flights', 'vendor',
            'published_fare', 'net_commission', 'commission_given', 'balance_commission',
            'discount_currency', 'discount_rate', 'foreign_published_fare', 'foreign_net_commission',
            'foreign_commission_given', 'foreign_balance_commission',
        ]

    discount_rate = RateField()
    foreign_published_fare = MoneyField()
    foreign_net_commission = MoneyField()
    foreign_commission_given = MoneyField()
    foreign_balance_commission = MoneyField()

    def get_published_fare(self, obj):
        return _money(obj.published_fare)

    def get_net_commission(self, obj):
        return _money(obj.net_commission)

    def get_commission_given(self, obj):
        return _money(obj.commission_given)

    def get_balance_commission(self, obj):
        return _money(obj.balance_commission)


class VisaDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = VisaDetails
        fields = ['applicants', 'country', 'visa_type', 'vendor']


class HotelDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = HotelDetails
        fields = ['guests', 'check_in', 'check_out', 'hotel_name', 'location', 'room_type', 'vendor']


class OtherServiceDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = OtherServiceDetails
        fields = ['beneficiaries', 'service_type', 'provider', 'service_date', 'duration', 'vendor']


class PackageComponentSerializer(serializers.ModelSerializer):
    selling_price = serializers.SerializerMethodField()
    cost_price = serializers.SerializerMethodField()
    foreign_selling_price = MoneyField()
    foreign_cost_price = MoneyField()

    class Meta:
        model = PackageComponent
        fields = [
            'id', 'position', 'kind', 'details', 'selling_price', 'cost_price', 'foreign_selling_price', 'foreign_cost_price',
            'participant_prices',
        ]

    def get_selling_price(self, obj):
        return _money(obj.selling_price)

    def get_cost_price(self, obj):
        return _money(obj.cost_price)


class PackageDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = PackageDetails
        fields = ['travellers', 'travel_start', 'travel_end', 'package_name', 'primary_vendor']


def _details(obj, name):
    """A request's details of one service, or None (the reverse one-to-one raises when absent)."""
    try:
        return getattr(obj, name)
    except Exception:
        return None


class ServiceRequestListSerializer(serializers.ModelSerializer):
    submitted_by = UserSummarySerializer(read_only=True)
    selling_price = serializers.SerializerMethodField()
    passengers = serializers.SerializerMethodField()
    pnr = serializers.SerializerMethodField()
    excess_received = serializers.SerializerMethodField()
    balance_due = serializers.SerializerMethodField()

    class Meta:
        model = ServiceRequest
        fields = [
            'id', 'service', 'reference', 'title', 'status', 'approval_stage', 'payment_type', 'party_type',
            'client_name', 'selling_price', 'passengers', 'pnr', 'submitted_by', 'created_at', 'updated_at',
            'review_status', 'review_day', 'excess_received', 'edit_status', 'edited_after_review',
            'payment_status', 'balance_due', 'refund_status', 'refund_of',
            # 2026-12-18: the day the client said it would pay the rest (cash, while owing).
            'pay_by',
        ]
        read_only_fields = fields

    refund_of = serializers.SerializerMethodField()

    def get_refund_of(self, obj):
        """A refund: the transaction it refunds ({id, reference})."""
        details = _details(obj, 'refund') if obj.service == 'refund' else None
        if details is None:
            return None
        return {'id': str(details.original_id), 'reference': details.original.reference}

    def get_selling_price(self, obj):
        return _money(obj.selling_price)

    def get_excess_received(self, obj):
        """Cash received above the selling price ({amount, currency}), or null."""
        excess = obj.excess_received
        return None if excess is None else {'amount': _money(excess[0]), 'currency': excess[1]}

    def get_balance_due(self, obj):
        """Cash: what is still owed ({amount, currency}; negative is the excess), or null."""
        if obj.balance_due is None:
            return None
        return {'amount': _money(obj.balance_due), 'currency': obj.balance_currency}

    def _ticket(self, obj):
        return _details(obj, 'ticket') if obj.service == 'ticket' else None

    def get_passengers(self, obj):
        """The people the request is for: passengers, applicants or guests."""
        if obj.service == 'visa':
            visa = _details(obj, 'visa')
            return visa.applicants if visa else []
        if obj.service == 'hotel':
            hotel = _details(obj, 'hotel')
            return hotel.guests if hotel else []
        if obj.service == 'travel_package':
            package = _details(obj, 'package')
            return package.travellers if package else []
        ticket = self._ticket(obj)
        return ticket.passengers if ticket else []

    def get_pnr(self, obj):
        ticket = self._ticket(obj)
        return ticket.pnr if ticket else ''


class ApprovalDecisionSerializer(serializers.ModelSerializer):
    decided_by = UserSummarySerializer(read_only=True)

    class Meta:
        model = ApprovalDecision
        fields = ['id', 'stage', 'decision', 'decided_by', 'reason', 'created_at']
        read_only_fields = fields


def payment_check(item):
    """Tourism Accounts' answer on a payment (2026-12-21): the request itself
    for the payment made at submission, or a later payment. No date or name:
    it was reviewed before confirming began."""
    return {
        'status': item.payment_confirmation or 'waiting',
        'at': item.payment_checked_at,
        'by': UserSummarySerializer(item.payment_checked_by).data if item.payment_checked_by else None,
        'reason': item.payment_refusal,
    }


class RequestPaymentSerializer(serializers.ModelSerializer):
    """A later payment (stage F); its proof opens through the request's evidence link."""

    amount = MoneyField()
    rate = RateField()
    foreign_amount = MoneyField()
    recorded_by = UserSummarySerializer(read_only=True)
    evidence_files = serializers.SerializerMethodField()
    # Tourism Accounts' confirmation (2026-12-21).
    confirmation = serializers.SerializerMethodField()

    def get_confirmation(self, obj):
        return payment_check(obj)

    class Meta:
        model = RequestPayment
        fields = [
            'id', 'amount', 'currency', 'rate', 'foreign_amount', 'evidence_name', 'evidence_type', 'evidence_files',
            'recorded_by', 'created_at', 'confirmation',
        ]
        read_only_fields = fields

    def get_evidence_files(self, obj):
        """Every proof file, in order; open one with the request's evidence link, `payment` and `file` (1 to 5)."""
        extras = [item for item in obj.extra_files.all() if item.kind == EvidenceFile.Kind.PAYMENT]
        return [{'file_name': obj.evidence_name, 'content_type': obj.evidence_type}] + [
            {'file_name': item.file_name, 'content_type': item.content_type} for item in extras
        ]


class RefundDetailsSerializer(serializers.ModelSerializer):
    """A refund's own fields (stage G); its proof of payout opens through the
    evidence link with `payout`."""

    vendor_refund = MoneyField()
    cancellation_charge = MoneyField()
    service_charge = MoneyField()
    paid_out_by = UserSummarySerializer(read_only=True)
    original = serializers.SerializerMethodField()
    payout_files = serializers.SerializerMethodField()
    client_approval_files = serializers.SerializerMethodField()

    class Meta:
        model = RefundDetails
        fields = [
            'original', 'payee_name', 'payment_purpose', 'vendor_refund', 'cancellation_charge', 'service_charge',
            'reason', 'client_approval', 'method', 'bank_name', 'account_number', 'account_name', 'credit_restored',
            'payout_status', 'paid_out_at', 'paid_out_by', 'payout_name', 'payout_files', 'client_approval_files',
        ]
        read_only_fields = fields

    def get_payout_files(self, obj):
        """Every payout proof file, in order; open one with the evidence link, `payout` and `file` (1 to 5)."""
        if not obj.payout_key:
            return []
        extras = [item for item in obj.request.extra_files.all() if item.kind == EvidenceFile.Kind.PAYOUT]
        return [{'file_name': obj.payout_name, 'content_type': obj.payout_type}] + [
            {'file_name': item.file_name, 'content_type': item.content_type} for item in extras
        ]

    def get_client_approval_files(self, obj):
        """The client approval document's files, in order (2026-12-21; none on
        older refunds); open one with the evidence link, `approval` and `file` (1 to 5)."""
        return [
            {'object_key': item.object_key, 'file_name': item.file_name, 'content_type': item.content_type, 'size': item.size}
            for item in obj.request.extra_files.all() if item.kind == EvidenceFile.Kind.APPROVAL
        ]

    def get_original(self, obj):
        original = obj.original
        figures = refunds.paid(original)
        return {
            'id': str(original.id), 'reference': original.reference, 'title': original.title,
            'service': original.service, 'payment_type': original.payment_type,
            'first_paid_on': original.created_at, 'pnr': refunds.related_pnr(original),
            'selling_price': _money(original.selling_price),
            'foreign_selling_price': _money(original.foreign_selling_price),
            'pricing_currency': original.pricing_currency,
            'paid': {'amount': _money(figures[0]), 'currency': figures[1]},
        }


class RefundSummarySerializer(serializers.ModelSerializer):
    """One refund of a transaction, on the transaction's page."""

    selling_price = MoneyField()
    foreign_selling_price = MoneyField()

    class Meta:
        model = ServiceRequest
        fields = ['id', 'reference', 'status', 'approval_stage', 'selling_price', 'foreign_selling_price', 'pricing_currency', 'created_at']
        read_only_fields = fields


class ServiceRequestDetailSerializer(ServiceRequestListSerializer):
    payments = RequestPaymentSerializer(many=True, read_only=True)
    ticket = serializers.SerializerMethodField()
    visa = serializers.SerializerMethodField()
    hotel = serializers.SerializerMethodField()
    other_service = serializers.SerializerMethodField()
    package = serializers.SerializerMethodField()
    components = serializers.SerializerMethodField()
    client_id = serializers.UUIDField(read_only=True)
    # The cash client picked on a cash request (2026-12-09), or null.
    cash_client = serializers.SerializerMethodField()
    # A change waiting for approval while the transaction stands as it was (audit 2026-12-09 H-2), or null.
    held_change = serializers.SerializerMethodField()
    cost_price = serializers.SerializerMethodField()
    revenue = serializers.SerializerMethodField()
    pricing_rate = RateField()
    foreign_selling_price = MoneyField()
    foreign_cost_price = MoneyField()
    foreign_revenue = MoneyField()
    amount_paid = serializers.SerializerMethodField()
    payment_confirmation = serializers.SerializerMethodField()
    payment_rate = RateField()
    foreign_amount_paid = MoneyField()
    evidence = serializers.SerializerMethodField()
    evidence_files = serializers.SerializerMethodField()
    credit = serializers.SerializerMethodField()
    decisions = ApprovalDecisionSerializer(many=True, read_only=True)
    allowed = serializers.SerializerMethodField()
    relationship_manager = UserSummarySerializer(read_only=True)
    referrer = UserSummarySerializer(read_only=True)
    reviewed_by = UserSummarySerializer(read_only=True)
    refund = serializers.SerializerMethodField()
    refunds = serializers.SerializerMethodField()

    class Meta(ServiceRequestListSerializer.Meta):
        fields = ServiceRequestListSerializer.Meta.fields + [
            'ticket', 'visa', 'hotel', 'other_service', 'package', 'components', 'client_id', 'cash_client',
            'held_change', 'cost_price', 'revenue',
            'pricing_currency', 'pricing_rate', 'foreign_selling_price', 'foreign_cost_price', 'foreign_revenue',
            'participant_prices',
            'amount_paid', 'payment_currency', 'payment_rate', 'foreign_amount_paid', 'evidence', 'evidence_files', 'credit', 'decisions', 'closed_reason', 'completed_at', 'created_from',
            'allowed', 'relationship_manager', 'referrer', 'review_note', 'reviewed_at', 'reviewed_by',
            'edit_reason', 'edit_kind', 'part_payment_reason', 'payments', 'payment_confirmation', 'refund', 'refunds',
        ]
        read_only_fields = fields

    def get_held_change(self, obj):
        try:
            held = obj.held_change
        except ObjectDoesNotExist:
            return None
        return {
            'changes': held.changes, 'reason': held.reason, 'after_review': held.after_review,
            'created_at': held.created_at, 'created_by': UserSummarySerializer(held.created_by).data,
        }

    def get_cash_client(self, obj):
        client = obj.cash_client
        return {'id': str(client.id), 'name': client.name, 'status': client.status} if client else None

    def get_refund(self, obj):
        details = _details(obj, 'refund') if obj.service == 'refund' else None
        return RefundDetailsSerializer(details).data if details else None

    def get_refunds(self, obj):
        """The transaction's refunds, newest first (none for a refund)."""
        if obj.service == 'refund':
            return []
        rows = sorted((details.request for details in obj.refunds.all()), key=lambda item: item.created_at, reverse=True)
        return RefundSummarySerializer(rows, many=True).data

    def get_package(self, obj):
        details = _details(obj, 'package') if obj.service == 'travel_package' else None
        return PackageDetailsSerializer(details).data if details else None

    def get_components(self, obj):
        if obj.service != 'travel_package':
            return []
        return PackageComponentSerializer(obj.components.all(), many=True).data

    def get_ticket(self, obj):
        details = self._ticket(obj)
        return TicketDetailsSerializer(details).data if details else None

    def get_visa(self, obj):
        details = _details(obj, 'visa') if obj.service == 'visa' else None
        return VisaDetailsSerializer(details).data if details else None

    def get_hotel(self, obj):
        details = _details(obj, 'hotel') if obj.service == 'hotel' else None
        return HotelDetailsSerializer(details).data if details else None

    def get_other_service(self, obj):
        details = _details(obj, 'other_service') if obj.service == 'other_service' else None
        return OtherServiceDetailsSerializer(details).data if details else None

    def get_cost_price(self, obj):
        return _money(obj.cost_price)

    def get_revenue(self, obj):
        return _money(obj.revenue)

    def get_payment_confirmation(self, obj):
        """Of the payment made at submission; null when nothing was paid then, or not cash."""
        if obj.service == 'refund' or obj.payment_type != ServiceRequest.PaymentType.CASH or not obj.amount_paid:
            return None
        return payment_check(obj)

    def get_amount_paid(self, obj):
        return _money(obj.amount_paid)

    def get_evidence(self, obj):
        if not obj.evidence_key:
            return None
        return {
            'object_key': obj.evidence_key, 'file_name': obj.evidence_name,
            'content_type': obj.evidence_type, 'size': obj.evidence_size,
        }

    def get_evidence_files(self, obj):
        """Every payment evidence file (a refund's too), in order;
        the first is `evidence`. Open one with the evidence link and `file` (1 to 5)."""
        first = self.get_evidence(obj)
        if first is None:
            return []
        extras = [item for item in obj.extra_files.all() if item.kind == EvidenceFile.Kind.EVIDENCE]
        return [first] + [
            {'object_key': item.object_key, 'file_name': item.file_name, 'content_type': item.content_type, 'size': item.size}
            for item in extras
        ]

    def get_credit(self, obj):
        if obj.requested_amount is None:
            return None
        return {
            'currency': obj.requested_currency,
            'credit_limit': _money(obj.credit_limit_at_submit),
            'utilization': _money(obj.utilization_at_submit),
            'available_balance': _money(obj.available_at_submit),
            'requested_amount': _money(obj.requested_amount),
            'balance_after_request': _money(obj.balance_after_request),
        }

    def get_allowed(self, obj):
        """What the signed-in user may do with this request now."""
        with access.remembered():  # each person's involvement worked out once (L-10)
            return self._allowed(obj, self.context['request'].user)

    def _allowed(self, obj, user):
        mine = obj.submitted_by_id == user.pk
        decide = services.can_decide(user, obj)
        involved = access.involvement(user)
        recommend = refunds.can_recommend(user, obj, involved=involved)
        return {
            # At the head of Operations' review (2026-12-18) "approve" sends it on for approval.
            'approve': decide,
            'reject': services.can_reject(user, obj),
            'cancel': services.can_cancel(user, obj),
            'void': services.can_void(user, obj),
            'copy': mine and obj.status in ServiceRequest.CLOSED_STATUSES and obj.service != 'refund',
            'refund': refunds.can_refund(user, obj, involved=involved),
            'recommend': recommend,
            'send_back': recommend or services.can_send_back(user, obj),
            'pay_out': refunds.can_pay_out(user, obj, involved=involved),
            'review': review.can_review(user, obj),
            'request_change': review.can_request_change(user, obj),
            'resubmit': services.can_resubmit(user, obj),
            'request_edit': services.can_request_edit(user, obj),
            # Never now: a payment is added without asking (2026-12-21).
            'request_payment': False,
            'add_payment': services.can_add_payment(user, obj),
            'confirm_payment': services.can_confirm_payment(user, obj),
            'decide_edit': services.can_decide_edit(user, obj),
        }


class RequestEventSerializer(serializers.ModelSerializer):
    actor = UserSummarySerializer(read_only=True)

    class Meta:
        model = RequestEvent
        fields = ['id', 'action', 'actor', 'note', 'changes', 'urgent', 'created_at']
        read_only_fields = fields


class ReviewDaySerializer(serializers.Serializer):
    day = serializers.DateField()
    total = serializers.IntegerField()
    awaiting = serializers.IntegerField()
    reviewed = serializers.IntegerField()
    changes_requested = serializers.IntegerField()
    pending_approval = serializers.IntegerField()
    can_review_all = serializers.IntegerField()


class ReviewAllSerializer(serializers.Serializer):
    # How many the reviewer saw and confirmed.
    count = serializers.IntegerField(min_value=0)


class ReasonSerializer(serializers.Serializer):
    reason = PlainCharField(max_length=1000, trim_whitespace=True)


class ApprovalCommentSerializer(serializers.Serializer):
    # Optional (2026-12-18): shown in the history and the notices.
    comment = PlainCharField(max_length=1000, trim_whitespace=True, required=False, allow_blank=True, default='')


class PaymentConfirmationSerializer(serializers.Serializer):
    """Which payment, and its amount in Naira as shown (so a payment changed
    since is not confirmed unseen). No `payment`: the one made at submission."""

    payment = serializers.UUIDField(required=False, allow_null=True, default=None)
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)


class PaymentNotReceivedSerializer(PaymentConfirmationSerializer, ReasonSerializer):
    pass


class CommentSerializer(serializers.Serializer):
    text = PlainCharField(max_length=2000, trim_whitespace=True)
    # Optional (2026-12-18): also emailed to everyone involved.
    urgent = serializers.BooleanField(required=False, default=False)


class EvidenceUploadSerializer(serializers.Serializer):
    file_name = serializers.CharField(max_length=255)
    content_type = serializers.CharField(max_length=100)
    size = serializers.IntegerField(min_value=1)


class ExportChoiceSerializer(serializers.Serializer):
    """Chosen sheets and fields (keys from `export/choices`). The view passes the
    exporter's services as `services` in the context."""

    sheets = serializers.ListField(child=serializers.CharField(max_length=40), max_length=50)
    fields = serializers.ListField(child=serializers.CharField(max_length=80), max_length=500, allow_empty=True)

    def validate(self, attrs):
        attrs['fields'] = export.current_keys(attrs['fields'])
        problems = export.check_choice(self.context['services'], attrs['sheets'], attrs['fields'])
        if problems:
            raise serializers.ValidationError(problems)
        # Each key once, in the order given.
        attrs['sheets'] = list(dict.fromkeys(attrs['sheets']))
        attrs['fields'] = list(dict.fromkeys(attrs['fields']))
        return attrs


class CustomExportSerializer(ExportChoiceSerializer):
    # `start` is required unless `all_time` (optional, 2026-12-18): everything to today.
    start = serializers.DateField(required=False, allow_null=True)
    end = serializers.DateField(required=False, allow_null=True)
    all_time = serializers.BooleanField(required=False, default=False)
    # Optional (2026-12-21): "all" for every request submitted in the days.
    scope = serializers.ChoiceField(choices=export.SCOPES, required=False, default=export.REVIEWED)


class ExportPresetSerializer(ExportChoiceSerializer, serializers.ModelSerializer):
    """A named choice of sheets and fields, shared by everyone who exports."""

    created_by = UserSummarySerializer(read_only=True)
    can_change = serializers.SerializerMethodField()

    class Meta:
        model = ExportPreset
        fields = ['id', 'name', 'sheets', 'fields', 'created_by', 'can_change', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_by', 'can_change', 'created_at', 'updated_at']

    def get_can_change(self, obj):
        request = self.context.get('request')
        return bool(request) and obj.created_by_id == request.user.id

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # A preset saved before a field was renamed shows it under its new key.
        data['fields'] = list(dict.fromkeys(export.current_keys(data['fields'])))
        return data

    def validate_name(self, value):
        name = ' '.join(value.split())
        if not name:
            raise serializers.ValidationError('Give the preset a name.')
        taken = ExportPreset.objects.filter(name__iexact=name)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError('A preset with this name already exists.')
        return name

    def validate(self, attrs):
        if self.partial:
            # A rename alone keeps the saved choice as it is.
            attrs.setdefault('sheets', self.instance.sheets)
            attrs.setdefault('fields', self.instance.fields)
        return super().validate(attrs)
