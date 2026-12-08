"""The reviewed transactions of one day or a range of days, as an .xlsx workbook
for Tourism Accounts and Internal Control (audit and reconciliation).

Agreed at the team review of 2026-12-07: reviewed transactions only (whether or
not their day is closed, with a "Day closed" column), up to 31 days, three
sheets (Transactions, Package components, Summary), payment evidence by file
name only. Since added: Voided (stage D), Later payments (stage F) and Refunds
(stage G) sheets; refunds are left out of the transaction totals. Each export is
recorded in the audit log (views_api.py).
"""

import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, Prefetch, Q
from django.utils import timezone

from common.users import display_name

from . import access
from .models import ApprovalDecision, Audience, RequestEvent, RequestPayment, ReviewDay, Service, ServiceRequest
from . import refunds as refund_rules
from .services import component_summary

MAX_DAYS = 31
Status = ServiceRequest.Status
Review = ServiceRequest.ReviewStatus

MONEY_FORMAT = '#,##0.00'
RATE_FORMAT = '#,##0.000000'
DATE_FORMAT = 'yyyy-mm-dd'
DATETIME_FORMAT = 'yyyy-mm-dd hh:mm'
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
        return {'end': f'Export at most {MAX_DAYS} days at a time.'}
    return {}


def _in_range(start, end, services):
    return ServiceRequest.objects.filter(
        review_day__gte=start, review_day__lte=end, service__in=services, status__in=ServiceRequest.THROUGH_STATUSES,
    )


def transactions(start, end, services):
    """The reviewed transactions of the days, oldest day first, with everything
    the sheets read. Refunds have their own sheet (`refunds`)."""
    return (
        _in_range(start, end, services)
        .filter(review_status=Review.REVIEWED)
        .exclude(service=Service.REFUND)
        .select_related(
            'client', 'relationship_manager', 'referrer', 'submitted_by', 'reviewed_by',
            'ticket', 'visa', 'hotel', 'other_service', 'package',
        )
        .prefetch_related(
            Prefetch(
                'decisions',
                queryset=ApprovalDecision.objects.filter(decision=ApprovalDecision.Decision.APPROVED)
                .select_related('decided_by').order_by('created_at'),
            ),
            'components', 'payments',
        )
        .annotate(changes_count=Count(
            'events', filter=Q(events__action__in=[
                RequestEvent.Action.CHANGES_REQUESTED, RequestEvent.Action.REOPENED,
            ]),
        ))
        .order_by('review_day', 'created_at')
    )


def voided(start, end, services):
    """Transactions of the days voided the day they were submitted: listed on
    their own sheet, left out of every total."""
    return (
        ServiceRequest.objects.filter(
            review_day__gte=start, review_day__lte=end, service__in=services, status=Status.VOIDED,
        )
        .select_related(
            'client', 'relationship_manager', 'referrer', 'submitted_by', 'reviewed_by',
            'ticket', 'visa', 'hotel', 'other_service', 'package',
        )
        .prefetch_related(
            Prefetch(
                'decisions',
                queryset=ApprovalDecision.objects.filter(decision=ApprovalDecision.Decision.APPROVED)
                .select_related('decided_by').order_by('created_at'),
            ),
            'components',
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


def refunds(start, end, services):
    """The reviewed refunds of the days (stage G): their own sheet, not in the totals."""
    return (
        _in_range(start, end, services)
        .filter(review_status=Review.REVIEWED, service=Service.REFUND)
        .select_related('client', 'submitted_by', 'reviewed_by', 'refund__original', 'refund__paid_out_by')
        .prefetch_related(
            Prefetch(
                'decisions',
                queryset=ApprovalDecision.objects.filter(decision=ApprovalDecision.Decision.APPROVED)
                .select_related('decided_by').order_by('created_at'),
            ),
        )
        .order_by('review_day', 'created_at')
    )


def _latest(service_request, stage):
    """The last approval at a stage (a refund sent back is approved again)."""
    found = None
    for decision in service_request.decisions.all():
        if decision.stage == stage:
            found = decision
    return found


def refund_columns(closed_days):
    closed = _closed(closed_days)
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
        ('Day closed', lambda sr: _yes(closed(sr)), 'text'),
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
        ('Cancellation charge (refund currency)', lambda sr: detail(sr).cancellation_charge, 'money'),
        ('Service charge (refund currency)', lambda sr: detail(sr).service_charge, 'money'),
        ('Reason', lambda sr: detail(sr).reason, 'text'),
        ('Client approval obtained', lambda sr: _yes(detail(sr).client_approval), 'text'),
        ('Refund by', lambda sr: detail(sr).get_method_display(), 'text'),
        ('Bank', lambda sr: detail(sr).bank_name, 'text'),
        ('Account number', lambda sr: detail(sr).account_number, 'text'),
        ('Account name', lambda sr: detail(sr).account_name, 'text'),
        ('Credit note applied', lambda sr: _yes(detail(sr).credit_restored) if sr.client_id else '', 'text'),
        ('Payout', lambda sr: detail(sr).get_payout_status_display() if detail(sr).payout_status else '', 'text'),
        ('Paid out by', lambda sr: _name(detail(sr).paid_out_by), 'text'),
        ('Paid out at', lambda sr: _local(detail(sr).paid_out_at), 'datetime'),
        ('Payout proof file', lambda sr: detail(sr).payout_name, 'text'),
        ('Supporting document file', lambda sr: sr.evidence_name, 'text'),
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


def voided_columns(closed_days):
    def event(sr):
        return sr.void_events[0] if sr.void_events else None
    return [
        ('Voided by', lambda sr: _name(event(sr).actor) if event(sr) else '', 'text'),
        ('Voided at', lambda sr: _local(event(sr).created_at) if event(sr) else None, 'datetime'),
        ('Why it was voided', lambda sr: sr.closed_reason, 'text'),
        *transaction_columns(closed_days),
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


def _approval(service_request, stage):
    for decision in service_request.decisions.all():
        if decision.stage == stage:
            return decision
    return None


def _people(service_request):
    if service_request.service == Service.TICKET:
        return service_request.ticket.passengers
    if service_request.service == Service.VISA:
        return service_request.visa.applicants
    if service_request.service == Service.HOTEL:
        return service_request.hotel.guests
    if service_request.service == Service.PACKAGE:
        return service_request.package.travellers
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


def _later(service_request):
    payments = list(service_request.payments.all())
    return sum((payment.amount for payment in payments), Decimal(0)) if payments else None


def later_payments(start, end, services):
    """Payments added after submission (stage F) in the days (Lagos dates),
    on reviewed transactions: a payment shows once its transaction is reviewed again."""
    first = timezone.make_aware(datetime.combine(start, time.min))
    last = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))
    return (
        RequestPayment.objects.filter(
            created_at__gte=first, created_at__lt=last, request__service__in=services,
            request__review_status=Review.REVIEWED, request__status__in=ServiceRequest.THROUGH_STATUSES,
        )
        .select_related('request', 'recorded_by')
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
        ('Payment evidence file', lambda payment: payment.evidence_name, 'text'),
        ('Payment status now', lambda payment: payment.request.get_payment_status_display(), 'text'),
        ('Balance due now', lambda payment: max(payment.request.balance_due, Decimal(0)), 'money'),
        ('Balance due in', lambda payment: payment.request.balance_currency, 'text'),
    ]


def _closed(closed_days):
    def read(service_request):
        return closed_days.get(service_request.review_day)
    return read


# (header, value of a request, format): format is 'text', 'money', 'rate', 'date', 'datetime' or 'int'.
def transaction_columns(closed_days):
    closed = _closed(closed_days)
    first = lambda sr: _approval(sr, 'first')  # noqa: E731
    final = lambda sr: _approval(sr, 'final')  # noqa: E731
    return [
        # Identity and review.
        ('Reference', lambda sr: sr.reference, 'text'),
        ('Title', lambda sr: sr.title, 'text'),
        ('Service', lambda sr: sr.get_service_display(), 'text'),
        ('Day', lambda sr: sr.review_day, 'date'),
        ('Status', lambda sr: sr.get_status_display(), 'text'),
        ('Reviewed by', lambda sr: _name(sr.reviewed_by), 'text'),
        ('Reviewed at', lambda sr: _local(sr.reviewed_at), 'datetime'),
        ('Day closed', lambda sr: _yes(closed(sr)), 'text'),
        ('Day closed by', lambda sr: _name(closed(sr).closed_by) if closed(sr) else '', 'text'),
        ('Day closed at', lambda sr: _local(closed(sr).closed_at) if closed(sr) else None, 'datetime'),
        ('Edited after close', lambda sr: _yes(sr.edited_after_close), 'text'),
        # Party.
        ('Payment', lambda sr: sr.get_payment_type_display(), 'text'),
        ('Client or affiliate', lambda sr: sr.get_party_type_display(), 'text'),
        ('Client', lambda sr: sr.client_name, 'text'),
        ('Client TIN', lambda sr: sr.client.tin if sr.client else '', 'text'),
        ('Client currency', lambda sr: sr.client.currency if sr.client else '', 'text'),
        ('Relationship manager', lambda sr: _name(sr.relationship_manager), 'text'),
        ('Referrer', lambda sr: _name(sr.referrer), 'text'),
        # The service.
        ('Passengers / applicants / guests / travellers', lambda sr: _names(_people(sr)), 'text'),
        ('Airline', _detail('ticket', 'airline'), 'text'),
        ('PNR', _detail('ticket', 'pnr'), 'text'),
        ('Route', _detail('ticket', 'route'), 'text'),
        ('Departure date', _detail('ticket', 'departure_date'), 'date'),
        ('Return date', _detail('ticket', 'return_date'), 'date'),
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
        ('Amount received (NGN, cash)', lambda sr: sr.amount_paid, 'money'),
        ('Payment currency', lambda sr: sr.payment_currency, 'text'),
        ('Payment rate', lambda sr: sr.payment_rate, 'rate'),
        ('Amount received (payment currency)', lambda sr: sr.foreign_amount_paid, 'money'),
        ('Excess received', lambda sr: sr.excess_received[0] if sr.excess_received else None, 'money'),
        ('Excess received in', lambda sr: sr.excess_received[1] if sr.excess_received else '', 'text'),
        # Part payments (stage F).
        ('Payment status', lambda sr: sr.get_payment_status_display() if sr.payment_status else '', 'text'),
        ('Why it was part paid', lambda sr: sr.part_payment_reason, 'text'),
        ('Later payments (NGN)', lambda sr: _later(sr), 'money'),
        ('Balance due', lambda sr: sr.balance_due if sr.balance_due and sr.balance_due > 0 else None, 'money'),
        ('Balance due in', lambda sr: sr.balance_currency if sr.balance_due and sr.balance_due > 0 else '', 'text'),
        ('Payment evidence file', lambda sr: sr.evidence_name, 'text'),
        # Refunds of it the ED approved (stage G; the refunds are on their own sheet).
        ('Refund status', lambda sr: sr.get_refund_status_display() if sr.refund_status else '', 'text'),
        # Credit.
        ('Credit limit when submitted', lambda sr: sr.credit_limit_at_submit, 'money'),
        ('Credit used when submitted', lambda sr: sr.utilization_at_submit, 'money'),
        ('Amount charged to credit', lambda sr: sr.requested_amount, 'money'),
        ('Charged in', lambda sr: sr.requested_currency, 'text'),
        ('First approval by', lambda sr: _name(first(sr).decided_by) if first(sr) else '', 'text'),
        ('First approval at', lambda sr: _local(first(sr).created_at) if first(sr) else None, 'datetime'),
        ('Final approval by', lambda sr: _name(final(sr).decided_by) if final(sr) else '', 'text'),
        ('Final approval at', lambda sr: _local(final(sr).created_at) if final(sr) else None, 'datetime'),
        # History.
        ('Submitted by', lambda sr: _name(sr.submitted_by), 'text'),
        ('Submitted at', lambda sr: _local(sr.created_at), 'datetime'),
        ('Times sent back for changes', lambda sr: sr.changes_count, 'int'),
    ]


def _component_value(field):
    return lambda component: component.details.get(field)


def _component_date(field):
    def read(component):
        value = component.details.get(field)
        return date.fromisoformat(value) if value else None
    return read


def _component_money(field):
    def read(component):
        value = component.details.get(field)
        return Decimal(str(value)) if value not in (None, '') else None
    return read


_component_rate = _component_money


def component_columns():
    people = lambda c: _names(  # noqa: E731
        c.details.get('passengers') or c.details.get('guests') or c.details.get('applicants'),
    )
    return [
        ('Package reference', lambda c: c.request.reference, 'text'),
        ('Day', lambda c: c.request.review_day, 'date'),
        ('Client', lambda c: c.request.client_name, 'text'),
        ('Component', lambda c: f'{c.get_kind_display()} {c.position + 1}', 'text'),
        ('Kind', lambda c: c.get_kind_display(), 'text'),
        ('Description', component_summary, 'text'),
        ('Passengers / applicants / guests', people, 'text'),
        ('Vendor', _component_value('vendor'), 'text'),
        ('Airline', _component_value('airline'), 'text'),
        ('PNR', _component_value('pnr'), 'text'),
        ('Route', _component_value('route'), 'text'),
        ('Departure date', _component_date('departure_date'), 'date'),
        ('Return date', _component_date('return_date'), 'date'),
        ('Visa country', _component_value('country'), 'text'),
        ('Visa type', _component_value('visa_type'), 'text'),
        ('Hotel', _component_value('hotel_name'), 'text'),
        ('Location', _component_value('location'), 'text'),
        ('Check-in', _component_date('check_in'), 'date'),
        ('Check-out', _component_date('check_out'), 'date'),
        ('Room type', _component_value('room_type'), 'text'),
        ('Service type', _component_value('service_type'), 'text'),
        ('Service provider', _component_value('provider'), 'text'),
        ('Service date', _component_date('service_date'), 'date'),
        ('Duration', _component_value('duration'), 'text'),
        ('Published fare (NGN)', _component_money('published_fare'), 'money'),
        ('Net commission (NGN)', _component_money('net_commission'), 'money'),
        ('Commission given (NGN)', _component_money('commission_given'), 'money'),
        ('Balance commission (NGN)', _component_money('balance_commission'), 'money'),
        ('Discount currency', _component_value('discount_currency'), 'text'),
        ('Discount rate', _component_rate('discount_rate'), 'rate'),
        ('Published fare (discount currency)', _component_money('foreign_published_fare'), 'money'),
        ('Net commission (discount currency)', _component_money('foreign_net_commission'), 'money'),
        ('Commission given (discount currency)', _component_money('foreign_commission_given'), 'money'),
        ('Balance commission (discount currency)', _component_money('foreign_balance_commission'), 'money'),
        ('Selling price (NGN)', lambda c: c.selling_price, 'money'),
        ('Cost price (NGN)', lambda c: c.cost_price, 'money'),
        ('Revenue (NGN)', lambda c: c.selling_price - c.cost_price, 'money'),
        ('Pricing currency', lambda c: c.request.pricing_currency if c.foreign_selling_price is not None else '', 'text'),
        ('Pricing rate', lambda c: c.request.pricing_rate if c.foreign_selling_price is not None else None, 'rate'),
        ('Selling price (pricing currency)', lambda c: c.foreign_selling_price, 'money'),
        ('Cost price (pricing currency)', lambda c: c.foreign_cost_price, 'money'),
        (
            'Revenue (pricing currency)',
            lambda c: c.foreign_selling_price - c.foreign_cost_price
            if c.foreign_selling_price is not None and c.foreign_cost_price is not None else None,
            'money',
        ),
    ]


# Writing -------------------------------------------------------------------

FORMATS = {'money': MONEY_FORMAT, 'rate': RATE_FORMAT, 'date': DATE_FORMAT, 'datetime': DATETIME_FORMAT}
WIDTHS = {'money': 16, 'rate': 14, 'date': 12, 'datetime': 17, 'int': 10}


def _put(sheet, row, column, value, kind='text'):
    """One cell. Text is always written as text, so nothing typed into a request
    (a name starting with "=", say) can become a formula."""
    if value in (None, ''):
        return sheet.cell(row=row, column=column)
    if kind in ('money', 'rate') and not isinstance(value, Decimal):
        value = Decimal(str(value))
    if kind == 'text':
        value = str(value)
    cell = sheet.cell(row=row, column=column, value=value)
    if kind == 'text':
        cell.data_type = 's'
    elif kind in FORMATS:
        cell.number_format = FORMATS[kind]
    return cell


def _table(sheet, columns, items):
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    for index, (header, _read, kind) in enumerate(columns, start=1):
        cell = _put(sheet, 1, index, header)
        cell.font = Font(bold=True)
        sheet.column_dimensions[get_column_letter(index)].width = max(WIDTHS.get(kind, 18), min(len(header) + 2, 30))
    for row, item in enumerate(items, start=2):
        for index, (_header, read, kind) in enumerate(columns, start=1):
            _put(sheet, row, index, read(item), kind)
    sheet.freeze_panes = 'B2'
    if items:
        sheet.auto_filter.ref = f'A1:{get_column_letter(len(columns))}{len(items) + 1}'


def _heading(sheet, row, text):
    from openpyxl.styles import Font

    _put(sheet, row, 1, text).font = Font(bold=True, size=12)
    return row + 1


def _rows(sheet, row, header, lines, kinds):
    """A small table on the summary sheet; returns the row after it and a blank one."""
    from openpyxl.styles import Font

    for index, text in enumerate(header, start=1):
        _put(sheet, row, index, text).font = Font(bold=True)
    row += 1
    for line in lines:
        for index, (value, kind) in enumerate(zip(line, kinds), start=1):
            _put(sheet, row, index, value, kind)
        row += 1
    return row + 1


def _summary(sheet, *, start, end, items, excluded, closed_days, user, exported_at, voided_count=0, later=(), refunded=()):
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    row = _heading(sheet, 1, 'Reviewed service request transactions')
    for label, value, kind in (
        ('From', start, 'date'),
        ('To', end, 'date'),
        ('Exported by', _name(user), 'text'),
        ('Exported at', _local(exported_at), 'datetime'),
        ('Transactions in this file', len(items), 'int'),
        ('Left out: not reviewed yet', excluded, 'int'),
        ('Voided the day they were submitted (own sheet, not in totals)', voided_count, 'int'),
        ('Later payments received in these days (own sheet)', len(later), 'int'),
        ('Refunds (own sheet, not in totals)', len(refunded), 'int'),
    ):
        _put(sheet, row, 1, label)
        _put(sheet, row, 2, value, kind)
        row += 1
    row += 1

    per_day = defaultdict(int)
    for item in items:
        per_day[item.review_day] += 1
    row = _heading(sheet, row, 'Days')
    row = _rows(
        sheet, row, ['Day', 'Transactions', 'Day closed', 'Closed by', 'Closed at'],
        [
            [day, per_day[day], _yes(closed_days.get(day)),
             _name(closed_days[day].closed_by) if day in closed_days else '',
             _local(closed_days[day].closed_at) if day in closed_days else None]
            for day in days
        ],
        ['date', 'int', 'text', 'text', 'datetime'],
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
        [[len(cash), sum((item.amount_paid or Decimal(0) for item in cash), Decimal(0))]],
        ['int', 'money'],
    )
    row = _heading(sheet, row, 'Later payments received in these days')
    row = _rows(
        sheet, row, ['Payments', 'Amount received (NGN)'],
        [[len(later), sum((payment.amount for payment in later), Decimal(0))]],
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
    sheet.column_dimensions['A'].width = 30
    for letter in 'BCDE':
        sheet.column_dimensions[letter].width = 20


def build(start, end, *, user, services, exported_at=None):
    """The workbook as bytes, and how many transactions it holds."""
    from openpyxl import Workbook

    exported_at = exported_at or timezone.now()
    items = list(transactions(start, end, services))
    closed_days = {
        record.day: record
        for record in ReviewDay.objects.filter(day__gte=start, day__lte=end, closed_at__isnull=False)
        .select_related('closed_by')
    }
    components = []
    for item in items:
        if item.service == Service.PACKAGE:
            for component in item.components.all():
                component.request = item  # already loaded: no query per component
                components.append(component)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Transactions'
    _table(sheet, transaction_columns(closed_days), items)
    _table(workbook.create_sheet('Package components'), component_columns(), components)
    void_items = list(voided(start, end, services))
    later = list(later_payments(start, end, services))
    refunded = list(refunds(start, end, services))
    _summary(
        workbook.create_sheet('Summary'), start=start, end=end, items=items,
        excluded=left_out(start, end, services), closed_days=closed_days, user=user, exported_at=exported_at,
        voided_count=len(void_items), later=later, refunded=refunded,
    )
    _table(workbook.create_sheet('Voided'), voided_columns(closed_days), void_items)
    _table(workbook.create_sheet('Later payments'), payment_columns(), later)
    _table(workbook.create_sheet('Refunds'), refund_columns(closed_days), refunded)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue(), len(items)


def file_name(start, end):
    if start == end:
        return f'service-requests-{start.isoformat()}.xlsx'
    return f'service-requests-{start.isoformat()}-to-{end.isoformat()}.xlsx'

