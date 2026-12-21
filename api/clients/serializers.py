from django.db.models.functions import Lower
from rest_framework import serializers

from common.serializers import UserSummarySerializer

from . import people
from .models import CashClient, CashClientChange, CashClientImport, CreditClient, CreditClientChange, CreditClientImport
from .validation import CASH_CLEANERS, CLEANERS, FieldError

MONEY_FIELDS = ('credit_limit', 'credit_utilization')


class CreditClientSerializer(serializers.ModelSerializer):
    available_balance = serializers.SerializerMethodField()
    created_by = UserSummarySerializer(read_only=True)
    updated_by = UserSummarySerializer(read_only=True)
    relationship_manager = UserSummarySerializer(read_only=True)
    referrer = UserSummarySerializer(read_only=True)

    class Meta:
        model = CreditClient
        fields = [
            'id', 'name', 'tin', 'contact_person', 'phone', 'email', 'address',
            'credit_limit', 'credit_days', 'credit_utilization', 'available_balance',
            'currency', 'status', 'notes', 'relationship_manager', 'referrer',
            'created_by', 'updated_by', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_available_balance(self, obj):
        return f'{obj.available_balance:.2f}'


class _CleanedField(serializers.Field):
    """Runs the shared rule for one field (clients.validation), the same one the import uses."""

    def __init__(self, field, cleaners=CLEANERS, **kwargs):
        self.rule = cleaners[field]
        self.money = field in MONEY_FIELDS
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        from service_requests.validation import without_controls

        try:
            return self.rule(without_controls(data))
        except FieldError as error:
            raise serializers.ValidationError(str(error))

    def to_representation(self, value):
        return f'{value:.2f}' if self.money else value


class PersonField(serializers.PrimaryKeyRelatedField):
    """A relationship manager or referrer, by user id, from those allowed now
    (clients.people). Optional: null clears it."""

    def __init__(self, kind, **kwargs):
        self.kind = kind
        kwargs.setdefault('required', False)
        kwargs.setdefault('allow_null', True)
        super().__init__(**kwargs)
        self.error_messages['does_not_exist'] = people.NOT_ALLOWED[kind]
        self.error_messages['incorrect_type'] = people.NOT_ALLOWED[kind]

    def get_queryset(self):
        return people.choices(self.kind)


class CreditClientWriteSerializer(serializers.ModelSerializer):
    """Create (name, contact person, phone, email, address, credit limit and
    credit days required; TIN, relationship manager and referrer optional) and
    partial update. The address is required since 2026-12-18."""

    name = _CleanedField('name')
    tin = _CleanedField('tin', required=False)
    contact_person = _CleanedField('contact_person')
    phone = _CleanedField('phone')
    email = _CleanedField('email')
    address = _CleanedField('address')
    credit_limit = _CleanedField('credit_limit')
    credit_days = _CleanedField('credit_days')
    credit_utilization = _CleanedField('credit_utilization', required=False)
    currency = _CleanedField('currency', required=False)
    status = _CleanedField('status', required=False)
    notes = _CleanedField('notes', required=False)
    relationship_manager_id = PersonField(people.RELATIONSHIP_MANAGER, source='relationship_manager')
    referrer_id = PersonField(people.REFERRER, source='referrer')

    class Meta:
        model = CreditClient
        fields = [
            'name', 'tin', 'contact_person', 'phone', 'email', 'address', 'credit_limit',
            'credit_days', 'credit_utilization', 'currency', 'status', 'notes',
            'relationship_manager_id', 'referrer_id',
        ]

    def _others(self):
        queryset = CreditClient.objects.all()
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        return queryset

    def validate_name(self, value):
        if self._others().annotate(name_key=Lower('name')).filter(name_key=value.lower()).exists():
            raise serializers.ValidationError('A client with this name already exists.')
        return value

    def validate_tin(self, value):
        if value and self._others().filter(tin=value).exists():
            raise serializers.ValidationError('A client with this TIN already exists.')
        return value


class CreditClientChangeSerializer(serializers.ModelSerializer):
    changed_by = UserSummarySerializer(read_only=True)
    file_name = serializers.CharField(source='client_import.file_name', default=None, read_only=True)

    class Meta:
        model = CreditClientChange
        fields = ['id', 'source', 'changed_by', 'changes', 'file_name', 'note', 'created_at']
        read_only_fields = fields


class CreditClientImportSerializer(serializers.ModelSerializer):
    uploaded_by = UserSummarySerializer(read_only=True)

    class Meta:
        model = CreditClientImport
        fields = [
            'id', 'file_name', 'uploaded_by', 'rows', 'created_count', 'updated_count', 'rejected_count', 'created_at',
        ]
        read_only_fields = fields


# Cash clients (2026-12-09) ---------------------------------------------------

class CashClientSerializer(serializers.ModelSerializer):
    created_by = UserSummarySerializer(read_only=True)
    updated_by = UserSummarySerializer(read_only=True)
    relationship_manager = UserSummarySerializer(read_only=True)
    referrer = UserSummarySerializer(read_only=True)

    class Meta:
        model = CashClient
        fields = [
            'id', 'name', 'tin', 'contact_person', 'phone', 'email', 'address', 'status', 'notes',
            'relationship_manager', 'referrer', 'created_by', 'updated_by', 'created_at', 'updated_at',
        ]
        read_only_fields = fields


def _cash(field, **kwargs):
    return _CleanedField(field, cleaners=CASH_CLEANERS, **kwargs)


class CashClientWriteSerializer(serializers.ModelSerializer):
    """Create (only the name required) and partial update."""

    name = _cash('name')
    tin = _cash('tin', required=False)
    contact_person = _cash('contact_person', required=False)
    phone = _cash('phone', required=False)
    email = _cash('email', required=False)
    address = _cash('address', required=False)
    status = _cash('status', required=False)
    notes = _cash('notes', required=False)
    relationship_manager_id = PersonField(people.RELATIONSHIP_MANAGER, source='relationship_manager')
    referrer_id = PersonField(people.REFERRER, source='referrer')

    class Meta:
        model = CashClient
        fields = [
            'name', 'tin', 'contact_person', 'phone', 'email', 'address', 'status', 'notes',
            'relationship_manager_id', 'referrer_id',
        ]

    def _others(self):
        queryset = CashClient.objects.all()
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        return queryset

    def validate_name(self, value):
        if self._others().annotate(name_key=Lower('name')).filter(name_key=value.lower()).exists():
            raise serializers.ValidationError('A cash client with this name already exists.')
        return value

    def validate_tin(self, value):
        if value and self._others().filter(tin=value).exists():
            raise serializers.ValidationError('A cash client with this TIN already exists.')
        return value


class CashClientChangeSerializer(CreditClientChangeSerializer):
    class Meta(CreditClientChangeSerializer.Meta):
        model = CashClientChange


class CashClientImportSerializer(CreditClientImportSerializer):
    class Meta(CreditClientImportSerializer.Meta):
        model = CashClientImport

