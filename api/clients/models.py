"""Credit clients: companies the business lets take services on credit, up to a limit.

Available balance is never stored: it is always credit limit minus credit
utilization (`CreditClient.available_balance`). Tourism Accounts records what a
client pays back (`CreditClientRepayment`, 2026-12-18), which lowers the utilization.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import Lower

from common.models import CreatedAtModel, TimeStampedModel


class Currency(models.TextChoices):
    NGN = 'NGN', 'Naira (NGN)'
    USD = 'USD', 'US Dollar (USD)'
    AED = 'AED', 'UAE Dirham (AED)'
    GBP = 'GBP', 'Pound Sterling (GBP)'
    EUR = 'EUR', 'Euro (EUR)'


MONEY = {'max_digits': 18, 'decimal_places': 2}


class CreditClient(TimeStampedModel):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        INACTIVE = 'inactive', 'Inactive'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    # Optional. Stored without spaces (clients.validation.clean_tin), so
    # uniqueness ignores spacing; unique only when given.
    tin = models.CharField('TIN', max_length=20, blank=True, db_default='')
    # Contact person, phone and email are required by the form and the import
    # (clients.validation); the columns allow blank only for rows saved before that.
    contact_person = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(max_length=254, blank=True)
    address = models.TextField(max_length=500, blank=True)
    credit_limit = models.DecimalField(**MONEY, validators=[MinValueValidator(Decimal('0.01'))])
    credit_days = models.PositiveIntegerField()
    credit_utilization = models.DecimalField(**MONEY, default=Decimal('0'), validators=[MinValueValidator(Decimal('0'))])
    currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.NGN)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    notes = models.TextField(max_length=2000, blank=True)
    # Optional (clients.people): who manages the client (from Sales) and who
    # introduced it (any member of staff). Copied onto each credit request.
    relationship_manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    referrer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(Lower('name'), name='credit_client_name_unique_ci'),
            models.UniqueConstraint('tin', condition=~models.Q(tin=''), name='credit_client_tin_unique'),
            models.CheckConstraint(condition=models.Q(credit_limit__gt=0), name='credit_client_limit_positive'),
            models.CheckConstraint(condition=models.Q(credit_utilization__gte=0), name='credit_client_utilization_not_negative'),
        ]

    def __str__(self):
        return self.name

    @property
    def available_balance(self):
        return self.credit_limit - self.credit_utilization

    def currency_change_problem(self, *, sets_utilization=False):
        """Why this client's currency cannot be changed now, or ''.

        Requests store their amount in the client's currency, so the currency is
        fixed while any request's credit can still move (ServiceRequest.still_open). The utilization is a figure in the
        current currency too, so a change must also set it (unless it is 0).
        """
        from service_requests.models import ServiceRequest

        if self.service_requests.filter(ServiceRequest.still_open()).exists():
            return (
                'The currency cannot be changed while this client has open requests '
                '(waiting for approval, not yet reviewed, being edited after review, or submitted today).'
            )
        if self.credit_utilization and not sets_utilization:
            return (
                'This client has a credit utilization in its current currency. '
                'Enter the credit utilization in the new currency in the same change.'
            )
        return ''


class CreditClientChange(CreatedAtModel):
    """One change to a client: who made it, how (by hand or by an import), and old and new values."""

    class Source(models.TextChoices):
        CREATED = 'created', 'Created'
        EDITED = 'edited', 'Edited'
        IMPORTED = 'imported', 'Imported'
        # Utilization moved by a service request (taken when a credit request
        # goes through, given back when it is cancelled).
        REQUEST = 'request', 'Service request'
        # Utilization lowered by a repayment Tourism Accounts recorded, and raised
        # again when one is reversed (2026-12-18).
        REPAYMENT = 'repayment', 'Repayment'
        REVERSAL = 'reversal', 'Repayment reversed'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey(CreditClient, on_delete=models.CASCADE, related_name='changes')
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    source = models.CharField(max_length=10, choices=Source.choices)
    client_import = models.ForeignKey(
        'CreditClientImport', on_delete=models.SET_NULL, null=True, blank=True, related_name='changes',
    )
    # {field: [old, new]} with values as text; empty for a newly created client.
    changes = models.JSONField(default=dict, blank=True)
    # What caused it, when not the form or an import, e.g. "TKT-2026-00042 submitted".
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-created_at']


class CreditClientRepayment(CreatedAtModel):
    """Money a credit client paid back, recorded by Tourism Accounts with its
    proof (2026-12-18). It lowers the utilization, so the available balance goes
    up. It cannot be changed or deleted: a mistake is reversed (with a reason),
    which puts the amount back on the utilization."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey(CreditClient, on_delete=models.PROTECT, related_name='repayments')
    # In the client's currency at the time.
    amount = models.DecimalField(**MONEY, validators=[MinValueValidator(Decimal('0.01'))])
    currency = models.CharField(max_length=3, choices=Currency.choices)
    paid_on = models.DateField()
    note = models.TextField(max_length=500, blank=True, default='')
    proof_key = models.CharField(max_length=500, db_index=True)
    proof_name = models.CharField(max_length=255)
    proof_type = models.CharField(max_length=100)
    proof_size = models.PositiveIntegerField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    utilization_before = models.DecimalField(**MONEY)
    utilization_after = models.DecimalField(**MONEY)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    reversal_reason = models.TextField(max_length=500, blank=True, default='')

    class Meta:
        ordering = ['-paid_on', '-created_at']
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='credit_client_repayment_positive'),
            models.UniqueConstraint(fields=['proof_key'], name='credit_client_repayment_unique_proof'),
        ]

    def __str__(self):
        return f'{self.client} repaid {self.currency} {self.amount:,.2f} on {self.paid_on}'


class CreditClientImport(CreatedAtModel):
    """A confirmed spreadsheet import (previews are not recorded)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    file_name = models.CharField(max_length=255)
    rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-created_at']


class CashClient(TimeStampedModel):
    """A client who pays cash (2026-12-09): the credit client's fields without
    the credit ones (limit, days, utilization, currency). Only the name is
    required. A company can be both a cash and a credit client: names and TINs
    are unique among cash clients only."""

    Status = CreditClient.Status

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    tin = models.CharField('TIN', max_length=20, blank=True, default='')
    contact_person = models.CharField(max_length=150, blank=True, default='')
    phone = models.CharField(max_length=30, blank=True, default='')
    email = models.EmailField(max_length=254, blank=True, default='')
    address = models.TextField(max_length=500, blank=True, default='')
    status = models.CharField(max_length=10, choices=CreditClient.Status.choices, default=CreditClient.Status.ACTIVE)
    notes = models.TextField(max_length=2000, blank=True, default='')
    # Optional (clients.people), as on a credit client; a cash request that picks
    # this client starts with them (the submitter can change them).
    relationship_manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    referrer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(Lower('name'), name='cash_client_name_unique_ci'),
            models.UniqueConstraint('tin', condition=~models.Q(tin=''), name='cash_client_tin_unique'),
        ]

    def __str__(self):
        return self.name


class CashClientChange(CreatedAtModel):
    """One change to a cash client, as CreditClientChange."""

    Source = CreditClientChange.Source

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey(CashClient, on_delete=models.CASCADE, related_name='changes')
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    source = models.CharField(max_length=10, choices=CreditClientChange.Source.choices)
    client_import = models.ForeignKey(
        'CashClientImport', on_delete=models.SET_NULL, null=True, blank=True, related_name='changes',
    )
    changes = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-created_at']


class CashClientImport(CreatedAtModel):
    """A confirmed cash client spreadsheet import."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    file_name = models.CharField(max_length=255)
    rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-created_at']
