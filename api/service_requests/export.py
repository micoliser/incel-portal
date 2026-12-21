"""The reviewed transactions of one day or a range of days, as an .xlsx workbook
for Tourism Accounts and Internal Control (audit and reconciliation).

Agreed at the team review of 2026-12-07: reviewed transactions only, up to 31 days (one year since 2026-12-10), three
sheets (Transactions, Package components, Summary), payment evidence by file
name only. Since added: Voided (stage D), Later payments (stage F) and Refunds
(stage G) sheets; refunds are left out of the transaction totals. People
(2026-12-09): each person's own prices, one row each. Since 2026-12-09 the
Transactions and Package components sheets are one sheet per service, a
package's components on their service's sheet. Each export is
recorded in the audit log (views_api.py). Closing days was removed on
2026-12-08. The full export has every column; since 2026-12-09 an exporter
can also choose the sheets and the fields (`FIELDS`, `build(..., sheets=,
fields=)`) and save the choice as a named preset (`ExportPreset`).

The export of all requests (`scope=ALL`, 2026-12-21, from the All requests
page) holds every request submitted in the days, whatever its status, with
where it stands ("Status") and whose turn it is ("Waiting for"). Its totals
count only the transactions that went through. The reviewed export is unchanged.

Salespeople (2026-12-21) export all the requests of their own clients and
nothing else: `own`, the salesperson, narrows every query here, clients and
repayments included.
"""

import io
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, Prefetch, Q
from django.utils import timezone

from common.users import display_name

from . import access
from .flights import flights_text
from .models import ApprovalDecision, Audience, EvidenceFile, RequestEvent, RequestPayment, Service, ServiceRequest
from . import payments as payment_rules
from . import refunds as refund_rules
from .services import approval_names, evidence_names, extra_files, file_names

# At most a year (a leap year's 366 days; raised from 31 on 2026-12-10). Longer
# than that is "All time" (`all_time`, 2026-12-18): from the first day with data to today.
MAX_DAYS = 366
Status = ServiceRequest.Status
Review = ServiceRequest.ReviewStatus

# What an export holds: the reviewed transactions, or every request.
REVIEWED = 'reviewed'
ALL = 'all'
SCOPES = (REVIEWED, ALL)

# Negative amounts in red with a minus sign; a rate shows its decimals only as
# far as it has them (1,550.00 but 1,550.125). Dates read the same in every
# locale ("09 Dec 2026"), and stay real dates, so they sort and filter.
MONEY_FORMAT = '#,##0.00;[Red]-#,##0.00'
RATE_FORMAT = '#,##0.00####'
DATE_FORMAT = 'dd mmm yyyy'
DATETIME_FORMAT = 'dd mmm yyyy hh:mm'
CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


# Who exports ---------------------------------------------------------------

def exportable_services(user, *, involved=None):
    """The services whose transactions this user exports (audience `export`)."""
    involved = access.involvement(user) if involved is None else involved
    return [
        service for service in Service.values
        if access.has_purpose(user, service, Audience.Purpose.EXPORT, involved=involved)
    ]


def can_export(user, *, involved=None):
    return bool(exportable_services(user, involved=involved))


def rights(user, *, involved=None):
    """(services, own): what this user exports. An exporter: their services,
    own None. Any other salesperson: every service, of their own clients only
    (own is them). Nobody else exports: no services."""
    services = exportable_services(user, involved=involved)
    if not services and access.is_salesperson(user):
        return list(Service.values), user
    return services, None


def _of(own):
    """A filter on requests: all of them, or (`own`) those of the salesperson's own clients."""
    return access.own_clients_condition(own) if own is not None else Q()


def _clients_of(own, prefix=''):
    """The same on clients: the ones they manage now."""
    return Q(**{f'{prefix}relationship_manager': own}) if own is not None else Q()


# What is exported ----------------------------------------------------------

def check_range(start, end, today=None):
    """The problems with a requested range, by parameter (empty when it is fine)."""
    today = today or timezone.localdate()
    if start is None:
        return {'start': 'Choose the first day.'}
    end = end or start
    if end < start:
        return {'end': 'The last day cannot be before the first.'}
    if end > today:
        return {'end': 'The last day cannot be after today.'}
    if (end - start).days + 1 > MAX_DAYS:
        return {'end': 'Export at most one year at a time.'}
    return {}


def all_time_start(today=None):
    """The first day with anything to export (2026-12-18, "All time"): the
    earliest transaction day, client added or repayment paid; today if none."""
    from django.db.models import Min

    from clients.models import CashClient, CreditClient, CreditClientRepayment

    today = today or timezone.localdate()
    days = [
        ServiceRequest.objects.aggregate(first=Min('review_day'))['first'],
        CreditClientRepayment.objects.aggregate(first=Min('paid_on'))['first'],
    ]
    for model in (ServiceRequest, CreditClient, CashClient):
        first = model.objects.aggregate(first=Min('created_at'))['first']
        days.append(timezone.localdate(first) if first else None)
    return min([day for day in days if day] + [today])


def _submitted(start, end):
    """A filter for what was submitted in the days (Lagos dates)."""
    return Q(
        created_at__gte=timezone.make_aware(datetime.combine(start, time.min)),
        created_at__lt=timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min)),
    )


def went_through(service_request):
    """Whether it counts in the totals: not waiting for approval, sent back, rejected, cancelled or voided."""
    return service_request.status in ServiceRequest.THROUGH_STATUSES


def _in_range(start, end, services):
    return ServiceRequest.objects.filter(
        review_day__gte=start, review_day__lte=end, service__in=services, status__in=ServiceRequest.THROUGH_STATUSES,
    )


def transactions(start, end, services, scope=REVIEWED, own=None):
    """The reviewed transactions of the days, oldest day first, with everything
    the sheets read; or every request submitted in them (`ALL`). Refunds have
    their own sheet (`refunds`)."""
    if scope == ALL:
        found = ServiceRequest.objects.filter(_submitted(start, end), service__in=services)
    else:
        found = _in_range(start, end, services).filter(review_status=Review.REVIEWED)
    return (
        found.filter(_of(own))
        .exclude(service=Service.REFUND)
        .select_related(
            'client', 'cash_client', 'relationship_manager', 'referrer', 'submitted_by', 'reviewed_by', 'payment_checked_by',
            'ticket', 'visa', 'hotel', 'other_service', 'package',
        )
        .prefetch_related(
            Prefetch(
                'decisions',
                queryset=ApprovalDecision.objects.filter(decision=ApprovalDecision.Decision.APPROVED)
                .select_related('decided_by').order_by('created_at'),
            ),
            'components', 'payments', 'extra_files',
        )
        .annotate(changes_count=Count(
            'events', filter=Q(events__action__in=[
                RequestEvent.Action.CHANGES_REQUESTED, RequestEvent.Action.REOPENED,
            ]),
        ))
        .order_by(*(['created_at'] if scope == ALL else ['review_day', 'created_at']))
    )


def voided(start, end, services, scope=REVIEWED, own=None):
    """Transactions of the days voided the day they were submitted: listed on
    their own sheet, left out of every total."""
    days = _submitted(start, end) if scope == ALL else Q(review_day__gte=start, review_day__lte=end)
    return (
        ServiceRequest.objects.filter(days, _of(own), service__in=services, status=Status.VOIDED)
        .select_related(
            'client', 'cash_client', 'relationship_manager', 'referrer', 'submitted_by', 'reviewed_by', 'payment_checked_by',
            'ticket', 'visa', 'hotel', 'other_service', 'package',
        )
        .prefetch_related(
            Prefetch(
                'decisions',
                queryset=ApprovalDecision.objects.filter(decision=ApprovalDecision.Decision.APPROVED)
                .select_related('decided_by').order_by('created_at'),
            ),
            'components', 'extra_files',
            Prefetch(
                'events', queryset=RequestEvent.objects.filter(action=RequestEvent.Action.VOIDED).select_related('actor'),
                to_attr='void_events',
            ),
        )
        .annotate(changes_count=Count(
            'events', filter=Q(events__action__in=[
                RequestEvent.Action.CHANGES_REQUESTED, RequestEvent.Action.REOPENED,
            ]),
        ))
        .order_by('review_day', 'created_at')
    )


def refunds(start, end, services, scope=REVIEWED, own=None):
    """The reviewed refunds of the days (stage G), or every refund submitted in
    them (`ALL`): their own sheet, not in the totals."""
    if scope == ALL:
        found = ServiceRequest.objects.filter(_submitted(start, end), service__in=services)
    else:
        found = _in_range(start, end, services).filter(review_status=Review.REVIEWED)
    return (
        found
        .filter(_of(own), service=Service.REFUND)
        .select_related('client', 'submitted_by', 'reviewed_by', 'refund__original', 'refund__paid_out_by')
        .prefetch_related(
            Prefetch(
                'decisions',
                queryset=ApprovalDecision.objects.filter(decision=ApprovalDecision.Decision.APPROVED)
                .select_related('decided_by').order_by('created_at'),
            ),
            'extra_files',
            'refund__original__payments',  # what the client paid, per row (L-10)
        )
        .order_by(*(['created_at'] if scope == ALL else ['review_day', 'created_at']))
    )


def _latest(service_request, stage):
    """The last approval at a stage: a refund sent back, or a transaction whose
    change was held for approval, is approved again (audit 2026-12-09 L-5).
    Rejections are left out."""
    found = None
    for decision in service_request.decisions.all():  # oldest first
        if decision.stage == stage and decision.decision == ApprovalDecision.Decision.APPROVED:
            found = decision
    return found


REVIEWER = "The head of Operations' review"
SUBMITTER = "The submitter's changes"
STAGES = {
    'review': REVIEWER, 'first': 'First approval', 'recommend': "Internal Control's check", 'final': 'Final approval',
}


def waiting_for(service_request):
    """Whose turn it is, in words; empty when nothing is outstanding."""
    if service_request.status in ServiceRequest.CLOSED_STATUSES:
        return ''
    if service_request.status == Status.SENT_BACK:
        return SUBMITTER
    if service_request.approval_stage:
        # Waiting for approval, or gone through with a change held for approval.
        return STAGES.get(service_request.approval_stage, '')
    if service_request.edit_status == ServiceRequest.EditStatus.REQUESTED:
        asked = 'payment' if service_request.edit_kind == ServiceRequest.EditKind.PAYMENT else 'edit'
        return f'A decision on the {asked} asked for'
    if service_request.review_status == Review.CHANGES_REQUESTED or (
        service_request.edit_status == ServiceRequest.EditStatus.GRANTED
    ):
        return SUBMITTER
    if service_request.review_status == Review.AWAITING:
        return REVIEWER
    if service_request.service == Service.REFUND and service_request.refund.payout_status == 'awaiting':
        return 'Payout by Tourism Accounts'
    return ''


# The column only the export of all requests has, after "Status".
WAITING_FOR = 'Waiting for'


def with_waiting_for(columns, read=waiting_for):
    """The columns of a sheet with "Waiting for" added after "Status"."""
    after = next(index for index, column in enumerate(columns) if column[0] == 'Status') + 1
    return [*columns[:after], (WAITING_FOR, read, 'text'), *columns[after:]]


def refund_columns():
    first = lambda sr: _latest(sr, 'first')  # noqa: E731
    control = lambda sr: _latest(sr, 'recommend')  # noqa: E731
    final = lambda sr: _latest(sr, 'final')  # noqa: E731
    detail = lambda sr: sr.refund  # noqa: E731
    original = lambda sr: sr.refund.original  # noqa: E731
    return [
        ('Reference', lambda sr: sr.reference, 'text'),
        ('Day', lambda sr: sr.review_day, 'date'),
        ('Status', lambda sr: sr.get_status_display(), 'text'),
        ('Reviewed by', lambda sr: _name(sr.reviewed_by), 'text'),
        ('Reviewed at', lambda sr: _local(sr.reviewed_at), 'datetime'),
        ('Refund of', lambda sr: original(sr).reference, 'text'),
        ('Service refunded', lambda sr: original(sr).get_service_display(), 'text'),
        ('Related PNR', lambda sr: refund_rules.related_pnr(original(sr)), 'text'),
        ('Date of initial payment', lambda sr: timezone.localdate(original(sr).created_at), 'date'),
        ('Payment', lambda sr: sr.get_payment_type_display(), 'text'),
        ('Client', lambda sr: sr.client_name, 'text'),
        ('Client TIN', lambda sr: sr.client.tin if sr.client else '', 'text'),
        ('Payee', lambda sr: detail(sr).payee_name, 'text'),
        ('Payment purpose', lambda sr: detail(sr).payment_purpose, 'text'),
        ('Original value (NGN)', lambda sr: original(sr).selling_price, 'money'),
        ('Original value (pricing currency)', lambda sr: original(sr).foreign_selling_price, 'money'),
        ('Paid by the client', lambda sr: refund_rules.paid(original(sr))[0], 'money'),
        ('Paid in', lambda sr: refund_rules.paid(original(sr))[1], 'text'),
        ('Amount to refund (NGN)', lambda sr: sr.selling_price, 'money'),
        ('Refund currency', lambda sr: sr.pricing_currency, 'text'),
        ('Refund rate', lambda sr: sr.pricing_rate, 'rate'),
        ('Amount to refund (refund currency)', lambda sr: sr.foreign_selling_price, 'money'),
        ('Airline / vendor refund (refund currency)', lambda sr: detail(sr).vendor_refund, 'money'),
        ('Service charge (refund currency)', lambda sr: detail(sr).service_charge, 'money'),
        # No longer asked (2026-12-21): filled on older refunds only.
        ('Cancellation charge (refund currency)', lambda sr: detail(sr).cancellation_charge, 'money'),
        ('Reason', lambda sr: detail(sr).reason, 'text'),
        ('Client approval obtained', lambda sr: _yes(detail(sr).client_approval), 'text'),
        ('Client approval document file', approval_names, 'text'),
        ('Refund by', lambda sr: detail(sr).get_method_display(), 'text'),
        ('Bank', lambda sr: detail(sr).bank_name, 'text'),
        ('Account number', lambda sr: detail(sr).account_number, 'text'),
        ('Account name', lambda sr: detail(sr).account_name, 'text'),
        ('Credit note applied', lambda sr: _yes(detail(sr).credit_restored) if sr.client_id else '', 'text'),
        ('Payout', lambda sr: detail(sr).get_payout_status_display() if detail(sr).payout_status else '', 'text'),
        ('Paid out by', lambda sr: _name(detail(sr).paid_out_by), 'text'),
        ('Paid out at', lambda sr: _local(detail(sr).paid_out_at), 'datetime'),
        ('Payout proof file', lambda sr: file_names(detail(sr).payout_name, extra_files(sr, EvidenceFile.Kind.PAYOUT)), 'text'),
        ('Payment evidence file', evidence_names, 'text'),
        ('First approval by', lambda sr: _name(first(sr).decided_by) if first(sr) else '', 'text'),
        ('First approval at', lambda sr: _local(first(sr).created_at) if first(sr) else None, 'datetime'),
        ('Recommended by (Internal Control)', lambda sr: _name(control(sr).decided_by) if control(sr) else '', 'text'),
        ('Recommended at', lambda sr: _local(control(sr).created_at) if control(sr) else None, 'datetime'),
        ("Internal Control's comment", lambda sr: control(sr).reason if control(sr) else '', 'text'),
        ('Final approval by', lambda sr: _name(final(sr).decided_by) if final(sr) else '', 'text'),
        ('Final approval at', lambda sr: _local(final(sr).created_at) if final(sr) else None, 'datetime'),
        ('Submitted by', lambda sr: _name(sr.submitted_by), 'text'),
        ('Submitted at', lambda sr: _local(sr.created_at), 'datetime'),
    ]


def voided_columns():
    def event(sr):
        return sr.void_events[0] if sr.void_events else None
    return [
        ('Voided by', lambda sr: _name(event(sr).actor) if event(sr) else '', 'text'),
        ('Voided at', lambda sr: _local(event(sr).created_at) if event(sr) else None, 'datetime'),
        ('Why it was voided', lambda sr: sr.closed_reason, 'text'),
        *transaction_columns(),
    ]


def left_out(start, end, services):
    """Transactions of the days not reviewed yet (awaiting, sent back, or waiting for approval again)."""
    return _in_range(start, end, services).exclude(review_status=Review.REVIEWED).count()


# Cell values ---------------------------------------------------------------

def _local(moment):
    """openpyxl cannot write time-zone-aware datetimes: Lagos wall time."""
    return timezone.localtime(moment).replace(tzinfo=None) if moment else None


def _name(user):
    return display_name(user) if user else ''


def _names(values):
    return ', '.join(str(value) for value in values or [])


def _yes(value):
    return 'Yes' if value else 'No'


def _tin(service_request):
    """The TIN of the request's credit client, or of its cash client."""
    client = service_request.client or service_request.cash_client
    return client.tin if client else ''


def _on_file(service_request):
    """A cash request: whether its client was picked from the cash client list (2026-12-09)."""
    if service_request.payment_type != ServiceRequest.PaymentType.CASH:
        return ''
    return _yes(service_request.cash_client_id)


def _people(service_request):
    if service_request.service == Service.TICKET:
        return service_request.ticket.passengers
    if service_request.service == Service.VISA:
        return service_request.visa.applicants
    if service_request.service == Service.HOTEL:
        return service_request.hotel.guests
    if service_request.service == Service.PACKAGE:
        return service_request.package.travellers
    if service_request.service == Service.OTHER:
        return service_request.other_service.beneficiaries or []
    return []


def _detail(relation, field):
    """A field of the request's own details, if it is a request of that service."""
    def read(service_request):
        details = getattr(service_request, relation, None) if _has(service_request, relation) else None
        return getattr(details, field, None) if details is not None else None
    return read


RELATION_SERVICE = {
    'ticket': Service.TICKET, 'visa': Service.VISA, 'hotel': Service.HOTEL,
    'other_service': Service.OTHER, 'package': Service.PACKAGE,
}


def _has(service_request, relation):
    return service_request.service == RELATION_SERVICE[relation]


def _vendor(service_request):
    for relation in ('ticket', 'visa', 'hotel', 'other_service'):
        if _has(service_request, relation):
            return getattr(service_request, relation).vendor
    return service_request.package.primary_vendor if _has(service_request, 'package') else ''


def arrived(item):
    """Not a payment Tourism Accounts said was not received (2026-12-21): it does not count."""
    return item.payment_confirmation != payment_rules.Confirmation.NOT_RECEIVED


def _at_submission(field):
    """What was paid at submission; 0 once Accounts said it was not received."""
    def value(service_request):
        paid = getattr(service_request, field)
        return paid if paid is None or arrived(service_request) else Decimal(0)
    return value


def _confirmation(item):
    if isinstance(item, ServiceRequest) and (not item.amount_paid or item.service == Service.REFUND):
        return ''
    return item.get_payment_confirmation_display()


def _later(service_request):
    payments = [payment for payment in service_request.payments.all() if arrived(payment)]
    return sum((payment.amount for payment in payments), Decimal(0)) if payments else None


def later_payments(start, end, services, scope=REVIEWED, own=None):
    """Payments added after submission (stage F) in the days (Lagos dates),
    on reviewed transactions: a payment shows once its transaction is reviewed
    again. `ALL`: on any transaction that went through."""
    first = timezone.make_aware(datetime.combine(start, time.min))
    last = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))
    reviewed = Q() if scope == ALL else Q(request__review_status=Review.REVIEWED)
    mine = Q(request__in=ServiceRequest.objects.filter(_of(own))) if own is not None else Q()
    return (
        RequestPayment.objects.filter(
            reviewed, mine, created_at__gte=first, created_at__lt=last, request__service__in=services,
            request__status__in=ServiceRequest.THROUGH_STATUSES,
        )
        .select_related('request', 'recorded_by', 'payment_checked_by')
        .prefetch_related('extra_files')
        .order_by('created_at')
    )


def payment_columns():
    return [
        ('Reference', lambda payment: payment.request.reference, 'text'),
        ('Transaction day', lambda payment: payment.request.review_day, 'date'),
        ('Client', lambda payment: payment.request.client_name, 'text'),
        ('Recorded at', lambda payment: _local(payment.created_at), 'datetime'),
        ('Recorded by', lambda payment: _name(payment.recorded_by), 'text'),
        ('Amount (NGN)', lambda payment: payment.amount, 'money'),
        ('Currency', lambda payment: payment.currency, 'text'),
        ('Rate', lambda payment: payment.rate, 'rate'),
        ('Amount (currency)', lambda payment: payment.foreign_amount, 'money'),
        ('Payment evidence file', lambda payment: file_names(payment.evidence_name, extra_files(payment, EvidenceFile.Kind.PAYMENT)), 'text'),
        ('Payment status now', lambda payment: payment.request.get_payment_status_display(), 'text'),
        ('Balance due now', lambda payment: max(payment.request.balance_due, Decimal(0)), 'money'),
        ('Balance due in', lambda payment: payment.request.balance_currency, 'text'),
        ('Received', _confirmation, 'text'),
        ('Checked by', lambda payment: _name(payment.payment_checked_by), 'text'),
        ('Checked at', lambda payment: _local(payment.payment_checked_at), 'datetime'),
        ('Why it was not received', lambda payment: payment.payment_refusal, 'text'),
    ]


# Tourism Accounts' check of the payment made at submission (2026-12-21).
CHECKED = [
    ('Payment at submission received', _confirmation, 'text'),
    ('Payment checked by', lambda sr: _name(sr.payment_checked_by), 'text'),
    ('Payment checked at', lambda sr: _local(sr.payment_checked_at), 'datetime'),
]


# (header, value of a request, format): format is 'text', 'money', 'rate', 'date', 'datetime' or 'int'.
def transaction_columns():
    first = lambda sr: _latest(sr, 'first')  # noqa: E731
    final = lambda sr: _latest(sr, 'final')  # noqa: E731
    return [
        # Identity and review.
        ('Reference', lambda sr: sr.reference, 'text'),
        ('Title', lambda sr: sr.title, 'text'),
        ('Service', lambda sr: sr.get_service_display(), 'text'),
        ('Day', lambda sr: sr.review_day, 'date'),
        ('Status', lambda sr: sr.get_status_display(), 'text'),
        ('Reviewed by', lambda sr: _name(sr.reviewed_by), 'text'),
        ('Reviewed at', lambda sr: _local(sr.reviewed_at), 'datetime'),
        ('Edited after review', lambda sr: _yes(sr.edited_after_review), 'text'),
        # Party.
        ('Payment', lambda sr: sr.get_payment_type_display(), 'text'),
        ('Client or affiliate', lambda sr: sr.get_party_type_display(), 'text'),
        ('Client', lambda sr: sr.client_name, 'text'),
        ('Client TIN', _tin, 'text'),
        ('Client currency', lambda sr: sr.client.currency if sr.client else '', 'text'),
        ('Cash client on file', _on_file, 'text'),
        ('Relationship manager', lambda sr: _name(sr.relationship_manager), 'text'),
        ('Referrer', lambda sr: _name(sr.referrer), 'text'),
        # The service.
        ('Passengers / applicants / guests / travellers / people', lambda sr: _names(_people(sr)), 'text'),
        ('Airline', _detail('ticket', 'airline'), 'text'),
        ('PNR', _detail('ticket', 'pnr'), 'text'),
        ('Route', _detail('ticket', 'route'), 'text'),
        ('Departure date', _detail('ticket', 'departure_date'), 'date'),
        ('Return date', _detail('ticket', 'return_date'), 'date'),
        ('Flights', lambda sr: flights_text(_detail('ticket', 'flights')(sr)), 'text'),
        ('Visa country', _detail('visa', 'country'), 'text'),
        ('Visa type', _detail('visa', 'visa_type'), 'text'),
        ('Hotel', _detail('hotel', 'hotel_name'), 'text'),
        ('Location', _detail('hotel', 'location'), 'text'),
        ('Check-in', _detail('hotel', 'check_in'), 'date'),
        ('Check-out', _detail('hotel', 'check_out'), 'date'),
        ('Room type', _detail('hotel', 'room_type'), 'text'),
        ('Service type', _detail('other_service', 'service_type'), 'text'),
        ('Service provider', _detail('other_service', 'provider'), 'text'),
        ('Service date', _detail('other_service', 'service_date'), 'date'),
        ('Duration', _detail('other_service', 'duration'), 'text'),
        ('Package name', _detail('package', 'package_name'), 'text'),
        ('Travel start', _detail('package', 'travel_start'), 'date'),
        ('Travel end', _detail('package', 'travel_end'), 'date'),
        ('Package components', lambda sr: len(sr.components.all()) if sr.service == Service.PACKAGE else None, 'int'),
        ('Vendor', _vendor, 'text'),
        # Money (Naira unless said otherwise).
        # The discount: in Naira, and as typed in its own currency when it had one.
        ('Published fare (NGN)', _detail('ticket', 'published_fare'), 'money'),
        ('Net commission (NGN)', _detail('ticket', 'net_commission'), 'money'),
        ('Commission given (NGN)', _detail('ticket', 'commission_given'), 'money'),
        ('Balance commission (NGN)', _detail('ticket', 'balance_commission'), 'money'),
        ('Discount currency', _detail('ticket', 'discount_currency'), 'text'),
        ('Discount rate', _detail('ticket', 'discount_rate'), 'rate'),
        ('Published fare (discount currency)', _detail('ticket', 'foreign_published_fare'), 'money'),
        ('Net commission (discount currency)', _detail('ticket', 'foreign_net_commission'), 'money'),
        ('Commission given (discount currency)', _detail('ticket', 'foreign_commission_given'), 'money'),
        ('Balance commission (discount currency)', _detail('ticket', 'foreign_balance_commission'), 'money'),
        # Pricing.
        ('Selling price (NGN)', lambda sr: sr.selling_price, 'money'),
        ('Cost price (NGN)', lambda sr: sr.cost_price, 'money'),
        ('Revenue (NGN)', lambda sr: sr.revenue, 'money'),
        ('Pricing currency', lambda sr: sr.pricing_currency, 'text'),
        ('Pricing rate', lambda sr: sr.pricing_rate, 'rate'),
        ('Selling price (pricing currency)', lambda sr: sr.foreign_selling_price, 'money'),
        ('Cost price (pricing currency)', lambda sr: sr.foreign_cost_price, 'money'),
        ('Revenue (pricing currency)', lambda sr: sr.foreign_revenue, 'money'),
        # Cash payment.
        ('Amount received (NGN, cash)', _at_submission('amount_paid'), 'money'),
        ('Payment currency', lambda sr: sr.payment_currency, 'text'),
        ('Payment rate', lambda sr: sr.payment_rate, 'rate'),
        ('Amount received (payment currency)', _at_submission('foreign_amount_paid'), 'money'),
        ('Excess received', lambda sr: sr.excess_received[0] if sr.excess_received else None, 'money'),
        ('Excess received in', lambda sr: sr.excess_received[1] if sr.excess_received else '', 'text'),
        *[(header, value, kind) for header, value, kind in CHECKED],
        # Part payments (stage F).
        ('Payment status', lambda sr: sr.get_payment_status_display() if sr.payment_status else '', 'text'),
        ('Why it was part paid', lambda sr: sr.part_payment_reason, 'text'),
        ('Later payments (NGN)', lambda sr: _later(sr), 'money'),
        ('Balance due', lambda sr: sr.balance_due if sr.balance_due and sr.balance_due > 0 else None, 'money'),
        ('Balance due in', lambda sr: sr.balance_currency if sr.balance_due and sr.balance_due > 0 else '', 'text'),
        # 2026-12-18: the day the client said it would pay what is still owed.
        ('Client will pay by', lambda sr: sr.pay_by if sr.balance_due and sr.balance_due > 0 else None, 'date'),
        ('Payment evidence file', evidence_names, 'text'),
        # Refunds of it the ED approved (stage G; the refunds are on their own sheet).
        ('Refund status', lambda sr: sr.get_refund_status_display() if sr.refund_status else '', 'text'),
        # Credit.
        ('Credit limit when submitted', lambda sr: sr.credit_limit_at_submit, 'money'),
        ('Credit used when submitted', lambda sr: sr.utilization_at_submit, 'money'),
        ('Amount charged to credit', lambda sr: sr.requested_amount, 'money'),
        ('Charged in', lambda sr: sr.requested_currency, 'text'),
        # Approvals and history.
        ('First approval by', lambda sr: _name(first(sr).decided_by) if first(sr) else '', 'text'),
        ('First approval at', lambda sr: _local(first(sr).created_at) if first(sr) else None, 'datetime'),
        ('Final approval by', lambda sr: _name(final(sr).decided_by) if final(sr) else '', 'text'),
        ('Final approval at', lambda sr: _local(final(sr).created_at) if final(sr) else None, 'datetime'),
        ('Submitted by', lambda sr: _name(sr.submitted_by), 'text'),
        ('Submitted at', lambda sr: _local(sr.created_at), 'datetime'),
        ('Times sent back for changes', lambda sr: sr.changes_count, 'int'),
    ]


# One sheet per service -----------------------------------------------------
#
# Each service has its own sheet with only its own columns (2026-12-09). A
# travel package's flight, hotel, visa or other service is also a row on that
# service's sheet, under the package's reference, with its own prices; the
# package's payment and credit are on the Travel packages sheet only.

class Line:
    """A row of a service sheet: a request, or one component of a package."""

    def __init__(self, request, component=None):
        self.request, self.component = request, component


def service_lines(items, service):
    """The rows of one service's sheet, in the order of the transactions: its
    own requests, and the components of that kind of every package."""
    kind = COMPONENT_KINDS.get(service)
    lines = []
    for item in items:
        if item.service == service:
            lines.append(Line(item))
        elif kind and item.service == Service.PACKAGE:
            lines.extend(Line(item, component) for component in item.components.all() if component.kind == kind)
    return lines


COMPONENT_KINDS = {
    Service.TICKET: 'ticket', Service.VISA: 'visa', Service.HOTEL: 'hotel', Service.OTHER: 'other_service',
}
SERVICE_SHEETS = [
    (Service.TICKET, 'Tickets'), (Service.VISA, 'Visas'), (Service.HOTEL, 'Hotels'),
    (Service.OTHER, 'Other services'), (Service.PACKAGE, 'Travel packages'),
]
RELATIONS = {
    Service.TICKET: 'ticket', Service.VISA: 'visa', Service.HOTEL: 'hotel',
    Service.OTHER: 'other_service', Service.PACKAGE: 'package',
}


def _field(service, key, kind='text'):
    """A detail of the service: from the request's own details, or from the component's."""
    relation = RELATIONS[service]

    def read(line):
        if line.component is not None:
            value = line.component.details.get(key)
            if value in (None, ''):
                return None
            if kind == 'date':
                return date.fromisoformat(value)
            if kind in ('money', 'rate'):
                return Decimal(str(value))
            return value
        return getattr(getattr(line.request, relation), key, None)
    return read


def _request(read):
    """A value of the request (the package, for a component's row)."""
    return lambda line: read(line.request)


def _own(read):
    """A value of the request itself, left empty on a component's row (it is on the package's)."""
    return lambda line: None if line.component is not None else read(line.request)


def _foreign(line):
    """(selling, cost) in the pricing currency, or (None, None) when priced in Naira."""
    owner = line.component if line.component is not None else line.request
    return owner.foreign_selling_price, owner.foreign_cost_price


PEOPLE = {
    Service.TICKET: ('Passengers', 'passengers'), Service.VISA: ('Applicants', 'applicants'),
    Service.HOTEL: ('Guests', 'guests'), Service.OTHER: ('People', 'beneficiaries'),
    Service.PACKAGE: ('Travellers', None),
}
DETAILS = {
    Service.TICKET: [
        ('Airline', 'airline', 'text'), ('PNR', 'pnr', 'text'), ('Route', 'route', 'text'),
        ('Departure date', 'departure_date', 'date'), ('Return date', 'return_date', 'date'),
    ],
    Service.VISA: [('Visa country', 'country', 'text'), ('Visa type', 'visa_type', 'text')],
    Service.HOTEL: [
        ('Hotel', 'hotel_name', 'text'), ('Location', 'location', 'text'), ('Check-in', 'check_in', 'date'),
        ('Check-out', 'check_out', 'date'), ('Room type', 'room_type', 'text'),
    ],
    Service.OTHER: [
        ('Service type', 'service_type', 'text'), ('Service provider', 'provider', 'text'),
        ('Service date', 'service_date', 'date'), ('Duration', 'duration', 'text'),
    ],
    Service.PACKAGE: [
        ('Package name', 'package_name', 'text'), ('Travel start', 'travel_start', 'date'),
        ('Travel end', 'travel_end', 'date'),
    ],
}
DISCOUNT = [
    ('Published fare (NGN)', 'published_fare', 'money'), ('Net commission (NGN)', 'net_commission', 'money'),
    ('Commission given (NGN)', 'commission_given', 'money'), ('Balance commission (NGN)', 'balance_commission', 'money'),
    ('Discount currency', 'discount_currency', 'text'), ('Discount rate', 'discount_rate', 'rate'),
    ('Published fare (discount currency)', 'foreign_published_fare', 'money'),
    ('Net commission (discount currency)', 'foreign_net_commission', 'money'),
    ('Commission given (discount currency)', 'foreign_commission_given', 'money'),
    ('Balance commission (discount currency)', 'foreign_balance_commission', 'money'),
]


def service_columns(service, scope=REVIEWED):
    """(columns, the first column of each group) of one service's sheet."""
    sections = [columns for _label, columns in service_sections(service, scope)]
    starts = [section[0][0] for section in sections if section]
    return [column for section in sections for column in section], starts


def service_sections(service, scope=REVIEWED):
    """The columns of one service's sheet, in labelled groups: [(label, columns)]."""
    first = lambda sr: _latest(sr, 'first')  # noqa: E731
    final = lambda sr: _latest(sr, 'final')  # noqa: E731
    people_header, people_key = PEOPLE[service]

    def people(line):
        if line.component is not None:
            return _names(line.component.details.get(people_key))
        return _names(_people(line.request))

    def vendor(line):
        if line.component is not None:
            return line.component.details.get('vendor')
        return _vendor(line.request)

    def money(field):
        def read(line):
            owner = line.component if line.component is not None else line.request
            return getattr(owner, field)
        return read

    def revenue(line):
        owner = line.component if line.component is not None else line.request
        return owner.selling_price - owner.cost_price

    def foreign_revenue(line):
        selling, cost = _foreign(line)
        return selling - cost if selling is not None and cost is not None else None

    # A package's part is under the package's (PKG-) reference; "Package
    # component" says which part it is ("Flight 1").
    identity = [
        ('Reference', _request(lambda sr: sr.reference), 'text'),
        (
            'Package component',
            lambda line: f'{line.component.get_kind_display()} {line.component.position + 1}' if line.component else '',
            'text',
        ),
        ('Title', _request(lambda sr: sr.title), 'text'),
        ('Day', _request(lambda sr: sr.review_day), 'date'),
        ('Status', _request(lambda sr: sr.get_status_display()), 'text'),
        ('Reviewed by', _request(lambda sr: _name(sr.reviewed_by)), 'text'),
        ('Reviewed at', _request(lambda sr: _local(sr.reviewed_at)), 'datetime'),
        ('Edited after review', _request(lambda sr: _yes(sr.edited_after_review)), 'text'),
    ]
    if scope == ALL:
        identity = with_waiting_for(identity, _request(waiting_for))
    party = [
        ('Payment', _request(lambda sr: sr.get_payment_type_display()), 'text'),
        ('Client or affiliate', _request(lambda sr: sr.get_party_type_display()), 'text'),
        ('Client', _request(lambda sr: sr.client_name), 'text'),
        ('Client TIN', _request(_tin), 'text'),
        ('Client currency', _request(lambda sr: sr.client.currency if sr.client else ''), 'text'),
        ('Cash client on file', _request(_on_file), 'text'),
        ('Relationship manager', _request(lambda sr: _name(sr.relationship_manager)), 'text'),
        ('Referrer', _request(lambda sr: _name(sr.referrer)), 'text'),
    ]
    details = [(people_header, people, 'text')]
    details += [(header, _field(service, key, kind), kind) for header, key, kind in DETAILS[service]]
    if service == Service.TICKET:
        # Filled for a ticket of several flights only.
        flights = _field(service, 'flights')
        details.append(('Flights', lambda line: flights_text(flights(line)), 'text'))
    if service == Service.PACKAGE:
        details.append(('Package components', lambda line: len(line.request.components.all()), 'int'))
        details.append(('Primary vendor', vendor, 'text'))
    else:
        details.append(('Vendor', vendor, 'text'))
    discount = [(header, _field(service, key, kind), kind) for header, key, kind in DISCOUNT] if service == Service.TICKET else []
    pricing = [
        ('Selling price (NGN)', money('selling_price'), 'money'),
        ('Cost price (NGN)', money('cost_price'), 'money'),
        ('Revenue (NGN)', revenue, 'money'),
        ('Pricing currency', lambda line: line.request.pricing_currency if _foreign(line)[0] is not None else '', 'text'),
        ('Pricing rate', lambda line: line.request.pricing_rate if _foreign(line)[0] is not None else None, 'rate'),
        ('Selling price (pricing currency)', lambda line: _foreign(line)[0], 'money'),
        ('Cost price (pricing currency)', lambda line: _foreign(line)[1], 'money'),
        ('Revenue (pricing currency)', foreign_revenue, 'money'),
    ]
    cash = [
        ('Amount received (NGN, cash)', _own(_at_submission('amount_paid')), 'money'),
        ('Payment currency', _own(lambda sr: sr.payment_currency), 'text'),
        ('Payment rate', _own(lambda sr: sr.payment_rate), 'rate'),
        ('Amount received (payment currency)', _own(_at_submission('foreign_amount_paid')), 'money'),
        ('Excess received', _own(lambda sr: sr.excess_received[0] if sr.excess_received else None), 'money'),
        ('Excess received in', _own(lambda sr: sr.excess_received[1] if sr.excess_received else ''), 'text'),
        *[(header, _own(value), kind) for header, value, kind in CHECKED],
    ]
    part = [
        ('Payment status', _own(lambda sr: sr.get_payment_status_display() if sr.payment_status else ''), 'text'),
        ('Why it was part paid', _own(lambda sr: sr.part_payment_reason), 'text'),
        ('Later payments (NGN)', _own(_later), 'money'),
        ('Balance due', _own(lambda sr: sr.balance_due if sr.balance_due and sr.balance_due > 0 else None), 'money'),
        ('Balance due in', _own(lambda sr: sr.balance_currency if sr.balance_due and sr.balance_due > 0 else ''), 'text'),
        ('Client will pay by', _own(lambda sr: sr.pay_by if sr.balance_due and sr.balance_due > 0 else None), 'date'),
        ('Payment evidence file', _own(evidence_names), 'text'),
    ]
    refund = [
        ('Refund status', _own(lambda sr: sr.get_refund_status_display() if sr.refund_status else ''), 'text'),
    ]
    credit = [
        ('Credit limit when submitted', _own(lambda sr: sr.credit_limit_at_submit), 'money'),
        ('Credit used when submitted', _own(lambda sr: sr.utilization_at_submit), 'money'),
        ('Amount charged to credit', _own(lambda sr: sr.requested_amount), 'money'),
        ('Charged in', _own(lambda sr: sr.requested_currency), 'text'),
    ]
    approvals = [
        ('First approval by', _own(lambda sr: _name(first(sr).decided_by) if first(sr) else ''), 'text'),
        ('First approval at', _own(lambda sr: _local(first(sr).created_at) if first(sr) else None), 'datetime'),
        ('Final approval by', _own(lambda sr: _name(final(sr).decided_by) if final(sr) else ''), 'text'),
        ('Final approval at', _own(lambda sr: _local(final(sr).created_at) if final(sr) else None), 'datetime'),
        ('Submitted by', _request(lambda sr: _name(sr.submitted_by)), 'text'),
        ('Submitted at', _request(lambda sr: _local(sr.created_at)), 'datetime'),
        ('Times sent back for changes', _own(lambda sr: sr.changes_count), 'int'),
    ]
    return [
        ('The request', identity), ('Client', party), ('Service details', details), ('Ticket discount', discount),
        ('Prices', pricing), ('Cash received', cash), ('Part payments', part), ('Refund', refund),
        ('Credit', credit), ('Approvals and history', approvals),
    ]


class PersonRow:
    """One person's prices on the People sheet: of a request, or of a package component."""

    def __init__(self, request, component, position, prices):
        self.request, self.component, self.position, self.prices = request, component, position, prices

    def money(self, field):
        value = self.prices.get(field)
        return Decimal(value) if value not in (None, '') else None

    @property
    def discount(self):
        """(currency, rate) of the person's ticket discount, when it is in another currency."""
        if self.component is not None:
            details = self.component.details
            rate = details.get('discount_rate')
            return details.get('discount_currency') or '', Decimal(rate) if rate else None
        ticket = getattr(self.request, 'ticket', None) if self.request.service == Service.TICKET else None
        return (ticket.discount_currency, ticket.discount_rate) if ticket is not None else ('', None)


def people_rows(items):
    """Every person priced on their own (requests made from 2026-12-09), in order."""
    rows = []
    for item in items:
        for position, prices in enumerate(item.participant_prices or []):
            rows.append(PersonRow(item, None, position, prices))
        if item.service == Service.PACKAGE:
            for component in item.components.all():
                for position, prices in enumerate(component.participant_prices or []):
                    rows.append(PersonRow(item, component, position, prices))
    return rows


def people_columns():
    def foreign(row):
        return row.money('foreign_selling_price') is not None

    return [
        ('Reference', lambda r: r.request.reference, 'text'),
        ('Day', lambda r: r.request.review_day, 'date'),
        ('Client', lambda r: r.request.client_name, 'text'),
        ('Service', lambda r: r.request.get_service_display(), 'text'),
        ('Component', lambda r: f'{r.component.get_kind_display()} {r.component.position + 1}' if r.component else '', 'text'),
        ('Person', lambda r: r.prices.get('name', ''), 'text'),
        ('Selling price (NGN)', lambda r: r.money('selling_price'), 'money'),
        ('Cost price (NGN)', lambda r: r.money('cost_price'), 'money'),
        ('Revenue (NGN)', lambda r: r.money('revenue'), 'money'),
        ('Pricing currency', lambda r: r.request.pricing_currency if foreign(r) else '', 'text'),
        ('Pricing rate', lambda r: r.request.pricing_rate if foreign(r) else None, 'rate'),
        ('Selling price (pricing currency)', lambda r: r.money('foreign_selling_price'), 'money'),
        ('Cost price (pricing currency)', lambda r: r.money('foreign_cost_price'), 'money'),
        ('Revenue (pricing currency)', lambda r: r.money('foreign_revenue'), 'money'),
        ('Published fare (NGN)', lambda r: r.money('published_fare'), 'money'),
        ('Net commission (NGN)', lambda r: r.money('net_commission'), 'money'),
        ('Commission given (NGN)', lambda r: r.money('commission_given'), 'money'),
        ('Balance commission (NGN)', lambda r: r.money('balance_commission'), 'money'),
        ('Discount currency', lambda r: r.discount[0] if r.money('foreign_published_fare') is not None else '', 'text'),
        ('Discount rate', lambda r: r.discount[1] if r.money('foreign_published_fare') is not None else None, 'rate'),
        ('Published fare (discount currency)', lambda r: r.money('foreign_published_fare'), 'money'),
        ('Net commission (discount currency)', lambda r: r.money('foreign_net_commission'), 'money'),
        ('Commission given (discount currency)', lambda r: r.money('foreign_commission_given'), 'money'),
        ('Balance commission (discount currency)', lambda r: r.money('foreign_balance_commission'), 'money'),
    ]


# Writing -------------------------------------------------------------------

FORMATS = {'money': MONEY_FORMAT, 'rate': RATE_FORMAT, 'date': DATE_FORMAT, 'datetime': DATETIME_FORMAT}
MIN_WIDTHS = {'money': 14, 'rate': 11, 'date': 12, 'datetime': 17, 'int': 9, 'text': 10}
MAX_WIDTH = 45

# Header fills, one per group of columns (soft tints, dark text), in turn.
GROUP_FILLS = ['D9E2F3', 'E2EFDA', 'FFF2CC', 'FCE4D6', 'E4DFEC', 'DDEBF7', 'EDEDED', 'F8CBAD', 'C6E0B4', 'FFE699']
HEADER_TEXT = '1F2937'
BORDER_COLOR = '9CA3AF'

# The first column of each group, per sheet: the header colour changes there.
TRANSACTION_GROUPS = [
    'Reference', 'Payment', 'Passengers / applicants / guests / travellers / people', 'Published fare (NGN)',
    'Selling price (NGN)', 'Amount received (NGN, cash)', 'Payment status', 'Refund status',
    'Credit limit when submitted', 'First approval by',
]
GROUPS = {
    'Voided': ['Voided by', *TRANSACTION_GROUPS],
    'People': ['Reference', 'Person', 'Selling price (NGN)', 'Published fare (NGN)'],
    'Later payments': ['Reference', 'Recorded at', 'Amount (NGN)', 'Payment evidence file', 'Payment status now'],
    'Refunds': [
        'Reference', 'Refund of', 'Payment', 'Original value (NGN)', 'Amount to refund (NGN)', 'Reason',
        'Payout', 'First approval by', 'Submitted by',
    ],
    'Credit clients': ['Client name', 'Client currency', 'Transactions in period', 'Transactions all time', 'Relationship manager'],
    'Cash clients': ['Client name', 'Transactions in period', 'Transactions all time', 'Relationship manager'],
    'Repayments': ['Client name', 'Credit utilization before', 'Proof of repayment file', 'Recorded at', 'Reversed'],
}
TAB_COLORS = {
    'Tickets': '2F5597', 'Visas': '2F5597', 'Hotels': '2F5597', 'Other services': '2F5597',
    'Travel packages': '2F5597', 'People': '548235', 'Summary': 'BF8F00',
    'Voided': '7F7F7F', 'Later payments': 'C55A11', 'Refunds': 'C00000',
    'Credit clients': '7030A0', 'Cash clients': '7030A0', 'Repayments': '00B050',
}


def _put(sheet, row, column, value, kind='text'):
    """One cell. Text is always written as text, so nothing typed into a request
    (a name starting with "=", say) can become a formula."""
    if value in (None, ''):
        return sheet.cell(row=row, column=column)
    if kind in ('money', 'rate') and not isinstance(value, Decimal):
        value = Decimal(str(value))
    if kind == 'text':
        # Anything a spreadsheet cannot hold is left out rather than failing the export.
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

        value = ILLEGAL_CHARACTERS_RE.sub('', str(value))
    cell = sheet.cell(row=row, column=column, value=value)
    if kind == 'text':
        cell.data_type = 's'
    elif kind in FORMATS:
        cell.number_format = FORMATS[kind]
    return cell


def _shown_length(value, kind):
    """About how many characters a value takes on screen, for the column width."""
    if value in (None, ''):
        return 0
    if kind == 'money':
        return len(f'{Decimal(str(value)):,.2f}') + 1
    if kind == 'rate':
        return len(f'{Decimal(str(value)):,.2f}') + 3
    if kind == 'date':
        return 11
    if kind == 'datetime':
        return 17
    return max(len(line) for line in str(value).splitlines() or [''])


def _header_cell(cell, fill):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    cell.font = Font(bold=True, color=HEADER_TEXT)
    cell.fill = PatternFill('solid', start_color=fill, end_color=fill)
    cell.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
    cell.border = Border(bottom=Side(style='medium', color=BORDER_COLOR), right=Side(style='thin', color='FFFFFF'))


def _table(sheet, columns, items, groups=None, keep=None):
    """A sheet of one row per item: coloured, wrapped headers by group, widths
    that fit the values, header and first column frozen, a filter on every
    column, and set up to print landscape one page wide. `keep` (headers) leaves
    out the other columns; each kept column keeps its group's colour."""
    from openpyxl.utils import get_column_letter

    starts = groups if groups is not None else GROUPS.get(sheet.title, [])
    group = -1
    grouped = []
    for header, read, kind in columns:
        if header in starts or group < 0:
            group += 1
        if keep is None or header in keep:
            grouped.append((group, header, read, kind))
    columns = [(header, read, kind) for _group, header, read, kind in grouped]
    lines = 1
    for index, (group, header, read, kind) in enumerate(grouped, start=1):
        values = [read(item) for item in items]
        for row, value in enumerate(values, start=2):
            _put(sheet, row, index, value, kind)
        longest_word = max(len(word) for word in header.split())
        content = max((_shown_length(value, kind) for value in values), default=0)
        width = min(max(MIN_WIDTHS.get(kind, 10), longest_word + 2, content + 2, min(len(header), 18) + 2), MAX_WIDTH)
        sheet.column_dimensions[get_column_letter(index)].width = width
        _header_cell(_put(sheet, 1, index, header), GROUP_FILLS[group % len(GROUP_FILLS)])
        lines = max(lines, -(-len(header) // max(int(width) - 2, 1)))
    sheet.row_dimensions[1].height = 15 * min(lines, 4) + 6
    sheet.freeze_panes = 'B2'
    if items:
        sheet.auto_filter.ref = f'A1:{get_column_letter(len(columns))}{len(items) + 1}'
    _page_setup(sheet, landscape=True)


def _muted():
    from openpyxl.styles import Font

    return Font(italic=True, color='6B7280')


def _page_setup(sheet, *, landscape):
    sheet.sheet_properties.tabColor = TAB_COLORS.get(sheet.title)
    sheet.page_setup.orientation = 'landscape' if landscape else 'portrait'
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    if landscape:
        sheet.print_title_rows = '1:1'


def _heading(sheet, row, text, size=12):
    from openpyxl.styles import Font

    _put(sheet, row, 1, text).font = Font(bold=True, size=size, color='2F5597')
    return row + 1


def _rows(sheet, row, header, lines, kinds):
    """A small table on the summary sheet; returns the row after it and a blank one.
    A line that starts with "Total" is bold, with a line above it."""
    from openpyxl.styles import Border, Font, Side

    for index, text in enumerate(header, start=1):
        _header_cell(_put(sheet, row, index, text), GROUP_FILLS[0])
    row += 1
    for line in lines:
        is_total = line and line[0] == 'Total'
        for index, (value, kind) in enumerate(zip(line, kinds), start=1):
            cell = _put(sheet, row, index, value, kind)
            if is_total:
                cell.font = Font(bold=True)
                cell.border = Border(top=Side(style='thin', color=BORDER_COLOR), bottom=Side(style='double', color=BORDER_COLOR))
        row += 1
    if not lines:
        _put(sheet, row, 1, 'None').font = _muted()
        row += 1
    return row + 1


def _summary(
    sheet, *, start, end, items, excluded, user, exported_at, voided_count=0, later=(), refunded=(), scope=REVIEWED,
    own=None,
):
    everything_in = items
    if scope == ALL:
        # The totals count only what went through.
        items = [item for item in items if went_through(item)]
        every_refund, refunded = refunded, [item for item in refunded if went_through(item)]
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    from openpyxl.styles import Alignment, Font

    row = _heading(
        sheet, 1,
        f"Service requests of {_name(own)}'s clients" if own is not None
        else 'All service requests' if scope == ALL else 'Reviewed service request transactions',
        size=14,
    )
    if scope == ALL:
        counts = [
            ('Requests in this file, by the day they were submitted', len(everything_in), 'int'),
            ('Went through: counted in the totals', len(items), 'int'),
            (
                'Not in the totals: waiting for approval, sent back, rejected, cancelled or voided',
                len(everything_in) - len(items), 'int',
            ),
            ('Voided the day they were submitted (listed on their own sheet too)', voided_count, 'int'),
            ('Later payments received in these days (own sheet)', len(later), 'int'),
            ('Refunds, whatever their status (own sheet, not in totals)', len(every_refund), 'int'),
        ]
    else:
        counts = [
            ('Transactions in this file', len(items), 'int'),
            ('Left out: not reviewed yet', excluded, 'int'),
            ('Voided the day they were submitted (own sheet, not in totals)', voided_count, 'int'),
            ('Later payments received in these days (own sheet)', len(later), 'int'),
            ('Refunds (own sheet, not in totals)', len(refunded), 'int'),
        ]
    for label, value, kind in (
        ('From', start, 'date'),
        ('To', end, 'date'),
        ('Exported by', _name(user), 'text'),
        ('Exported at', _local(exported_at), 'datetime'),
        *counts,
        ('Package components', 'Each flight, hotel, visa or other service of a package is also a row on '
                               "that service's sheet, under the package's PKG- reference. The totals here count "
                               'each package once, under Travel package.', 'text'),
    ):
        _put(sheet, row, 1, label).font = Font(color='4B5563')
        _put(sheet, row, 2, value, kind).alignment = Alignment(horizontal='left')
        row += 1
    row += 1

    if scope == ALL:
        by_status = defaultdict(int)
        for item in everything_in:
            by_status[item.status] += 1
        row = _heading(sheet, row, 'By status')
        row = _rows(
            sheet, row, ['Status', 'Requests'],
            [[Status(status).label, by_status[status]] for status in Status.values if status in by_status],
            ['text', 'int'],
        )
        per_day = defaultdict(lambda: [0, 0])
        for item in everything_in:
            counted = per_day[timezone.localdate(item.created_at)]
            counted[0] += 1
            counted[1] += went_through(item)
        row = _heading(sheet, row, 'Days submitted')
        row = _rows(
            sheet, row, ['Day', 'Requests', 'Went through'], [[day, *per_day[day]] for day in days],
            ['date', 'int', 'int'],
        )
    else:
        per_day = defaultdict(int)
        for item in items:
            per_day[item.review_day] += 1
        row = _heading(sheet, row, 'Days')
        row = _rows(
            sheet, row, ['Day', 'Transactions'],
            [[day, per_day[day]] for day in days],
            ['date', 'int'],
        )

    def totals(key):
        groups = defaultdict(lambda: [0, Decimal(0), Decimal(0), Decimal(0)])
        for item in items:
            group = groups[key(item)]
            group[0] += 1
            group[1] += item.selling_price
            group[2] += item.cost_price
            group[3] += item.revenue
        return groups

    money_kinds = ['text', 'int', 'money', 'money', 'money']
    header = ['', 'Transactions', 'Selling price (NGN)', 'Cost price (NGN)', 'Revenue (NGN)']
    by_service = totals(lambda item: item.service)
    row = _heading(sheet, row, 'By service')
    lines = [[Service(service).label, *by_service[service]] for service in Service.values if service in by_service]
    everything = [sum(line[index] for line in lines) for index in range(1, 5)] if lines else [0, 0, 0, 0]
    row = _rows(sheet, row, ['Service', *header[1:]], [*lines, ['Total', *everything]], money_kinds)

    by_payment = totals(lambda item: item.payment_type)
    row = _heading(sheet, row, 'By payment')
    row = _rows(
        sheet, row, ['Payment', *header[1:]],
        [[ServiceRequest.PaymentType(kind).label, *by_payment[kind]] for kind in ServiceRequest.PaymentType.values
         if kind in by_payment],
        money_kinds,
    )

    cash = [item for item in items if item.payment_type == ServiceRequest.PaymentType.CASH]
    row = _heading(sheet, row, 'Cash received')
    row = _rows(
        sheet, row, ['Transactions', 'Amount received (NGN)'],
        [[len(cash), sum((item.amount_paid or Decimal(0) for item in cash if arrived(item)), Decimal(0))]],
        ['int', 'money'],
    )
    counted = [payment for payment in later if arrived(payment)]
    row = _heading(sheet, row, 'Later payments received in these days')
    row = _rows(
        sheet, row, ['Payments', 'Amount received (NGN)'],
        [[len(counted), sum((payment.amount for payment in counted), Decimal(0))]],
        ['int', 'money'],
    )

    by_method = defaultdict(lambda: [0, Decimal(0)])
    for item in refunded:
        entry = by_method[item.refund.get_method_display()]
        entry[0] += 1
        entry[1] += item.selling_price
    row = _heading(sheet, row, 'Refunds')
    row = _rows(
        sheet, row, ['Refund by', 'Refunds', 'Amount (NGN)'],
        [[method, count, amount] for method, (count, amount) in sorted(by_method.items())],
        ['text', 'int', 'money'],
    )

    charged = defaultdict(lambda: [0, Decimal(0)])
    for item in items:
        if item.payment_type == ServiceRequest.PaymentType.CREDIT and item.requested_amount is not None:
            entry = charged[(item.client_name, item.requested_currency)]
            entry[0] += 1
            entry[1] += item.requested_amount
    row = _heading(sheet, row, 'Credit charged per client')
    _rows(
        sheet, row, ['Client', 'Currency', 'Transactions', 'Amount charged'],
        [[client, currency, count, amount] for (client, currency), (count, amount) in sorted(charged.items())],
        ['text', 'text', 'int', 'money'],
    )
    sheet.column_dimensions['A'].width = 58
    for letter in 'BCDE':
        sheet.column_dimensions[letter].width = 20
    sheet.sheet_view.showGridLines = False
    _page_setup(sheet, landscape=False)


def build(start, end, *, user, services, exported_at=None, sheets=None, fields=None, scope=REVIEWED, own=None):
    """The workbook as bytes, and how many transactions it holds. `sheets` and
    `fields` (keys, see `choices`) narrow it; None means every sheet or field.
    `scope`: the reviewed transactions, or every request submitted in the days.
    `own`: a salesperson, whose own clients are all it holds."""
    from openpyxl import Workbook

    exported_at = exported_at or timezone.now()
    items = list(transactions(start, end, services, scope, own))
    wanted = set(sheets) if sheets is not None else None
    keep = None
    if fields is not None:
        chosen = set(fields)
        keep = {header for header in all_headers(scope) if header == ALWAYS or field_key(header) in chosen}

    def table(key, title, columns, rows, groups=None):
        if wanted is None or key in wanted:
            _table(workbook.create_sheet(title), columns, rows, groups=groups, keep=keep)

    workbook = Workbook()
    workbook.remove(workbook.active)
    for service, title in SERVICE_SHEETS:
        if service in services:
            columns, starts = service_columns(service, scope)
            table(SERVICE_SHEET_KEYS[service], title, columns, service_lines(items, service), groups=starts)
    table('people', 'People', people_columns(), people_rows(items))
    void_items = list(voided(start, end, services, scope, own))
    later = list(later_payments(start, end, services, scope, own))
    refunded = list(refunds(start, end, services, scope, own))
    if wanted is None or 'summary' in wanted:
        _summary(
            workbook.create_sheet('Summary'), start=start, end=end, items=items,
            excluded=0 if scope == ALL else left_out(start, end, services), user=user, exported_at=exported_at,
            voided_count=len(void_items), later=later, refunded=refunded, scope=scope, own=own,
        )
    table('voided', 'Voided', voided_columns(), void_items)
    table('later_payments', 'Later payments', payment_columns(), later)
    table('refunds', 'Refunds', with_waiting_for(refund_columns()) if scope == ALL else refund_columns(), refunded)
    if wanted is None or 'credit_clients' in wanted:
        table('credit_clients', 'Credit clients', credit_client_columns(), credit_client_rows(start, end, services, scope, own))
    if wanted is None or 'cash_clients' in wanted:
        table('cash_clients', 'Cash clients', cash_client_columns(), cash_client_rows(start, end, services, scope, own))
    if wanted is None or 'repayments' in wanted:
        table('repayments', 'Repayments', repayment_columns(), client_repayments(start, end, own))
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue(), len(items)


# Clients and repayments (2026-12-18) ---------------------------------------
#
# A client is on its sheet when anything happened to it in the days: it was
# added or changed, a transaction of it was reviewed, or (credit) it repaid.
# "In period" figures count the reviewed transactions of the days (of the
# exporter's services, refunds left out), or with `ALL` those submitted in the
# days that went through; "now" figures are as they stand.

class ClientRow:
    def __init__(self, client, figures, overall):
        self.client = client
        self.figures = figures
        self.overall = overall

    def get(self, key, default=Decimal(0)):
        return self.figures.get(key, default)


def _client_figures(start, end, services, field, scope=REVIEWED, own=None):
    """{client id: {count, sold, revenue, charged, received}} for the reviewed
    transactions of the days, and {client id: (count, last)} for all time."""
    from django.db.models import Max, Sum

    period = {}
    # Over the ids: the range query's joins can repeat a transaction.
    ids = transactions(start, end, services, scope, own).filter(
        **{f'{field}__isnull': False}, status__in=ServiceRequest.THROUGH_STATUSES,
    ).values('pk')
    for row in (
        ServiceRequest.objects.filter(pk__in=ids).order_by()
        .values(field).annotate(
            count=Count('id'), sold=Sum('selling_price'), revenue=Sum('revenue'), charged=Sum('requested_amount'),
        )
    ):
        period[row[field]] = row
    if field == 'cash_client':

        for item in ServiceRequest.objects.filter(pk__in=ids).prefetch_related('payments'):
            figures = period.setdefault(item.cash_client_id, {})
            received = sum((naira for naira, _c, _t in payment_rules.received(item)), Decimal(0))
            figures['received'] = figures.get('received', Decimal(0)) + received
    overall = {
        row[field]: (row['count'], row['last'])
        for row in ServiceRequest.objects.filter(
            **{f'{field}__isnull': False}, status__in=ServiceRequest.THROUGH_STATUSES, service__in=services,
        ).exclude(service=Service.REFUND).order_by().values(field).annotate(count=Count('id'), last=Max('created_at'))
    }
    return period, overall


def credit_client_rows(start, end, services, scope=REVIEWED, own=None):
    from django.db.models import Sum

    from clients import repayments as client_rules
    from clients.models import CreditClient, CreditClientRepayment

    period, overall = _client_figures(start, end, services, 'client', scope, own)
    repaid = {
        row['client']: row['total']
        for row in CreditClientRepayment.objects
        .filter(paid_on__gte=start, paid_on__lte=end, reversed_at__isnull=True).order_by()
        .values('client').annotate(total=Sum('amount'))
    }
    clients = (
        CreditClient.objects.filter(_clients_of(own)).filter(client_rules.in_range(client_rules.notify.CREDIT, start, end, submitted=scope == ALL)).distinct()
        .select_related('relationship_manager', 'referrer', 'created_by', 'updated_by').order_by('name')
    )
    rows = []
    for client in clients:
        figures = dict(period.get(client.pk, {}))
        figures['repaid'] = repaid.get(client.pk, Decimal(0))
        rows.append(ClientRow(client, figures, overall.get(client.pk, (0, None))))
    return rows


def cash_client_rows(start, end, services, scope=REVIEWED, own=None):
    from clients import repayments as client_rules
    from clients.models import CashClient


    period, overall = _client_figures(start, end, services, 'cash_client', scope, own)
    owed = defaultdict(lambda: Decimal(0))
    for item in payment_rules.unpaid().filter(cash_client__isnull=False).prefetch_related('payments'):
        owed[item.cash_client_id] += payment_rules.owed_in_naira(item, list(item.payments.all()))
    clients = (
        CashClient.objects.filter(_clients_of(own)).filter(client_rules.in_range(client_rules.notify.CASH, start, end, submitted=scope == ALL)).distinct()
        .select_related('relationship_manager', 'referrer', 'created_by', 'updated_by').order_by('name')
    )
    rows = []
    for client in clients:
        figures = dict(period.get(client.pk, {}))
        figures['owed'] = owed.get(client.pk, Decimal(0))
        rows.append(ClientRow(client, figures, overall.get(client.pk, (0, None))))
    return rows


def _client_columns(credit):
    def c(read):
        return lambda row: read(row.client)

    columns = [
        ('Client name', c(lambda client: client.name), 'text'),
        ('Client TIN', c(lambda client: client.tin), 'text'),
        ('Contact person', c(lambda client: client.contact_person), 'text'),
        ('Client phone', c(lambda client: client.phone), 'text'),
        ('Client email', c(lambda client: client.email), 'text'),
        ('Client address', c(lambda client: client.address), 'text'),
        ('Client status', c(lambda client: client.get_status_display()), 'text'),
    ]
    if credit:
        columns += [
            ('Client currency', c(lambda client: client.currency), 'text'),
            ('Credit limit', c(lambda client: client.credit_limit), 'money'),
            ('Credit days', c(lambda client: client.credit_days), 'int'),
            ('Credit utilization now', c(lambda client: client.credit_utilization), 'money'),
            ('Available balance now', c(lambda client: client.available_balance), 'money'),
        ]
    columns += [
        ('Transactions in period', lambda row: row.get('count', 0), 'int'),
        ('Sold in period (NGN)', lambda row: row.get('sold'), 'money'),
        ('Revenue in period (NGN)', lambda row: row.get('revenue'), 'money'),
    ]
    if credit:
        columns += [
            ('Charged to credit in period', lambda row: row.get('charged'), 'money'),
            ('Repaid in period', lambda row: row.get('repaid'), 'money'),
        ]
    else:
        columns += [
            ('Received in period (NGN)', lambda row: row.get('received'), 'money'),
            ('Owed now (NGN)', lambda row: row.get('owed'), 'money'),
        ]
    columns += [
        ('Transactions all time', lambda row: row.overall[0], 'int'),
        ('Last transaction at', lambda row: _local(row.overall[1]), 'datetime'),
        ('Relationship manager', c(lambda client: _name(client.relationship_manager)), 'text'),
        ('Referrer', c(lambda client: _name(client.referrer)), 'text'),
        ('Client added at', c(lambda client: _local(client.created_at)), 'datetime'),
        ('Client added by', c(lambda client: _name(client.created_by)), 'text'),
        ('Client last changed at', c(lambda client: _local(client.updated_at)), 'datetime'),
        ('Client last changed by', c(lambda client: _name(client.updated_by)), 'text'),
        ('Client notes', c(lambda client: client.notes), 'text'),
    ]
    return columns


def credit_client_columns():
    return _client_columns(credit=True)


def cash_client_columns():
    return _client_columns(credit=False)


def client_repayments(start, end, own=None):
    """Repayments paid in the days (reversed ones too, marked)."""
    from clients.models import CreditClientRepayment

    return list(
        CreditClientRepayment.objects.filter(_clients_of(own, 'client__'), paid_on__gte=start, paid_on__lte=end)
        .select_related('client', 'recorded_by', 'reversed_by').order_by('paid_on', 'created_at')
    )


def repayment_columns():
    return [
        ('Client name', lambda entry: entry.client.name, 'text'),
        ('Paid on', lambda entry: entry.paid_on, 'date'),
        ('Amount repaid', lambda entry: entry.amount, 'money'),
        ('Repaid in', lambda entry: entry.currency, 'text'),
        ('Credit utilization before', lambda entry: entry.utilization_before, 'money'),
        ('Credit utilization after', lambda entry: entry.utilization_after, 'money'),
        ('Proof of repayment file', lambda entry: entry.proof_name, 'text'),
        ('Repayment note', lambda entry: entry.note, 'text'),
        ('Recorded at', lambda entry: _local(entry.created_at), 'datetime'),
        ('Recorded by', lambda entry: _name(entry.recorded_by), 'text'),
        ('Reversed', lambda entry: _yes(entry.reversed_at), 'text'),
        ('Reversed at', lambda entry: _local(entry.reversed_at), 'datetime'),
        ('Reversed by', lambda entry: _name(entry.reversed_by), 'text'),
        ('Why it was reversed', lambda entry: entry.reversal_reason, 'text'),
    ]


# Choosing the sheets and fields (2026-12-09) -------------------------------
#
# The export dialog offers every sheet and every field (a column header, once
# however many sheets have it); a field left out is left out of every sheet.
# Reference is always kept. Choices can be saved as named presets for the team.

SERVICE_SHEET_KEYS = {
    Service.TICKET: 'tickets', Service.VISA: 'visas', Service.HOTEL: 'hotels',
    Service.OTHER: 'other_services', Service.PACKAGE: 'travel_packages',
}
SHEET_TITLES = {
    **{SERVICE_SHEET_KEYS[service]: title for service, title in SERVICE_SHEETS},
    'people': 'People', 'summary': 'Summary', 'voided': 'Voided',
    'later_payments': 'Later payments', 'refunds': 'Refunds',
    'credit_clients': 'Credit clients', 'cash_clients': 'Cash clients', 'repayments': 'Repayments',
}
ALWAYS = 'Reference'


def field_key(header):
    """A field's key: its header in lower case, words joined by "_"."""
    return re.sub(r'[^a-z0-9]+', '_', header.lower()).strip('_')


# Keys of renamed fields, old to new, so saved presets and older forms keep working.
RENAMED_FIELDS = {
    'supporting_document_file': 'payment_evidence_file',  # 2026-12-21
}


def current_keys(fields):
    """Chosen field keys with renamed ones under their new key."""
    return [RENAMED_FIELDS.get(key, key) for key in fields]


def _sheet_groups(scope=REVIEWED):
    """[(sheet key, [(group label, columns)])] of every sheet with columns, in workbook order."""
    return [
        *((SERVICE_SHEET_KEYS[service], service_sections(service, scope)) for service, _title in SERVICE_SHEETS),
        ('people', [('People sheet', people_columns())]),
        ('voided', [('Voided sheet', voided_columns())]),
        ('later_payments', [('Later payments sheet', payment_columns())]),
        ('refunds', [('Refunds sheet', with_waiting_for(refund_columns()) if scope == ALL else refund_columns())]),
        ('credit_clients', [('Credit clients sheet', credit_client_columns())]),
        ('cash_clients', [('Cash clients sheet', cash_client_columns())]),
        ('repayments', [('Repayments sheet', repayment_columns())]),
    ]


def all_headers(scope=REVIEWED):
    return {header for _sheet, groups in _sheet_groups(scope) for _label, columns in groups for header, _r, _k in columns}


def sheets_for(services):
    """The keys of the sheets in this exporter's workbook, in order."""
    return [SERVICE_SHEET_KEYS[service] for service, _title in SERVICE_SHEETS if service in services] + [
        'people', 'summary', 'voided', 'later_payments', 'refunds', 'credit_clients', 'cash_clients', 'repayments',
    ]


def choices(services, scope=REVIEWED):
    """What an exporter of these services can choose: the sheets, and the
    fields in groups, each field with the sheets that have it."""
    available = sheets_for(services)
    groups, fields = {}, {}
    for sheet, sections in _sheet_groups(scope):
        if sheet not in available:
            continue
        for label, columns in sections:
            for header, _read, _kind in columns:
                key = field_key(header)
                if key not in fields:
                    fields[key] = {'key': key, 'label': header, 'always': header == ALWAYS, 'sheets': []}
                    groups.setdefault(label, []).append(fields[key])
                if sheet not in fields[key]['sheets']:
                    fields[key]['sheets'].append(sheet)
    return {
        'sheets': [{'key': key, 'label': SHEET_TITLES[key]} for key in available],
        'groups': [{'label': label, 'fields': items} for label, items in groups.items()],
    }


def check_choice(services, sheets, fields):
    """The problems with chosen sheets and fields, by parameter (empty when fine).
    Fields of either scope are known, as presets are shared by both; one the
    file does not have is left out of it."""
    problems = {}
    available = sheets_for(services)
    if not sheets:
        problems['sheets'] = 'Choose at least one sheet.'
    elif unknown := [key for key in sheets if key not in available]:
        problems['sheets'] = f'You cannot export these sheets: {", ".join(unknown)}.'
    known = {field['key'] for group in choices(services, ALL)['groups'] for field in group['fields']}
    if unknown := [key for key in fields if key not in known]:
        problems['fields'] = f'Unknown fields: {", ".join(unknown)}.'
    return problems


def file_name(start, end, all_time=False, scope=REVIEWED, own=None):
    name = 'my-clients-requests' if own is not None else 'all-service-requests' if scope == ALL else 'service-requests'
    if all_time:
        return f'{name}-all-time-to-{end.isoformat()}.xlsx'
    if start == end:
        return f'{name}-{start.isoformat()}.xlsx'
    return f'{name}-{start.isoformat()}-to-{end.isoformat()}.xlsx'

