"""Service requests: what Tourism / Operations used to send as approval emails.

A request is checked when it is submitted and goes straight through, except a
credit request that would take the client below zero, which needs two
approvals (first stage, then the ED). Once through, it is done (there is no
"completed" step since 2026-12-07) and joins the daily review: the head of
Operations reviews each day's transactions, and Tourism Accounts closes the
day, which locks them (service_requests/review.py).

Tickets (client and affiliate tickets share one form), visas, hotel bookings
and other services exist so far. Each service has its own details model, with
exactly the fields of its approval email template, next to the shared
ServiceRequest.
"""

import uuid

from django.conf import settings
from django.db import models

from common.models import CreatedAtModel, TimeStampedModel

MONEY = {'max_digits': 18, 'decimal_places': 2}


class Service(models.TextChoices):
    TICKET = 'ticket', 'Ticket'
    VISA = 'visa', 'Visa'
    HOTEL = 'hotel', 'Hotel booking'
    OTHER = 'other_service', 'Other service'
    PACKAGE = 'travel_package', 'Travel package'


# Reference prefix and title label for each service: TKT-2026-00042, [TICKET].
SERVICE_CODES = {
    Service.TICKET: ('TKT', 'TICKET'),
    Service.VISA: ('VSA', 'VISA'),
    Service.HOTEL: ('HTL', 'HOTEL'),
    Service.OTHER: ('SVC', 'SERVICE'),
    Service.PACKAGE: ('PKG', 'TRAVEL PACKAGE'),
}


class Audience(TimeStampedModel):
    """Who takes part in a service, and how. Admins edit these in Django admin,
    so people can be added or removed without a release.

    A row names a group of people: the members of a unit, a unit's supervisor,
    a department's line manager, or everyone with a role.
    """

    class Purpose(models.TextChoices):
        SUBMIT = 'submit', 'Can submit'
        VIEW = 'view', 'Can view every request'
        NOTIFY = 'notify', 'Notified of every request'
        FIRST_APPROVAL = 'first_approval', 'Gives the first approval'
        FINAL_APPROVAL = 'final_approval', 'Gives the final approval'
        REVIEW = 'review', "Reviews the day's transactions"
        # These three see only requests that have been reviewed.
        VIEW_REVIEWED = 'view_reviewed', 'Can view reviewed requests only'
        CLOSE_DAY = 'close_day', 'Closes the day (sees reviewed requests only)'
        EXPORT = 'export', 'Exports reviewed transactions (sees reviewed requests only)'

    class Kind(models.TextChoices):
        UNIT_MEMBERS = 'unit_members', 'Members of a unit'
        UNIT_SUPERVISOR = 'unit_supervisor', "A unit's supervisor"
        DEPARTMENT_MANAGER = 'department_manager', "A department's line manager"
        ROLE = 'role', 'Everyone with a role'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service = models.CharField(max_length=20, choices=Service.choices)
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    unit = models.ForeignKey('organization.Unit', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    department = models.ForeignKey(
        'organization.Department', on_delete=models.CASCADE, null=True, blank=True, related_name='+',
    )
    role = models.ForeignKey('organization.Role', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['service', 'purpose', 'kind']
        constraints = [
            models.CheckConstraint(
                name='audience_target_matches_kind',
                condition=(
                    models.Q(kind__in=['unit_members', 'unit_supervisor'], unit__isnull=False)
                    | models.Q(kind='department_manager', department__isnull=False)
                    | models.Q(kind='role', role__isnull=False)
                ),
            ),
        ]

    def __str__(self):
        target = self.unit or self.department or self.role
        return f'{self.get_service_display()}: {self.get_purpose_display()} - {self.get_kind_display()} ({target})'


class ServiceRequest(TimeStampedModel):
    class Status(models.TextChoices):
        SUBMITTED = 'submitted', 'Submitted'
        PENDING_APPROVAL = 'pending_approval', 'Pending approval'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        CANCELLED = 'cancelled', 'Cancelled'
        # An issued booking undone at no cost, on the day it was submitted.
        VOIDED = 'voided', 'Voided'

    class ReviewStatus(models.TextChoices):
        # Not in the daily review: waiting for approval, rejected or cancelled.
        NONE = '', 'Not in review'
        AWAITING = 'awaiting', 'Awaiting review'
        REVIEWED = 'reviewed', 'Reviewed'
        CHANGES_REQUESTED = 'changes_requested', 'Changes requested'

    class PaymentType(models.TextChoices):
        CASH = 'cash', 'Cash'
        CREDIT = 'credit', 'Credit'

    class PartyType(models.TextChoices):
        CLIENT = 'client', 'Client'
        AFFILIATE = 'affiliate', 'Affiliate'

    class ApprovalStage(models.TextChoices):
        NONE = '', 'None'
        FIRST = 'first', 'First approval'
        FINAL = 'final', 'Final approval'

    OPEN_STATUSES = (Status.SUBMITTED, Status.PENDING_APPROVAL, Status.APPROVED)
    # The request went through: it is a transaction of its review day.
    THROUGH_STATUSES = (Status.SUBMITTED, Status.APPROVED)
    # Over: it gives up its PNRs, its evidence file and its place in the review.
    CLOSED_STATUSES = (Status.CANCELLED, Status.REJECTED, Status.VOIDED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service = models.CharField(max_length=20, choices=Service.choices)
    reference = models.CharField(max_length=20, unique=True)
    # [TICKET] Client: [AFRIWINGS_STELLA CHIZENA ENOCK | Amount: ₦149,300], fixed at submission.
    title = models.CharField(max_length=400)
    status = models.CharField(max_length=20, choices=Status.choices)
    approval_stage = models.CharField(max_length=10, choices=ApprovalStage.choices, default='', blank=True)

    payment_type = models.CharField(max_length=10, choices=PaymentType.choices)
    party_type = models.CharField(max_length=10, choices=PartyType.choices)
    client = models.ForeignKey(
        'clients.CreditClient', on_delete=models.PROTECT, null=True, blank=True, related_name='service_requests',
    )
    # The client's or affiliate's name: typed for cash, the credit client's name for credit.
    client_name = models.CharField(max_length=200)

    # Pricing, in Naira (worked out from the amounts typed when it is priced in
    # another currency; validation.py).
    selling_price = models.DecimalField(**MONEY)
    cost_price = models.DecimalField(**MONEY)
    revenue = models.DecimalField(**MONEY)
    # The currency the transaction is priced in, when not Naira, with its rate
    # and the prices as typed in it (since 2026-12-07; before, these columns
    # held an "amount in other currency" checked against the Naira price).
    pricing_currency = models.CharField(max_length=3, blank=True, db_column='foreign_currency')
    pricing_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True, db_column='exchange_rate')
    foreign_selling_price = models.DecimalField(**MONEY, null=True, blank=True, db_column='foreign_amount')
    foreign_cost_price = models.DecimalField(**MONEY, null=True, blank=True)
    foreign_revenue = models.DecimalField(**MONEY, null=True, blank=True)

    # Cash: what the client paid in Naira, and the proof (an image or a PDF in
    # private storage). Paid in another currency: that currency, its rate and
    # the amount as typed.
    amount_paid = models.DecimalField(**MONEY, null=True, blank=True)
    payment_currency = models.CharField(max_length=3, blank=True, default='', db_default='')
    payment_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    foreign_amount_paid = models.DecimalField(**MONEY, null=True, blank=True)
    evidence_key = models.CharField(max_length=500, blank=True)
    evidence_name = models.CharField(max_length=255, blank=True)
    evidence_type = models.CharField(max_length=100, blank=True)
    evidence_size = models.PositiveIntegerField(null=True, blank=True)

    # Credit: what the request takes from the client's balance (in the client's
    # currency) and the client's credit status when it was submitted.
    requested_amount = models.DecimalField(**MONEY, null=True, blank=True)
    requested_currency = models.CharField(max_length=3, blank=True)
    credit_limit_at_submit = models.DecimalField(**MONEY, null=True, blank=True)
    utilization_at_submit = models.DecimalField(**MONEY, null=True, blank=True)
    # Whether requested_amount has been added to the client's utilization (and
    # so must be given back if the request is cancelled).
    utilization_applied = models.BooleanField(default=False)

    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    # Optional (clients.people). A credit request copies its client's two people
    # when it is submitted, and keeps them if the client's change later; a cash
    # request has them picked on the form.
    relationship_manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    referrer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    # "New request from this one": the cancelled request it was copied from.
    created_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # No longer set (the "completed" step was removed on 2026-12-07); kept so no data is dropped.
    completed_at = models.DateTimeField(null=True, blank=True)
    closed_reason = models.TextField(blank=True)  # why it was cancelled or rejected
    # Made by the form once and sent with every attempt, so a retry after a lost
    # response returns the request already made instead of making another.
    client_token = models.UUIDField(null=True, blank=True, editable=False)

    # The daily review (service_requests/review.py), separate from the status.
    review_status = models.CharField(
        max_length=20, choices=ReviewStatus.choices, blank=True, default='', db_default='',
    )
    # The Lagos date it went through (submitted, or given the final approval).
    # It keeps it when changes are made, so it stays in that day's review.
    review_day = models.DateField(null=True, blank=True)
    # The last review. Kept when the reviewer reopens it, so those who see only
    # reviewed requests can still follow it.
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    # Why the reviewer asked for changes (while they are pending).
    review_note = models.TextField(blank=True, default='', db_default='')

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', '-created_at']), models.Index(fields=['service', '-created_at']),
            models.Index(fields=['review_day', 'review_status']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['submitted_by', 'client_token'], condition=models.Q(client_token__isnull=False),
                name='service_request_unique_client_token',
            ),
            # One payment evidence file belongs to one live request; a cancelled,
            # rejected or voided one gives it up (a copy of that request reuses it).
            models.UniqueConstraint(
                fields=['evidence_key'],
                condition=~models.Q(evidence_key='') & ~models.Q(status__in=['cancelled', 'rejected', 'voided']),
                name='service_request_unique_live_evidence',
            ),
        ]

    def __str__(self):
        return f'{self.reference} {self.title}'

    @classmethod
    def still_open(cls):
        """Requests whose credit can still move (be given back or changed): open,
        and not in a closed review day."""
        closed_days = ReviewDay.objects.filter(closed_at__isnull=False).values('day')
        return models.Q(status__in=cls.OPEN_STATUSES) & ~models.Q(review_day__in=closed_days)

    @property
    def excess_received(self):
        """Cash received above the selling price: (amount, currency), in the
        payment's currency when it is the pricing's (as typed), otherwise in
        Naira; None when there is no excess."""
        if self.payment_type != self.PaymentType.CASH or self.amount_paid is None:
            return None
        if self.payment_currency == self.pricing_currency and self.payment_currency:
            if self.foreign_amount_paid is None or self.foreign_selling_price is None:
                return None
            excess, currency = self.foreign_amount_paid - self.foreign_selling_price, self.payment_currency
        else:
            excess, currency = self.amount_paid - self.selling_price, 'NGN'
        return (excess, currency) if excess > 0 else None

    @property
    def available_at_submit(self):
        if self.credit_limit_at_submit is None or self.utilization_at_submit is None:
            return None
        return self.credit_limit_at_submit - self.utilization_at_submit

    @property
    def balance_after_request(self):
        available = self.available_at_submit
        if available is None or self.requested_amount is None:
            return None
        return available - self.requested_amount


class TicketDetails(models.Model):
    request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, primary_key=True, related_name='ticket')
    passengers = models.JSONField(default=list)
    airline = models.CharField(max_length=100)
    pnr = models.CharField('PNR', max_length=8)
    # The PNR while the request is open or completed, empty once it is cancelled
    # or rejected. Unique, so two live requests can never share a PNR.
    active_pnr = models.CharField(max_length=8, null=True, blank=True, unique=True)
    departure_date = models.DateField()
    return_date = models.DateField(null=True, blank=True)
    route = models.CharField(max_length=100)
    vendor = models.CharField(max_length=150)
    # The optional discount section (required for affiliates), in Naira.
    published_fare = models.DecimalField(**MONEY, null=True, blank=True)
    net_commission = models.DecimalField(**MONEY, null=True, blank=True)
    commission_given = models.DecimalField(**MONEY, null=True, blank=True)
    balance_commission = models.DecimalField(**MONEY, null=True, blank=True)
    # The discount in another currency: that currency, its rate and the amounts as typed.
    discount_currency = models.CharField(max_length=3, blank=True, default='', db_default='')
    discount_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    foreign_published_fare = models.DecimalField(**MONEY, null=True, blank=True)
    foreign_net_commission = models.DecimalField(**MONEY, null=True, blank=True)
    foreign_commission_given = models.DecimalField(**MONEY, null=True, blank=True)
    foreign_balance_commission = models.DecimalField(**MONEY, null=True, blank=True)

    def __str__(self):
        return f'{self.pnr} ({self.route})'


class VisaDetails(models.Model):
    request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, primary_key=True, related_name='visa')
    applicants = models.JSONField(default=list)
    country = models.CharField(max_length=100)
    visa_type = models.CharField(max_length=100)
    vendor = models.CharField(max_length=150)

    def __str__(self):
        return f'{self.country} {self.visa_type}'


class HotelDetails(models.Model):
    request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, primary_key=True, related_name='hotel')
    guests = models.JSONField(default=list)
    check_in = models.DateField()
    check_out = models.DateField()
    hotel_name = models.CharField(max_length=150)
    location = models.CharField('Location (city, country)', max_length=150)
    room_type = models.CharField(max_length=150, blank=True)
    vendor = models.CharField('Vendor / booking platform', max_length=150)

    def __str__(self):
        return f'{self.hotel_name}, {self.location}'


class OtherServiceDetails(models.Model):
    request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, primary_key=True, related_name='other_service')
    service_type = models.CharField(max_length=100)
    provider = models.CharField('Service provider / company', max_length=150)
    service_date = models.DateField()
    duration = models.CharField(max_length=100)
    vendor = models.CharField('Vendor / supplier', max_length=150)

    def __str__(self):
        return self.service_type


class PackageDetails(models.Model):
    """The travel package template's own part: who travels, when, and the package."""

    request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, primary_key=True, related_name='package')
    travellers = models.JSONField(default=list)
    travel_start = models.DateField()
    travel_end = models.DateField(null=True, blank=True)
    package_name = models.CharField('Package name / description', max_length=200)
    primary_vendor = models.CharField('Primary vendor / coordinator', max_length=150)

    def __str__(self):
        return self.package_name


class PackageComponent(models.Model):
    """One flight, hotel, visa or other service in a travel package. `details`
    holds that service's own fields, checked by the same rules as a standalone
    request of it (service_requests/validation.py)."""

    class Kind(models.TextChoices):
        TICKET = 'ticket', 'Flight'
        HOTEL = 'hotel', 'Hotel'
        VISA = 'visa', 'Visa'
        OTHER = 'other_service', 'Other service'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name='components')
    position = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=20, choices=Kind.choices)
    details = models.JSONField(default=dict)
    # In Naira. A flight's discount (with its own currency, when it has one) is in `details`.
    selling_price = models.DecimalField(**MONEY)
    cost_price = models.DecimalField(**MONEY)
    # As typed, when the package is priced in another currency.
    foreign_selling_price = models.DecimalField(**MONEY, null=True, blank=True, db_column='foreign_amount')
    foreign_cost_price = models.DecimalField(**MONEY, null=True, blank=True)

    class Meta:
        ordering = ['request', 'position']

    def __str__(self):
        return f'{self.get_kind_display()} {self.position + 1}'


class PnrClaim(models.Model):
    """A PNR held by a live request (a ticket, or a flight in a package). One
    row per PNR, so two live requests can never share one; the row goes when
    its request is cancelled or rejected."""

    pnr = models.CharField('PNR', max_length=8, primary_key=True)
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name='pnr_claims')

    def __str__(self):
        return self.pnr


class ApprovalDecision(CreatedAtModel):
    class Decision(models.TextChoices):
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name='decisions')
    stage = models.CharField(max_length=10, choices=ServiceRequest.ApprovalStage.choices)
    decision = models.CharField(max_length=10, choices=Decision.choices)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ['created_at']


class RequestEvent(CreatedAtModel):
    """The request's history, shown on its page."""

    class Action(models.TextChoices):
        SUBMITTED = 'submitted', 'Submitted'
        SENT_FOR_APPROVAL = 'sent_for_approval', 'Sent for approval'
        FIRST_APPROVED = 'first_approved', 'First approval given'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        # Only on requests from before 2026-12-07, when requests were marked completed.
        COMPLETED = 'completed', 'Completed'
        CANCELLED = 'cancelled', 'Cancelled'
        REVIEWED = 'reviewed', 'Reviewed'
        CHANGES_REQUESTED = 'changes_requested', 'Changes requested'
        REOPENED = 'reopened', 'Reopened'
        RESUBMITTED = 'resubmitted', 'Changed and resubmitted'
        VOIDED = 'voided', 'Voided'
        # A comment (`note`). Comments cannot be changed or removed.
        COMMENTED = 'commented', 'Commented'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    action = models.CharField(max_length=20, choices=Action.choices)
    note = models.TextField(blank=True)
    # A resubmission's changes: [[label, old, new], ...] as text, in form order.
    changes = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class ReviewDay(models.Model):
    """A day of the review, once something has happened to it: when Tourism
    Accounts was told it was fully reviewed, and when they closed it. A closed
    day's transactions can no longer be changed or cancelled."""

    day = models.DateField(primary_key=True)
    reviewed_notice_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )

    class Meta:
        ordering = ['-day']

    def __str__(self):
        return f'{self.day:%d %b %Y}' + (' (closed)' if self.closed_at else '')


class ReferenceCounter(models.Model):
    """The last number used for a service in a year (TKT-2026-00042)."""

    service = models.CharField(max_length=20, choices=Service.choices)
    year = models.PositiveIntegerField()
    last = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['service', 'year'], name='reference_counter_unique')]
