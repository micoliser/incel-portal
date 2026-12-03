from rest_framework import serializers

from common.serializers import UserSummarySerializer

from . import services
from .models import (
    ApprovalDecision,
    HotelDetails,
    OtherServiceDetails,
    PackageComponent,
    PackageDetails,
    RequestEvent,
    ServiceRequest,
    TicketDetails,
    VisaDetails,
)


def _money(value):
    return None if value is None else f'{value:.2f}'


class TicketDetailsSerializer(serializers.ModelSerializer):
    published_fare = serializers.SerializerMethodField()
    net_commission = serializers.SerializerMethodField()
    commission_given = serializers.SerializerMethodField()
    balance_commission = serializers.SerializerMethodField()

    class Meta:
        model = TicketDetails
        fields = [
            'passengers', 'airline', 'pnr', 'departure_date', 'return_date', 'route', 'vendor',
            'published_fare', 'net_commission', 'commission_given', 'balance_commission',
        ]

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
        fields = ['service_type', 'provider', 'service_date', 'duration', 'vendor']


class PackageComponentSerializer(serializers.ModelSerializer):
    selling_price = serializers.SerializerMethodField()
    cost_price = serializers.SerializerMethodField()
    foreign_amount = serializers.SerializerMethodField()

    class Meta:
        model = PackageComponent
        fields = ['id', 'position', 'kind', 'details', 'selling_price', 'cost_price', 'foreign_amount']

    def get_selling_price(self, obj):
        return _money(obj.selling_price)

    def get_cost_price(self, obj):
        return _money(obj.cost_price)

    def get_foreign_amount(self, obj):
        return _money(obj.foreign_amount)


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

    class Meta:
        model = ServiceRequest
        fields = [
            'id', 'service', 'reference', 'title', 'status', 'approval_stage', 'payment_type', 'party_type',
            'client_name', 'selling_price', 'passengers', 'pnr', 'submitted_by', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_selling_price(self, obj):
        return _money(obj.selling_price)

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


class ServiceRequestDetailSerializer(ServiceRequestListSerializer):
    ticket = serializers.SerializerMethodField()
    visa = serializers.SerializerMethodField()
    hotel = serializers.SerializerMethodField()
    other_service = serializers.SerializerMethodField()
    package = serializers.SerializerMethodField()
    components = serializers.SerializerMethodField()
    client_id = serializers.UUIDField(read_only=True)
    cost_price = serializers.SerializerMethodField()
    revenue = serializers.SerializerMethodField()
    foreign_amount = serializers.SerializerMethodField()
    exchange_rate = serializers.SerializerMethodField()
    amount_paid = serializers.SerializerMethodField()
    evidence = serializers.SerializerMethodField()
    credit = serializers.SerializerMethodField()
    decisions = ApprovalDecisionSerializer(many=True, read_only=True)
    allowed = serializers.SerializerMethodField()

    class Meta(ServiceRequestListSerializer.Meta):
        fields = ServiceRequestListSerializer.Meta.fields + [
            'ticket', 'visa', 'hotel', 'other_service', 'package', 'components', 'client_id', 'cost_price', 'revenue', 'foreign_currency', 'foreign_amount', 'exchange_rate',
            'amount_paid', 'evidence', 'credit', 'decisions', 'closed_reason', 'completed_at', 'created_from',
            'allowed',
        ]
        read_only_fields = fields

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

    def get_foreign_amount(self, obj):
        return _money(obj.foreign_amount)

    def get_exchange_rate(self, obj):
        return None if obj.exchange_rate is None else f'{obj.exchange_rate.normalize():f}'

    def get_amount_paid(self, obj):
        return _money(obj.amount_paid)

    def get_evidence(self, obj):
        if not obj.evidence_key:
            return None
        return {
            'object_key': obj.evidence_key, 'file_name': obj.evidence_name,
            'content_type': obj.evidence_type, 'size': obj.evidence_size,
        }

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
        user = self.context['request'].user
        mine = obj.submitted_by_id == user.pk
        decide = services.can_decide(user, obj)
        return {
            'approve': decide,
            'reject': decide,
            'complete': mine and obj.status in (ServiceRequest.Status.SUBMITTED, ServiceRequest.Status.APPROVED),
            'cancel': mine and obj.status in ServiceRequest.OPEN_STATUSES,
            'copy': mine and obj.status in (ServiceRequest.Status.CANCELLED, ServiceRequest.Status.REJECTED),
        }


class RequestEventSerializer(serializers.ModelSerializer):
    actor = UserSummarySerializer(read_only=True)

    class Meta:
        model = RequestEvent
        fields = ['id', 'action', 'actor', 'note', 'created_at']
        read_only_fields = fields


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000, trim_whitespace=True)


class EvidenceUploadSerializer(serializers.Serializer):
    file_name = serializers.CharField(max_length=255)
    content_type = serializers.CharField(max_length=100)
    size = serializers.IntegerField(min_value=1)
