"""Service requests: what Tourism / Operations used to send as approval emails.

A request is checked when it is submitted and goes straight through, except a
credit request that would take the client below zero, which needs two
approvals (first stage, then the ED). Once through, it is done (there is no
"completed" step since 2026-12-07) and joins the daily review: the head of
Operations reviews each day's transactions, and Tourism Accounts closes the
day, which locks them (service_requests/review.py).

Tickets (client and affiliate tickets share one form), visas, hotel bookings,
other services, travel packages and refunds of any of them exist. Each service has its own details model, with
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
    # A refund of a transaction that went through (stage G): linked to it.
    REFUND = 'refund', 'Refund'


# Reference prefix and title label for each service: TKT-2026-00042, [TICKET].
SERVICE_CODES = {
    Service.TICKET: ('TKT', 'TICKET'),
    Service.VISA: ('VSA', 'VISA'),
    Service.HOTEL: ('HTL', 'HOTEL'),
    Service.OTHER: ('SVC', 'SERVICE'),
    Service.PACKAGE: ('PKG', 'TRAVEL PACKAGE'),
    Service.REFUND: ('RFD', 'REFUND'),
}


class Audience(TimeStampedModel):
    """Who takes part in a service, and how. Admins edit these in Django admin,
    so people can be added or removed without a release.

    A row names a group of people: the members of a unit, a unit's supervisor,
    a department's line manager, everyone with a role, or one person
    (2026-12-21). Superusers also set most of them on the portal's Approval
    setup page (service_requests/setup.py).
    """

    class Purpose(models.TextChoices):
        SUBMIT = 'submit', 'Can submit'
        VIEW = 'view', 'Can view every request'
        NOTIFY = 'notify', 'Notified of every request'
        FIRST_APPROVAL = 'first_approval', 'Gives the first approval'
        FINAL_APPROVAL = 'final_approval', 'Gives the final approval'
        REVIEW = 'review', "Reviews the day's transactions"
        VIEW_REVIEWED = 'view_reviewed', 'Can view reviewed requests only'
        # Tourism Accounts. Stored as 'close_day' from when it closed days (removed 2026-12-08).
        ACCOUNTS = 'close_day', 'Tourism Accounts: pays out refunds, told of changes'
        EXPORT = 'export', 'Exports transactions'
        # Refunds only (stage G): Internal Control checks a refund after the
        # first approval and recommends it to the ED, or sends it back.
        RECOMMEND = 'recommend', 'Recommends refunds to the ED (Internal Control)'

    class Kind(models.TextChoices):
        UNIT_MEMBERS = 'unit_members', 'Members of a unit'
        UNIT_SUPERVISOR = 'unit_supervisor', "A unit's supervisor"
        DEPARTMENT_MANAGER = 'department_manager', "A department's line manager"
        ROLE = 'role', 'Everyone with a role'
        PERSON = 'person', 'One person'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service = models.CharField(max_length=20, choices=Service.choices)
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    unit = models.ForeignKey('organization.Unit', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    department = models.ForeignKey(
        'organization.Department', on_delete=models.CASCADE, null=True, blank=True, related_name='+',
    )
    role = models.ForeignKey('organization.Role', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    is_active = models.BooleanField(default=True)
    # The main people of a stage where someone acts (2026-12-22): only they are
    # emailed when it is the stage's turn (a unit's supervisor without their
    # backups). Nobody ticked, or none of them able to act on a request: everyone
    # in the stage who can act is emailed. Everyone here can still act.
    is_main = models.BooleanField(default=False, db_default=False)

    class Meta:
        ordering = ['service', 'purpose', 'kind']
        constraints = [
            models.CheckConstraint(
                name='audience_target_matches_kind',
                condition=(
                    models.Q(kind__in=['unit_members', 'unit_supervisor'], unit__isnull=False)
                    | models.Q(kind='department_manager', department__isnull=False)
                    | models.Q(kind='role', role__isnull=False)
                    | models.Q(kind='person', person__isnull=False)
                ),
            ),
        ]

    def __str__(self):
        target = self.unit or self.department or self.role or self.person
        return f'{self.get_service_display()}: {self.get_purpose_display()} - {self.get_kind_display()} ({target})'


class SupervisorBackup(TimeStampedModel):
    """A person who stands in for a unit's supervisor in service requests
    (2026-12-18: the head of Operations' backup). Wherever an audience names
    the unit's supervisor, it names this person too, at any time: they review,
    send on or back, grant edits and payments, and approve as the supervisor
    does. Nobody decides on their own request. Admins edit these in Django admin."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    unit = models.ForeignKey('organization.Unit', on_delete=models.CASCADE, related_name='supervisor_backups')
    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='supervisor_backups')
    is_active = models.BooleanField(default=True, db_default=True)

    class Meta:
        ordering = ['unit__name']
        verbose_name = "supervisor's backup"
        verbose_name_plural = "supervisors' backups"
        constraints = [
            models.UniqueConstraint(fields=['unit', 'person'], name='supervisor_backup_unique_person'),
        ]

    def __str__(self):
        return f'{self.person} for the supervisor of {self.unit}'


class EmailGroup(TimeStampedModel):
    """A shared mailbox that stands in for a unit's people in service request
    emails (decided 2026-12-18). Anyone told of an event who belongs to the
    unit (a member or its supervisor) is emailed at the group address instead
    of their own; in-app and push notices still go to each person.
    `every_request` is no longer used (2026-12-22: emails go only to whoever
    acts next, and to everyone involved when a request is made or ends).
    Superusers edit these on the Approval setup page."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=80)
    address = models.EmailField(unique=True)
    unit = models.ForeignKey('organization.Unit', on_delete=models.CASCADE, related_name='+')
    every_request = models.BooleanField(default=False, db_default=False)
    is_active = models.BooleanField(default=True, db_default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.name} <{self.address}>'


class PaymentCheck(models.Model):
    """Whether Tourism Accounts confirmed that a cash payment arrived
    (2026-12-21): the payment made at submission (on the request) and each
    later one. Confirmed with no date: reviewed before confirming began."""

    class Confirmation(models.TextChoices):
        WAITING = '', 'Not confirmed yet'
        CONFIRMED = 'confirmed', 'Confirmed'
        # It stays in the history but does not count: it is owed again.
        NOT_RECEIVED = 'not_received', 'Not received'

    payment_confirmation = models.CharField(
        max_length=20, choices=Confirmation.choices, blank=True, default='', db_default='',
    )
    payment_checked_at = models.DateTimeField(null=True, blank=True)
    payment_checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    payment_refusal = models.TextField(blank=True, default='', db_default='')  # why it was not received

    class Meta:
        abstract = True


class ServiceRequest(PaymentCheck, TimeStampedModel):
    class Status(models.TextChoices):
        SUBMITTED = 'submitted', 'Submitted'
        PENDING_APPROVAL = 'pending_approval', 'Pending approval'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        CANCELLED = 'cancelled', 'Cancelled'
        # An issued booking undone at no cost, on the day it was submitted.
        VOIDED = 'voided', 'Voided'
        # A refund Internal Control sent back to its submitter for changes.
        SENT_BACK = 'sent_back', 'Sent back'

    class ReviewStatus(models.TextChoices):
        # Not in the daily review: waiting for approval, rejected or cancelled.
        NONE = '', 'Not in review'
        AWAITING = 'awaiting', 'Awaiting review'
        REVIEWED = 'reviewed', 'Reviewed'
        CHANGES_REQUESTED = 'changes_requested', 'Changes requested'

    class EditStatus(models.TextChoices):
        NONE = '', 'None'
        REQUESTED = 'requested', 'Edit requested'
        GRANTED = 'granted', 'Edit granted'

    class EditKind(models.TextChoices):
        # What the submitter asked to do once it was reviewed (stage E, F).
        NONE = '', 'None'
        EDIT = 'edit', 'Edit'
        PAYMENT = 'payment', 'Add a payment'

    class PaymentStatus(models.TextChoices):
        # Cash only (stage F); '' for credit.
        NONE = '', 'None'
        NOT_PAID = 'not_paid', 'Not paid'
        PARTIALLY_PAID = 'partially_paid', 'Partially paid'
        PAID = 'paid', 'Paid'

    class RefundStatus(models.TextChoices):
        # A transaction's refunds the ED approved, against what the client paid (stage G).
        NONE = '', 'None'
        PARTLY_REFUNDED = 'partly_refunded', 'Partly refunded'
        REFUNDED = 'refunded', 'Refunded'

    class PaymentType(models.TextChoices):
        CASH = 'cash', 'Cash'
        CREDIT = 'credit', 'Credit'

    class PartyType(models.TextChoices):
        CLIENT = 'client', 'Client'
        AFFILIATE = 'affiliate', 'Affiliate'

    class ApprovalStage(models.TextChoices):
        NONE = '', 'None'
        # The head of Operations (the `review` audience, or their backup) looks
        # at it before it goes for approval (2026-12-18), then sends it on or back.
        REVIEW = 'review', 'Head of Operations review'
        FIRST = 'first', 'First approval'
        FINAL = 'final', 'Final approval'
        # Refunds: Internal Control's recommendation, between the two approvals.
        RECOMMEND = 'recommend', 'Internal Control recommendation'

    OPEN_STATUSES = (Status.SUBMITTED, Status.PENDING_APPROVAL, Status.APPROVED, Status.SENT_BACK)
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
    # A cash request for a client on the cash client list (2026-12-09): picked
    # on the form; its name is copied into client_name. Null when the name was
    # typed (it need not be on the list) and on credit and affiliate requests.
    cash_client = models.ForeignKey(
        'clients.CashClient', on_delete=models.PROTECT, null=True, blank=True, related_name='service_requests',
    )
    # The client's or affiliate's name: typed for cash (or a cash client's
    # name), the credit client's name for credit.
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
    # Each person's own prices (2026-12-09), in the order of the service's
    # people (passengers, applicants, guests, beneficiaries): a list of
    # {name, selling_price, cost_price, revenue, foreign_*, and a ticket's
    # discount amounts}, amounts as text. The prices above are their totals.
    # Null: priced as a whole booking (requests made before).
    participant_prices = models.JSONField(null=True, blank=True)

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
    # The form token of the last change saved (resubmit or edit), so a retry
    # after a lost response gets the saved request back (audit 2026-12-09 L-7).
    change_token = models.UUIDField(null=True, blank=True, editable=False)

    # The daily review (service_requests/review.py), separate from the status.
    review_status = models.CharField(
        max_length=20, choices=ReviewStatus.choices, blank=True, default='', db_default='',
    )
    # The Lagos date it went through (submitted, or given the final approval).
    # It keeps it when changes are made, so it stays in that day's review.
    review_day = models.DateField(null=True, blank=True)
    # The last review. Kept while it is edited after review, so those who see only
    # reviewed requests can still follow it.
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    # Why the reviewer asked for changes (while they are pending).
    review_note = models.TextField(blank=True, default='', db_default='')

    # Edit after review (team review of 2026-12-07, stage E): the submitter asks,
    # with a reason, to change a reviewed transaction (its day closed or not);
    # the reviewer (head of Operations) grants or declines. A grant allows one
    # round of changes (services.resubmit), after which it is reviewed again.
    edit_status = models.CharField(
        max_length=20, choices=EditStatus.choices, blank=True, default='', db_default='',
    )
    edit_reason = models.TextField(blank=True, default='', db_default='')  # the submitter's, while asked or granted
    # What was asked: an edit, or to add a later payment (stage F).
    edit_kind = models.CharField(max_length=10, choices=EditKind.choices, blank=True, default='', db_default='')
    # Changed after its review, through an edit the head of Operations granted (shown in the export).
    # The column is still named edited_after_close, from when days were closed.
    edited_after_review = models.BooleanField(default=False, db_default=False, db_column='edited_after_close')

    # Part payments (team review of 2026-12-07, stage F), cash only: received
    # less than the selling price at submission (nothing at all included), with
    # the reason; it then needs a first approval and the ED's. Later payments
    # are RequestPayment rows. The balance is kept up to date by
    # payments.refresh_balance: what is still owed (negative: the excess
    # received), in the pricing currency when every payment was in it, else in
    # Naira ("NGN"); None for credit.
    part_payment_reason = models.TextField(blank=True, default='', db_default='')
    payment_status = models.CharField(
        max_length=20, choices=PaymentStatus.choices, blank=True, default='', db_default='',
    )
    balance_due = models.DecimalField(**MONEY, null=True, blank=True)
    balance_currency = models.CharField(max_length=3, blank=True, default='', db_default='')

    # Its refunds the ED approved (stage G; refunds.refresh_original).
    refund_status = models.CharField(
        max_length=20, choices=RefundStatus.choices, blank=True, default='', db_default='',
    )

    # Part payments (2026-12-18): the day the client says it will pay what is
    # still owed. Required while a cash transaction owes something (asked
    # again when a later payment still leaves some owed); null before then.
    pay_by = models.DateField(null=True, blank=True)
    # The due day it was last reminded of (the reminder goes out once on that day).
    pay_by_reminded_on = models.DateField(null=True, blank=True)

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
        and not reviewed, or granted an edit, or submitted today (it can still
        be voided)."""
        from django.utils import timezone

        movable = (
            ~models.Q(review_status=cls.ReviewStatus.REVIEWED)
            | models.Q(edit_status=cls.EditStatus.GRANTED)
            | models.Q(created_at__date=timezone.localdate())
        )
        return models.Q(status__in=cls.OPEN_STATUSES) & movable

    @property
    def excess_received(self):
        """Cash received above the selling price, all payments counted:
        (amount, currency) as the balance is kept; None when there is no excess."""
        if self.balance_due is None or self.balance_due >= 0:
            return None
        return -self.balance_due, self.balance_currency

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
    # Several flights, each with its route and date (see flights.py); null for a
    # one way or return ticket. The route and dates above are worked out from them.
    flights = models.JSONField(null=True, blank=True)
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
    # The people using the service, one per line (added 2026-12-09; null before).
    beneficiaries = models.JSONField(null=True, blank=True)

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
    # Each person's own prices, as on ServiceRequest.participant_prices; the
    # prices above are their totals. Null: priced as a whole (before 2026-12-09).
    participant_prices = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ['request', 'position']

    def __str__(self):
        return f'{self.get_kind_display()} {self.position + 1}'


class RefundDetails(models.Model):
    """A refund's own fields (stage G), as the Refund approval template has
    them. The refund request holds the rest: the amount to refund as its
    selling price (in Naira, and as typed in the original's pricing currency),
    who it is for (copied from the original), and the payment evidence (proof
    the client paid; required for cash only, 2026-12-21) as its evidence.
    Refunds stay out of the transaction totals. Since 2026-12-21 the amount is
    vendor refund - service charge (both required) and the cancellation charge
    is no longer asked (kept on older refunds)."""

    class Method(models.TextChoices):
        # A credit client's refund goes back on its balance, or is transferred;
        # a cash client's is always transferred.
        CREDIT_NOTE = 'credit_note', 'Credit note'
        TRANSFER = 'transfer', 'Transfer'

    class PayoutStatus(models.TextChoices):
        NONE = '', 'None'
        AWAITING = 'awaiting', 'Awaiting payout'
        PAID_OUT = 'paid_out', 'Paid out'

    request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, primary_key=True, related_name='refund')
    original = models.ForeignKey(ServiceRequest, on_delete=models.PROTECT, related_name='refunds')
    payee_name = models.CharField(max_length=200)
    payment_purpose = models.CharField(max_length=300)
    # Typed in the refund's currency (the original's pricing currency), all optional.
    vendor_refund = models.DecimalField(**MONEY, null=True, blank=True)
    cancellation_charge = models.DecimalField(**MONEY, null=True, blank=True)
    service_charge = models.DecimalField(**MONEY, null=True, blank=True)
    reason = models.TextField()
    client_approval = models.BooleanField()
    method = models.CharField(max_length=20, choices=Method.choices)
    # The recipient's bank, for a transfer.
    bank_name = models.CharField(max_length=100, blank=True)
    account_number = models.CharField(max_length=10, blank=True)
    account_name = models.CharField(max_length=200, blank=True)
    # A credit note: given back on the client's balance when the ED approved it.
    credit_restored = models.BooleanField(default=False)
    # A transfer: Tourism Accounts marks it paid out, with the proof.
    payout_status = models.CharField(max_length=20, choices=PayoutStatus.choices, blank=True, default='')
    paid_out_at = models.DateTimeField(null=True, blank=True)
    paid_out_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    payout_key = models.CharField(max_length=500, blank=True)
    payout_name = models.CharField(max_length=255, blank=True)
    payout_type = models.CharField(max_length=100, blank=True)
    payout_size = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            # One payout proof per file (audit 2026-12-09 L-2).
            models.UniqueConstraint(
                fields=['payout_key'], condition=~models.Q(payout_key=''), name='refund_unique_payout_key',
            ),
        ]

    def __str__(self):
        return f'Refund of {self.original.reference}'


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
        # Sent back to its submitter for changes: by Internal Control (refunds,
        # stage G) and, since 2026-12-18, by the head of Operations before the
        # approvals and by any approver. Internal Control's recommendation is
        # APPROVED at the stage `recommend`; the head of Operations' early
        # review is APPROVED at the stage `review`. `reason`: why, or the
        # optional comment of an approval.
        SENT_BACK = 'sent_back', 'Sent back'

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
        # The head of Operations looked at it before the approvals and sent it on (2026-12-18).
        REVIEW_PASSED = 'review_passed', 'Reviewed and sent for approval'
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
        # Edit after review: asked (reason in `note`), granted, declined (reason
        # in `note`), and the edit itself (its `changes`).
        EDIT_REQUESTED = 'edit_requested', 'Edit requested'
        EDIT_GRANTED = 'edit_granted', 'Edit granted'
        EDIT_DECLINED = 'edit_declined', 'Edit declined'
        EDITED = 'edited', 'Edited after review'
        # Later payments (stage F). Asked, granted and declined: only before 2026-12-21.
        # Asked (optional note), granted, declined
        # (reason in `note`), and the payment recorded (described in `note`).
        PAYMENT_REQUESTED = 'payment_requested', 'Asked to add a payment'
        PAYMENT_GRANTED = 'payment_granted', 'Payment granted'
        PAYMENT_DECLINED = 'payment_declined', 'Payment declined'
        PAYMENT_ADDED = 'payment_added', 'Payment added'
        # Tourism Accounts (2026-12-21): the amount, or the amount and why, in `note`.
        PAYMENT_CONFIRMED = 'payment_confirmed', 'Payment confirmed'
        PAYMENT_NOT_RECEIVED = 'payment_not_received', 'Payment not received'
        # Refunds (stage G): Internal Control recommends it to the ED or sends
        # it back (note), and Tourism Accounts pays a transfer out.
        RECOMMENDED = 'recommended', 'Recommended to the ED'
        SENT_BACK = 'sent_back', 'Sent back'
        PAID_OUT = 'paid_out', 'Paid out'
        # On the refunded transaction: a refund of it asked for, and approved.
        REFUND_REQUESTED = 'refund_requested', 'Refund requested'
        REFUND_APPROVED = 'refund_approved', 'Refund approved'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    action = models.CharField(max_length=20, choices=Action.choices)
    note = models.TextField(blank=True)
    # A resubmission's changes: [[label, old, new], ...] as text, in form order.
    changes = models.JSONField(null=True, blank=True)
    # A comment marked urgent: emailed as well as shown in the portal (2026-12-18).
    urgent = models.BooleanField(default=False, db_default=False)

    class Meta:
        ordering = ['-created_at']


class ReviewDay(models.Model):
    """A day of the review, once something has happened to it: when Tourism
    Accounts was told it was fully reviewed. `closed_at` and `closed_by` are
    kept for days closed before closing was removed (2026-12-08); nothing reads
    them any more."""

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


class RequestPayment(PaymentCheck, CreatedAtModel):
    """A payment received after submission (stage F): recorded by the
    submitter with its proof (no longer asked for first, 2026-12-21). The
    payment made at submission stays on the request (amount_paid)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(ServiceRequest, on_delete=models.PROTECT, related_name='payments')
    # In Naira; in another currency, that currency, its rate and the amount as typed.
    amount = models.DecimalField(**MONEY)
    currency = models.CharField(max_length=3, blank=True, default='')
    rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    foreign_amount = models.DecimalField(**MONEY, null=True, blank=True)
    evidence_key = models.CharField(max_length=500, unique=True)
    # The form's token, so a retry after a lost response finds this payment (audit 2026-12-09 L-7).
    client_token = models.UUIDField(null=True, blank=True, editable=False)
    evidence_name = models.CharField(max_length=255)
    evidence_type = models.CharField(max_length=100)
    evidence_size = models.PositiveIntegerField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['request', 'client_token'], condition=models.Q(client_token__isnull=False),
                name='request_payment_unique_client_token',
            ),
        ]

    def __str__(self):
        return f'{self.request.reference} payment {self.amount}'


class EvidenceFile(CreatedAtModel):
    """The second to fifth proof file of an upload (2026-12-09): a request's
    payment evidence (a refund's supporting document until 2026-12-21), a later
    payment's proof, or a refund transfer's payout proof. The first file stays
    in the owner's own columns (evidence_*, payout_*), as before. A refund's
    client approval document keeps all its files here, from 1."""

    class Kind(models.TextChoices):
        EVIDENCE = 'evidence', 'Payment evidence or supporting document'
        PAYMENT = 'payment', 'Later payment proof'
        PAYOUT = 'payout', 'Payout proof'
        # A refund's client approval document (2026-12-21): every file is a
        # row here, 1 to 5, as it has no columns of its own.
        APPROVAL = 'approval', 'Client approval document'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name='extra_files')
    # A later payment's proof: that payment.
    payment = models.ForeignKey(RequestPayment, on_delete=models.CASCADE, null=True, blank=True, related_name='extra_files')
    kind = models.CharField(max_length=20, choices=Kind.choices)
    # 2 to 5: the first file is the owner's own.
    position = models.PositiveSmallIntegerField()
    object_key = models.CharField(max_length=500, db_index=True)
    file_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()

    class Meta:
        ordering = ['position']

    def __str__(self):
        return f'{self.request.reference} {self.kind} file {self.position}'


class ExportPreset(TimeStampedModel):
    """A named choice of export sheets and fields (keys, see export.choices),
    shared by everyone who exports; only whoever saved it changes it (2026-12-09)."""

    name = models.CharField(max_length=80)
    sheets = models.JSONField(default=list)
    fields = models.JSONField(default=list)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(models.functions.Lower('name'), name='export_preset_name_unique'),
        ]

    def __str__(self):
        return self.name


class HeldChange(CreatedAtModel):
    """A change to a transaction that went through, waiting for the two approvals
    (an edit after review, or changes asked for by the reviewer, that takes a
    credit client over its limit or leaves more owed on a part payment). Until
    it is approved the transaction stands as it was, charge included; approved,
    the change is checked again and applied; rejected, it is dropped
    (audit 2026-12-09 H-2). While one is held the transaction's
    `approval_stage` says which approval it waits for."""

    request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, related_name='held_change')
    # The form as the submitter sent it, checked again by the same rules when approved.
    data = models.JSONField()
    # What it changes, as the history shows it: [[label, old, new], ...].
    changes = models.JSONField(default=list)
    # An edit after review (stage E), or changes the reviewer asked for.
    after_review = models.BooleanField(default=False)
    reason = models.CharField(max_length=300, blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')

    def __str__(self):
        return f'{self.request.reference} change awaiting approval'
