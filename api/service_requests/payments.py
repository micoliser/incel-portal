"""What a cash transaction has received and still owes (team review of
2026-12-07, stage F).

Received = the amount paid at submission plus every later payment
(RequestPayment). The balance is kept in the pricing currency when the
transaction is priced in another currency and every payment was made in that
currency (compared as typed, so no rounding through Naira); otherwise in
Naira. A balance of 0 or less is paid; below 0 is the excess received (a
label only).
"""

from decimal import Decimal

from .models import ServiceRequest

PaymentStatus = ServiceRequest.PaymentStatus
NAIRA = 'NGN'


def received(service_request, payments=None):
    """[(naira, currency or '', amount as typed or None), ...] of every payment
    that brought money in."""
    if payments is None:
        payments = list(service_request.payments.all()) if service_request.pk else []
    rows = []
    if service_request.amount_paid:
        rows.append((service_request.amount_paid, service_request.payment_currency, service_request.foreign_amount_paid))
    rows += [(payment.amount, payment.currency, payment.foreign_amount) for payment in payments]
    return rows


def balance(service_request, payments=None):
    """(status, balance due, its currency); ('', None, '') for credit and refunds."""
    if service_request.payment_type != ServiceRequest.PaymentType.CASH or service_request.service == 'refund':
        return PaymentStatus.NONE, None, ''
    rows = received(service_request, payments)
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
