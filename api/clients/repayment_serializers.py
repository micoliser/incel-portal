"""Repayments (2026-12-18). Apart from serializers.py, which
service_requests.validation imports (this module imports it)."""
from decimal import Decimal

from rest_framework import serializers

from common.serializers import UserSummarySerializer
from service_requests.validation import EvidenceSerializer, PlainCharField

from .models import CreditClientRepayment


class CreditClientRepaymentSerializer(serializers.ModelSerializer):
    """A repayment as shown on the client's page; its proof opens through its `proof` link."""

    recorded_by = UserSummarySerializer(read_only=True)
    reversed_by = UserSummarySerializer(read_only=True)
    amount = serializers.SerializerMethodField()
    utilization_before = serializers.SerializerMethodField()
    utilization_after = serializers.SerializerMethodField()

    class Meta:
        model = CreditClientRepayment
        fields = [
            'id', 'amount', 'currency', 'paid_on', 'note', 'proof_name', 'proof_type', 'recorded_by', 'created_at',
            'utilization_before', 'utilization_after', 'reversed_at', 'reversed_by', 'reversal_reason',
        ]
        read_only_fields = fields

    def get_amount(self, obj):
        return f'{obj.amount:.2f}'

    def get_utilization_before(self, obj):
        return f'{obj.utilization_before:.2f}'

    def get_utilization_after(self, obj):
        return f'{obj.utilization_after:.2f}'


class RecordRepaymentSerializer(serializers.Serializer):
    """`check_only`: check the figures before the proof is uploaded (the proof
    is then left out); otherwise the proof, uploaded through
    /service-requests/evidence-upload, is required."""

    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal('0.01'))
    paid_on = serializers.DateField()
    note = PlainCharField(max_length=500, required=False, allow_blank=True, default='', trim_whitespace=True)
    proof = EvidenceSerializer(required=False, allow_null=True)
    check_only = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if not attrs['check_only'] and not (attrs.get('proof') or {}).get('object_key'):
            raise serializers.ValidationError({'proof': ['Attach the proof of payment.']})
        return attrs


class ReverseRepaymentSerializer(serializers.Serializer):
    reason = PlainCharField(max_length=500, trim_whitespace=True)
