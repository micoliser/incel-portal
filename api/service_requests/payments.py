"""What a cash transaction has received and still owes (team review of
2026-12-07, stage F).

Received = the amount paid at submission plus every later payment
(RequestPayment). The balance is kept in the pricing currency when the
transaction is priced in another currency and every payment was made in that
currency (compared as typed, so no rounding through Naira); otherwise in
Naira. A balance of 0 or less is paid; below 0 is the excess received (a
label only).

Tourism Accounts confirms each payment once the head of Operations reviewed
the transaction (2026-12-21). A payment counts until they say it was not
received; only confirmed money can be refunded (refunds.paid).
"""

from decimal import Decimal

from django.db.models import Exists, OuterRef, Q

from .models import PaymentCheck, RequestPayment, ServiceRequest

PaymentStatus = ServiceRequest.PaymentStatus
Confirmation = PaymentCheck.Confirmation
NAIRA = 'NGN'


def received(service_request, payments=None, *, confirmed_only=False):
    """[(naira, currency or '', amount as typed or None), ...] of every payment
    that brought money in (not one Accounts said did not arrive;
    `confirmed_only`: only those they confirmed)."""
    if payments is None:
        payments = list(service_request.payments.all()) if service_request.pk else []

    def counts(item):
        if confirmed_only:
            return item.payment_confirmation == Confirmation.CONFIRMED
        return item.payment_confirmation != Confirmation.NOT_RECEIVED

    rows = []
    if service_request.amount_paid and counts(service_request):
        rows.append((service_request.amount_paid, service_request.payment_currency, service_request.foreign_amount_paid))
    rows += [(payment.amount, payment.currency, payment.foreign_amount) for payment in payments if counts(payment)]
    return rows


def balance(service_request, payments=None, *, confirmed_only=False):
    """(status, balance due, its currency); ('', None, '') for credit and refunds."""
    if service_request.payment_type != ServiceRequest.PaymentType.CASH or service_request.service == 'refund':
        return PaymentStatus.NONE, None, ''
    rows = received(service_request, payments, confirmed_only=confirmed_only)
    pricing = service_request.pricing_currency
    as_typed = (
        pricing
        and service_request.foreign_selling_price is not None
        and all(currency == pricing and typed is not None for _naira, currency, typed in rows)
    )
    if as_typed:
        due = service_request.foreign_selling_price - sum((typed for _naira, _currency, typed in rows), Decimal('0'))
        currency = pricing
    else:
        due = service_request.selling_price - sum((naira for naira, _currency, _typed in rows), Decimal('0'))
        currency = NAIRA
    if not rows:
        status = PaymentStatus.NOT_PAID
    elif due > 0:
        status = PaymentStatus.PARTIALLY_PAID
    else:
        status = PaymentStatus.PAID
    return status, due, currency


def owed_in_naira(service_request, payments=None):
    """What is still owed, in Naira (negative: excess), whatever the currency."""
    if service_request.payment_type != ServiceRequest.PaymentType.CASH or service_request.service == 'refund':
        return Decimal('0')
    return service_request.selling_price - sum((naira for naira, _c, _t in received(service_request, payments)), Decimal('0'))


def refresh_balance(service_request, *, save=True):
    """Work the payment status and balance out again (after a submission, a
    change or a payment)."""
    status, due, currency = balance(service_request)
    service_request.payment_status = status
    service_request.balance_due = due
    service_request.balance_currency = currency
    if save:
        service_request.save(update_fields=['payment_status', 'balance_due', 'balance_currency', 'updated_at'])
    return service_request


def describe(amount, currency, rate, typed):
    """'₦150,000.00' or 'USD 100.00 at ₦1,500 (₦150,000.00)'."""
    if currency and typed is not None:
        return f'{currency} {typed:,.2f} at ₦{rate.normalize():,f} (₦{amount:,.2f})'
    return f'₦{amount:,.2f}'


def unpaid():
    """Cash transactions that went through and still owe something."""
    return ServiceRequest.objects.filter(
        payment_type=ServiceRequest.PaymentType.CASH,
        status__in=ServiceRequest.THROUGH_STATUSES,
        payment_status__in=[PaymentStatus.NOT_PAID, PaymentStatus.PARTIALLY_PAID],
    )


# Confirmed by Tourism Accounts (2026-12-21) ----------------------------------

def waiting(service_request):
    """The payments not confirmed yet: the request itself for the one made at
    submission, then the later ones."""
    if service_request.payment_type != ServiceRequest.PaymentType.CASH or service_request.service == 'refund':
        return []
    found = [service_request] if service_request.amount_paid else []
    found += list(service_request.payments.all())
    return [item for item in found if item.payment_confirmation == Confirmation.WAITING]


def any_confirmed(service_request):
    """Whether Tourism Accounts confirmed any money on a cash transaction."""
    if service_request.payment_type != ServiceRequest.PaymentType.CASH or service_request.service == 'refund':
        return False
    return bool(received(service_request, confirmed_only=True))


def to_confirm():
    """A filter: transactions with a payment to confirm now (once reviewed)."""
    later = RequestPayment.objects.filter(request=OuterRef('pk'), payment_confirmation=Confirmation.WAITING)
    return Q(
        Q(amount_paid__gt=0, payment_confirmation=Confirmation.WAITING) | Exists(later),
        payment_type=ServiceRequest.PaymentType.CASH, status__in=ServiceRequest.THROUGH_STATUSES,
        review_status=ServiceRequest.ReviewStatus.REVIEWED,
    ) & ~Q(service='refund')


def as_paid(item):
    """(naira, currency, rate, amount as typed) of the submission's payment (the request) or a later one."""
    if isinstance(item, ServiceRequest):
        return item.amount_paid, item.payment_currency, item.payment_rate, item.foreign_amount_paid
    return item.amount, item.currency, item.rate, item.foreign_amount
