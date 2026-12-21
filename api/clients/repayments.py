"""Repayments, and the figures shown on a client's page (2026-12-18).

Tourism Accounts records what a credit client paid back: the amount (in the
client's currency, at most what it owes now), the day it was paid, one proof
file and an optional note. The utilization goes down by the amount, so the
available balance goes up. A repayment cannot be changed or deleted; a mistake
is reversed with a reason, which puts the amount back. Both are in the client's
history, the audit log, and told to the client's stakeholders (notify.py).
"""
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit import log_audit
from audit.actions import AuditAction
from common.exceptions import Conflict

from . import notify
from .models import CreditClient, CreditClientChange, CreditClientRepayment

MAX_NOTE = 500
PROOF_IN_USE = 'This file is already the proof for something else. Upload the proof of this repayment.'


def can_record(user):
    """Tourism Accounts (who also pay out refunds)."""
    from service_requests import access

    return access.can_pay_out(user)


def _money(value):
    return f'{value:,.2f}'


def check(client, *, user, amount, paid_on):
    """What can be checked before the proof is uploaded (the form checks first)."""
    if not can_record(user):
        raise PermissionDenied('Only Tourism Accounts records repayments.')
    if paid_on > timezone.localdate():
        raise ValidationError({'paid_on': ['The day it was paid cannot be in the future.']})
    if amount > client.credit_utilization:
        raise ValidationError({'amount': [
            f'{client.name} owes {client.currency} {_money(client.credit_utilization)}. '
            'A repayment cannot be more than that.'
        ]})


def record(client, *, user, amount, paid_on, proof, note='', request=None):
    from service_requests.services import check_new_proof

    check(client, user=user, amount=amount, paid_on=paid_on)
    proof = check_new_proof(dict(proof), user, in_use_message=PROOF_IN_USE)
    with transaction.atomic():
        client = CreditClient.objects.select_for_update().get(pk=client.pk)
        before = client.credit_utilization
        if amount > before:
            raise ValidationError({'amount': [
                f'{client.name} owes {client.currency} {_money(before)}. A repayment cannot be more than that.'
            ]})
        client.credit_utilization = before - amount
        client.save(update_fields=['credit_utilization', 'updated_at'])
        entry = CreditClientRepayment.objects.create(
            client=client, amount=amount, currency=client.currency, paid_on=paid_on, note=note,
            proof_key=proof['object_key'], proof_name=proof['file_name'], proof_type=proof['content_type'],
            proof_size=proof['size'], recorded_by=user, utilization_before=before,
            utilization_after=client.credit_utilization,
        )
        CreditClientChange.objects.create(
            client=client, changed_by=user, source=CreditClientChange.Source.REPAYMENT,
            changes={'credit_utilization': [f'{before:.2f}', f'{client.credit_utilization:.2f}']},
            note=f'Repayment of {client.currency} {_money(amount)}, paid {paid_on:%d %b %Y}'[:255],
        )
        log_audit(
            action=AuditAction.CREDIT_CLIENT_REPAYMENT_RECORDED, request=request, actor_user=user,
            target_type='credit_client', target_id=client.id,
            metadata={
                'name': client.name, 'amount': f'{amount:.2f}', 'currency': client.currency,
                'paid_on': paid_on.isoformat(), 'repayment_id': str(entry.id),
                'utilization': {'before': f'{before:.2f}', 'after': f'{client.credit_utilization:.2f}'},
            },
        )
        notify.repayment(entry, user)
    return entry


def reverse(entry, *, user, reason, request=None):
    if not can_record(user):
        raise PermissionDenied('Only Tourism Accounts reverses repayments.')
    with transaction.atomic():
        entry = CreditClientRepayment.objects.select_for_update().select_related('client').get(pk=entry.pk)
        if entry.reversed_at:
            raise Conflict('This repayment has already been reversed.')
        client = CreditClient.objects.select_for_update().get(pk=entry.client_id)
        if client.currency != entry.currency:
            raise Conflict(
                f'The client is now in {client.currency}, not {entry.currency}. '
                'Correct its utilization by editing the client instead.'
            )
        before = client.credit_utilization
        client.credit_utilization = before + entry.amount
        client.save(update_fields=['credit_utilization', 'updated_at'])
        entry.reversed_at = timezone.now()
        entry.reversed_by = user
        entry.reversal_reason = reason
        entry.save(update_fields=['reversed_at', 'reversed_by', 'reversal_reason'])
        entry.client = client
        CreditClientChange.objects.create(
            client=client, changed_by=user, source=CreditClientChange.Source.REVERSAL,
            changes={'credit_utilization': [f'{before:.2f}', f'{client.credit_utilization:.2f}']},
            note=f'Repayment of {entry.currency} {_money(entry.amount)} reversed: {reason}'[:255],
        )
        log_audit(
            action=AuditAction.CREDIT_CLIENT_REPAYMENT_REVERSED, request=request, actor_user=user,
            target_type='credit_client', target_id=client.id,
            metadata={
                'name': client.name, 'amount': f'{entry.amount:.2f}', 'currency': entry.currency,
                'reason': reason, 'repayment_id': str(entry.id),
                'utilization': {'before': f'{before:.2f}', 'after': f'{client.credit_utilization:.2f}'},
            },
        )
        notify.repayment(entry, user, reversed_=True)
    return entry


# A client's figures ---------------------------------------------------------

def _requests(client, kind):
    from service_requests.models import Service, ServiceRequest

    field = 'cash_client' if kind == notify.CASH else 'client'
    return ServiceRequest.objects.filter(**{field: client}).exclude(service=Service.REFUND)


def summary(client, kind):
    """What has been done with the client, all time: its transactions (those
    that went through), what they sold for and earned, what is waiting for
    approval; for credit, what was charged to it, repaid and given back by
    credit notes; for cash, what was received and is still owed."""
    from service_requests import payments
    from service_requests.models import RefundDetails, ServiceRequest

    zero = Decimal('0')
    requests = _requests(client, kind)
    through = requests.filter(status__in=ServiceRequest.THROUGH_STATUSES)
    totals = through.aggregate(
        count=Count('id'), sold=Sum('selling_price'), revenue=Sum('revenue'),
        charged=Sum('requested_amount'), last=Max('created_at'),
    )
    data = {
        'transactions': totals['count'],
        'sold': f'{totals["sold"] or zero:.2f}',
        'revenue': f'{totals["revenue"] or zero:.2f}',
        'pending_approval': requests.filter(status=ServiceRequest.Status.PENDING_APPROVAL).count(),
        'cancelled_or_voided': requests.filter(status__in=[
            ServiceRequest.Status.CANCELLED, ServiceRequest.Status.VOIDED, ServiceRequest.Status.REJECTED,
        ]).count(),
        'last_transaction_at': totals['last'],
    }
    if kind == notify.CREDIT:
        repaid = client.repayments.filter(reversed_at__isnull=True).aggregate(count=Count('id'), total=Sum('amount'))
        # Credit notes the ED approved: what they took off the utilization (refunds.py).
        credit_notes = sum((
            details.request.foreign_selling_price if details.request.foreign_selling_price is not None
            else details.request.selling_price
            for details in RefundDetails.objects.filter(original__client=client, credit_restored=True)
            .select_related('request')
        ), zero)
        data.update({
            'currency': client.currency,
            'charged': f'{totals["charged"] or zero:.2f}',
            'repayments': repaid['count'],
            'repaid': f'{repaid["total"] or zero:.2f}',
            'credit_notes': f'{credit_notes:.2f}',
        })
    else:
        received = zero
        owed = zero
        unpaid = 0
        for item in through.filter(payment_type=ServiceRequest.PaymentType.CASH).prefetch_related('payments'):
            paid = list(item.payments.all())
            received += sum((naira for naira, _c, _t in payments.received(item, paid)), zero)
            if item.payment_status in (
                ServiceRequest.PaymentStatus.NOT_PAID, ServiceRequest.PaymentStatus.PARTIALLY_PAID,
            ):
                unpaid += 1
                owed += payments.owed_in_naira(item, paid)
        data.update({'received': f'{received:.2f}', 'owed': f'{owed:.2f}', 'unpaid_transactions': unpaid})
    return data


def transactions(client, kind, user):
    """The client's requests this user can see, newest first (refunds included)."""
    from service_requests import access
    from service_requests.models import ServiceRequest

    field = 'cash_client' if kind == notify.CASH else 'client'
    return (
        ServiceRequest.objects.filter(access.visible_condition(user), **{field: client})
        .select_related('submitted_by', 'ticket', 'visa', 'hotel', 'other_service', 'package', 'refund__original')
        .order_by('-created_at')
    )


def in_range(kind, start, end, submitted=False):
    """Filter for clients with anything in the days: added, changed, a
    transaction reviewed (`submitted`: a request submitted), or (credit) a
    repayment paid."""
    from datetime import datetime, time, timedelta

    first = timezone.make_aware(datetime.combine(start, time.min))
    last = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))
    condition = (
        Q(created_at__gte=first, created_at__lt=last)
        | Q(changes__created_at__gte=first, changes__created_at__lt=last)
        | (
            Q(service_requests__created_at__gte=first, service_requests__created_at__lt=last) if submitted
            else Q(service_requests__review_day__gte=start, service_requests__review_day__lte=end)
        )
    )
    if kind == notify.CREDIT:
        condition |= Q(repayments__paid_on__gte=start, repayments__paid_on__lte=end)
    return condition
