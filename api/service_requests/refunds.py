"""Refunds (team review of 2026-12-07, stage G).

A refund is its own request (RFD-), linked to one transaction that went
through. Partial refunds are allowed; the one money check is that all of a
transaction's live refunds together never exceed what the client paid (cash:
everything received; credit: what was charged). The booker types the rest
(vendor refund, cancellation and service charges) as they are.

- The refund is in the original's pricing currency (at its rate), with Naira
  shown. "What the client paid" is compared in that currency when the payments
  were made in it, otherwise in Naira (as the balance is, payments.py).
- Approval: one of the first approvers, then Internal Control recommends it to
  the ED or sends it back to the booker for changes (then it starts again at
  the first approval), then the ED. The first approver and the ED can reject.
  The ED neither sees nor hears of it until Internal Control recommends it.
- Once the ED approves it joins the day's review like any transaction. A
  credit note is taken off what the credit client owes at once; a transfer
  (any cash client, or a credit client who chooses it) is paid out once the
  head of Operations has reviewed it: Tourism Accounts is told then and marks
  it paid out, with the proof. The original shows "Partly refunded" or
  "Refunded".
"""

import re
from collections.abc import Mapping
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit.actions import AuditAction
from clients.models import CreditClient
from common.exceptions import Conflict

from . import access, payments, review
from .models import (
    ApprovalDecision, EvidenceFile, RefundDetails, RequestEvent, Service, ServiceRequest,
)
from .validation import (
    EvidenceSerializer, collect, converted, evidence_files_field, money, require_evidence, take_evidence_files,
)

Status = ServiceRequest.Status
Stage = ServiceRequest.ApprovalStage
Method = RefundDetails.Method
Payout = RefundDetails.PayoutStatus
NAIRA = 'NGN'
ACCOUNT_NUMBER = re.compile(r'^\d{10}$')
# The refund's own fields, in form order (for the history of a change).
FIELDS = (
    'payee_name', 'payment_purpose', 'vendor_refund', 'cancellation_charge', 'service_charge', 'reason',
    'client_approval', 'method', 'bank_name', 'account_number', 'account_name',
)


def label(amount, currency):
    """₦12,000.00 or USD 80.00."""
    return f'₦{amount:,.2f}' if currency in ('', NAIRA) else f'{currency} {amount:,.2f}'


# What can be refunded -------------------------------------------------------

def currency_of(original):
    """The refund's currency: the original's pricing currency, '' for Naira."""
    return original.pricing_currency or ''


def paid(original):
    """What the client paid, (amount, currency): in the pricing currency when it
    can be compared as typed, otherwise in Naira ('NGN')."""
    pricing = original.pricing_currency
    if original.payment_type == ServiceRequest.PaymentType.CREDIT:
        if pricing and original.foreign_selling_price is not None:
            return original.foreign_selling_price, pricing
        return original.selling_price, NAIRA
    rows = payments.received(original)
    _status, _due, currency = payments.balance(original)
    if pricing and currency == pricing:
        return sum((typed for _naira, _currency, typed in rows), Decimal('0')), pricing
    return sum((naira for naira, _currency, _typed in rows), Decimal('0')), NAIRA


def live_refunds(original, exclude=None):
    """The original's refunds that still count: not cancelled or rejected."""
    queryset = ServiceRequest.objects.filter(refund__original=original).exclude(status__in=ServiceRequest.CLOSED_STATUSES)
    if exclude is not None:
        queryset = queryset.exclude(pk=exclude.pk)
    return queryset


def _in(queryset, currency):
    """The refunds' total in `currency`: as typed in the pricing currency, or in Naira."""
    field = 'selling_price' if currency == NAIRA else 'foreign_selling_price'
    return queryset.aggregate(total=Sum(field))['total'] or Decimal('0')


def standing(original, exclude=None):
    """{paid, refunded, refundable, currency}: what the client paid, what live
    refunds already take, and what is left, all in the currency they are compared in."""
    amount, currency = paid(original)
    refunded = _in(live_refunds(original, exclude), currency)
    return {'paid': amount, 'refunded': refunded, 'refundable': max(amount - refunded, Decimal('0')), 'currency': currency}


def in_basis(typed, original, currency):
    """A refund amount typed in the refund's currency, in the currency it is compared in."""
    if currency == NAIRA and original.pricing_currency:
        return converted(typed, original.pricing_rate)
    return typed


def can_refund(user, original, *, involved=None):
    """Whether this user may start a refund of the transaction now."""
    return (
        original.service != Service.REFUND
        and original.status in ServiceRequest.THROUGH_STATUSES
        and access.can_submit(user, Service.REFUND, involved=involved)
        and standing(original)['refundable'] > 0
    )


def refusal(original, exclude=None):
    """Why the transaction cannot be refunded, or '' (`exclude`: a refund being changed)."""
    if original.service == Service.REFUND:
        return 'A refund cannot itself be refunded.'
    if original.status not in ServiceRequest.THROUGH_STATUSES:
        return f'{original.reference} is {original.get_status_display().lower()}: only a transaction that went through can be refunded.'
    figures = standing(original, exclude)
    if figures['paid'] <= 0:
        return f'Nothing has been paid on {original.reference}, so there is nothing to refund.'
    if figures['refundable'] <= 0:
        return f'Everything paid on {original.reference} is already refunded or being refunded.'
    return ''


def info(original, exclude=None):
    """What the refund form shows and prefills (`exclude`: the refund being
    changed after a send-back, whose own amount is then not counted)."""
    figures = standing(original, exclude)
    client = original.client
    return {
        'original': {
            'id': str(original.id), 'reference': original.reference, 'title': original.title,
            'service': original.service, 'service_label': original.get_service_display(),
            'payment_type': original.payment_type, 'client_name': original.client_name,
            'first_paid_on': timezone.localdate(original.created_at).isoformat(),
            'selling_price': f'{original.selling_price:.2f}',
            'foreign_selling_price': (
                f'{original.foreign_selling_price:.2f}' if original.foreign_selling_price is not None else None
            ),
            'pricing_currency': original.pricing_currency,
            'pricing_rate': f'{original.pricing_rate.normalize():f}' if original.pricing_rate is not None else None,
            'pnr': related_pnr(original),
        },
        'currency': currency_of(original),
        'compared_in': figures['currency'],
        'paid': f"{figures['paid']:.2f}",
        'refunded': f"{figures['refunded']:.2f}",
        'refundable': f"{figures['refundable']:.2f}",
        'refusal': refusal(original, exclude),
        # A credit client: what it owes now (a credit note comes off this).
        'client_owes': (
            {'amount': f'{client.credit_utilization:.2f}', 'currency': client.currency} if client is not None else None
        ),
    }


def related_pnr(original):
    if original.service == Service.TICKET:
        ticket = getattr(original, 'ticket', None)
        return ticket.pnr if ticket else ''
    if original.service == Service.PACKAGE:
        return ', '.join(original.pnr_claims.values_list('pnr', flat=True))
    return ''


# The form -------------------------------------------------------------------

class RefundSerializer(serializers.Serializer):
    """The refund form. Context: `user` (who must see the original) and, when
    it is changed after being sent back, `editing` (the refund)."""

    original_id = serializers.UUIDField()
    payee_name = serializers.CharField(max_length=200, trim_whitespace=True)
    payment_purpose = serializers.CharField(max_length=300, trim_whitespace=True)
    # Typed in the refund's currency (the original's pricing currency).
    amount = money()
    vendor_refund = money(required=False, allow_null=True)
    cancellation_charge = money(required=False, allow_null=True)
    service_charge = money(required=False, allow_null=True)
    reason = serializers.CharField(max_length=1000, trim_whitespace=True)
    client_approval = serializers.BooleanField()
    method = serializers.ChoiceField(choices=Method.choices, required=False, allow_blank=True)
    bank_name = serializers.CharField(max_length=100, required=False, allow_blank=True, trim_whitespace=True)
    account_number = serializers.CharField(max_length=20, required=False, allow_blank=True, trim_whitespace=True)
    account_name = serializers.CharField(max_length=200, required=False, allow_blank=True, trim_whitespace=True)
    # The supporting documents (images or PDFs, up to five), at least one.
    evidence = EvidenceSerializer(required=False, allow_null=True)
    evidence_files = evidence_files_field()
    check_only = serializers.BooleanField(required=False, default=False)
    client_token = serializers.UUIDField(required=False, allow_null=True)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            raise serializers.ValidationError({'non_field_errors': ['Send the form as an object.']})
        values, field_errors = collect(self, data)
        errors = {}
        if 'client_approval' in field_errors:
            field_errors['client_approval'] = ['Say whether the client approved this refund.']
        take_evidence_files(values, field_errors, data)
        require_evidence(values, field_errors, 'Attach the supporting document (an image or a PDF).')
        original = self.check_original(values, errors)
        if original is not None:
            self.check_amount(values, errors, field_errors, original)
            self.check_method(values, errors, original)
        for field, message in errors.items():
            field_errors.setdefault(field, [message])
        if field_errors:
            raise serializers.ValidationError(field_errors)
        return values

    def check_original(self, values, errors):
        editing = self.context.get('editing')
        original_id = values.get('original_id')
        if original_id is None:
            return None
        if editing is not None and original_id != editing.refund.original_id:
            errors['original_id'] = 'The transaction refunded cannot be changed. Cancel this refund and start another.'
            return None
        user = self.context['user']
        original = (
            ServiceRequest.objects.filter(access.visible_condition(user), pk=original_id)
            .select_related('client', 'ticket').first()
        )
        if original is None:
            errors['original_id'] = 'Choose the transaction to refund.'
            return None
        problem = refusal_for(original, editing)
        if problem:
            errors['original_id'] = problem
            return None
        values['original'] = original
        return original

    def check_amount(self, values, errors, field_errors, original):
        amount = values.get('amount')
        currency = currency_of(original)
        if amount is None:
            return
        if amount <= 0:
            errors['amount'] = 'The amount to refund must be more than 0.'
            return
        figures = standing(original, exclude=self.context.get('editing'))
        asked = in_basis(amount, original, figures['currency'])
        if asked > figures['refundable']:
            basis = figures['currency']
            already = (
                f" {label(figures['refunded'], basis)} is already refunded or being refunded, so at most "
                f"{label(figures['refundable'], basis)} can be."
                if figures['refunded'] else ''
            )
            shown = f' (in Naira: {label(asked, NAIRA)})' if basis == NAIRA and currency else ''
            errors['amount'] = (
                f"The refund{shown} is more than the client paid, {label(figures['paid'], basis)}.{already}"
            )
        # In Naira, at the original's rate; as typed when in another currency.
        values['currency'], values['rate'] = currency, original.pricing_rate if currency else None
        values['foreign_amount'] = amount if currency else None
        values['naira_amount'] = converted(amount, original.pricing_rate) if currency else amount

    def check_method(self, values, errors, original):
        """A credit client chooses a credit note or a transfer; cash is always
        transferred. A transfer needs the recipient's bank."""
        if original.payment_type == ServiceRequest.PaymentType.CASH:
            values['method'] = Method.TRANSFER
        elif not values.get('method'):
            errors['method'] = 'Choose how the money goes back: a credit note or a transfer.'
            return
        if values['method'] == Method.CREDIT_NOTE:
            values['bank_name'] = values['account_number'] = values['account_name'] = ''
            client = original.client
            amount = values.get('amount')
            if client is not None and amount is not None and 'amount' not in errors:
                problem = credit_note_problem(client, amount, original)
                if problem:
                    errors['amount'] = problem
            return
        if not values.get('bank_name'):
            errors['bank_name'] = 'Bank name is required for a transfer.'
        number = (values.get('account_number') or '').replace(' ', '')
        if not number:
            errors['account_number'] = 'Account number is required for a transfer.'
        elif not ACCOUNT_NUMBER.match(number):
            errors['account_number'] = 'Account number must be 10 digits.'
        values['account_number'] = number
        if not values.get('account_name'):
            errors['account_name'] = 'Account name is required for a transfer.'


def refusal_for(original, editing):
    """`refusal`, leaving out the refund being changed."""
    if editing is None:
        return refusal(original)
    if original.status not in ServiceRequest.THROUGH_STATUSES:
        return refusal(original)
    return ''


def credit_note_problem(client, amount, original):
    """A credit note comes off what the client owes: it cannot be more."""
    if client.currency != original.requested_currency:
        return (
            f"{original.reference} was charged in {original.requested_currency} but {client.name}'s currency is now "
            f'{client.currency}. Refund it by transfer, or put the currency back first.'
        )
    if amount > client.credit_utilization:
        return (
            f'{client.name} owes {label(client.credit_utilization, client.currency)}, less than this credit note. '
            'Refund it by transfer, or refund less as a credit note.'
        )
    return ''


# Saving ---------------------------------------------------------------------

def _locked(pk):
    return ServiceRequest.objects.select_for_update().get(pk=pk)


def _recheck(original, data, editing=None):
    """The cap and the credit note, again under the original's lock, so two
    refunds made at once cannot both take the same money."""
    if original.status not in ServiceRequest.THROUGH_STATUSES:
        raise Conflict(
            f'{original.reference} is now {original.get_status_display().lower()}: '
            'only a transaction that went through can be refunded.'
        )
    figures = standing(original, exclude=editing)
    asked = in_basis(data['amount'], original, figures['currency'])
    if asked > figures['refundable']:
        raise ValidationError({'amount': [
            f"At most {label(figures['refundable'], figures['currency'])} can now be refunded: "
            'another refund of this transaction was just made.'
        ]})
    if data['method'] == Method.CREDIT_NOTE and original.client_id:
        client = CreditClient.objects.select_for_update().get(pk=original.client_id)
        problem = credit_note_problem(client, data['amount'], original)
        if problem:
            raise ValidationError({'amount': [problem]})


def _request_fields(data):
    naira = data['naira_amount']
    return {
        'selling_price': naira, 'cost_price': naira, 'revenue': Decimal('0'),
        'pricing_currency': data['currency'], 'pricing_rate': data['rate'],
        'foreign_selling_price': data['foreign_amount'], 'foreign_cost_price': data['foreign_amount'],
        'foreign_revenue': Decimal('0') if data['foreign_amount'] is not None else None,
    }


MONEY_FIELDS = ('vendor_refund', 'cancellation_charge', 'service_charge')


def _detail_fields(data):
    """RefundDetails' own values: amounts may be empty, text is '' when not given."""
    fields = {field: data.get(field) for field in MONEY_FIELDS}
    fields['client_approval'] = data['client_approval']
    for field in FIELDS:
        if field not in fields:
            fields[field] = data.get(field) or ''
    return fields


def _title(original, naira):
    from .services import request_title

    return request_title(Service.REFUND, original.client_name, [original.reference], naira)


def create(data, *, user, request=None):
    from .services import EVIDENCE_IN_USE, _audit, _check_evidence, check_files, next_reference, notify, submitted_with_token

    if not access.can_submit(user, Service.REFUND):
        raise PermissionDenied('Only Tourism / Operations can make refund requests.')
    evidence, extras = check_files(data['evidence'], data.get('extra_evidence'), lambda item: _check_evidence(item, user))
    data['extra_evidence'] = extras
    try:
        return _create(data, evidence, user=user, request=request, next_reference=next_reference, notify=notify, audit=_audit)
    except IntegrityError:
        # The same form was sent twice at once (the first one won), or another
        # request took the same file at the same moment.
        earlier = submitted_with_token(user, data.get('client_token'))
        if earlier:
            return earlier
        if ServiceRequest.objects.filter(evidence_key=evidence['object_key']).exclude(
            status__in=ServiceRequest.CLOSED_STATUSES,
        ).exists():
            raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
        raise


def _create(data, evidence, *, user, request, next_reference, notify, audit):
    from .services import recheck_files, save_extra_files

    with transaction.atomic():
        recheck_files([evidence, *(data.get('extra_evidence') or [])], user=user)
        original = _locked(data['original'].pk)
        _recheck(original, data)
        refund = ServiceRequest(
            service=Service.REFUND,
            reference=next_reference(Service.REFUND),
            title=_title(original, data['naira_amount']),
            status=Status.PENDING_APPROVAL,
            approval_stage=Stage.FIRST,
            payment_type=original.payment_type,
            party_type=original.party_type,
            client_id=original.client_id,
            client_name=original.client_name,
            relationship_manager_id=original.relationship_manager_id,
            referrer_id=original.referrer_id,
            submitted_by=user,
            client_token=data.get('client_token'),
            evidence_key=evidence['object_key'], evidence_name=evidence['file_name'][:255],
            evidence_type=evidence['content_type'], evidence_size=evidence['size'],
            **_request_fields(data),
        )
        refund.save(force_insert=True)
        save_extra_files(refund, EvidenceFile.Kind.EVIDENCE, data.get('extra_evidence'))
        RefundDetails.objects.create(request=refund, original=original, **_detail_fields(data))
        RequestEvent.objects.create(
            request=refund, actor=user, action=RequestEvent.Action.SENT_FOR_APPROVAL,
            note=f'Refund of {original.reference}: a first approval, then Internal Control, then the ED.',
        )
        RequestEvent.objects.create(
            request=original, actor=user, action=RequestEvent.Action.REFUND_REQUESTED,
            note=f'{refund.reference}: {label(data["amount"], data["currency"])}.',
        )
        audit(refund, AuditAction.SERVICE_REQUEST_SUBMITTED, request, user, **_audit_extra(refund, original))
        notify(refund, 'refund_submitted', actor=user)
    return refund


def _audit_extra(refund, original):
    details = RefundDetails.objects.get(request=refund)
    return {
        'original_reference': original.reference, 'original_id': str(original.id),
        'refund_amount': f'{refund.selling_price:.2f}', 'refund_currency': refund.pricing_currency,
        'refund_foreign_amount': (
            f'{refund.foreign_selling_price:.2f}' if refund.foreign_selling_price is not None else None
        ),
        'method': details.method,
    }


def can_change(user, refund):
    """Its submitter, once Internal Control sent it back."""
    return refund.service == Service.REFUND and refund.status == Status.SENT_BACK and refund.submitted_by_id == user.pk


def resubmit(refund, data, *, user, request=None):
    """The booker's changes after Internal Control sent it back: checked again,
    then it starts over at the first approval."""
    from .services import (
        _audit, _check_evidence, changes_between, check_files, notify, recheck_files, save_extra_files, snapshot,
    )

    with transaction.atomic():
        refund = _locked(refund.pk)
        if refund.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who made this refund request can change it.')
        if not can_change(user, refund):
            raise Conflict('A refund can be changed only after Internal Control sends it back.')
        if data.get('client_token'):
            refund.change_token = data['client_token']
            refund.save(update_fields=['change_token'])
        details = RefundDetails.objects.get(request=refund)
        original = _locked(details.original_id)
        _recheck(original, data, editing=refund)
        before = snapshot(_fresh(refund))
        evidence, extras = check_files(
            data['evidence'], data.get('extra_evidence'), lambda item: _check_evidence(item, user, refund),
        )
        recheck_files([evidence, *(extras or [])], user=user, own=refund)
        save_extra_files(refund, EvidenceFile.Kind.EVIDENCE, extras)
        if evidence['object_key'] != refund.evidence_key:
            refund.evidence_key = evidence['object_key']
            refund.evidence_name = evidence['file_name'][:255]
            refund.evidence_type = evidence['content_type']
            refund.evidence_size = evidence['size']
        for field, value in _request_fields(data).items():
            setattr(refund, field, value)
        refund.title = _title(original, data['naira_amount'])
        refund.status = Status.PENDING_APPROVAL
        refund.approval_stage = Stage.FIRST
        refund.closed_reason = ''
        refund.save()
        for field, value in _detail_fields(data).items():
            setattr(details, field, value)
        details.save()
        changes = changes_between(before, snapshot(_fresh(refund)))
        RequestEvent.objects.create(request=refund, actor=user, action=RequestEvent.Action.RESUBMITTED, changes=changes)
        RequestEvent.objects.create(
            request=refund, actor=user, action=RequestEvent.Action.SENT_FOR_APPROVAL,
            note='Changed after Internal Control sent it back: it starts again at the first approval.',
        )
        _audit(refund, AuditAction.SERVICE_REQUEST_RESUBMITTED, request, user, changes=changes,
               **_audit_extra(refund, original))
        notify(refund, 'refund_resubmitted', actor=user)
        return refund


def _fresh(refund):
    return ServiceRequest.objects.select_related('relationship_manager', 'referrer', 'refund').get(pk=refund.pk)


# Internal Control -----------------------------------------------------------

def can_recommend(user, refund, *, involved=None):
    return (
        refund.service == Service.REFUND
        and refund.status == Status.PENDING_APPROVAL
        and refund.approval_stage == Stage.RECOMMEND
        and refund.submitted_by_id != user.pk
        and access.can_recommend(user, involved=involved)
    )


def _ic_refusal(refund, user):
    if not access.can_recommend(user):
        return 'Only Internal Control recommends refunds or sends them back.'
    if refund.submitted_by_id == user.pk:
        return 'You cannot recommend or send back your own refund.'
    return ''


def recommend(refund, *, user, note, request=None):
    """Internal Control's check: recommended to the ED, with its comment."""
    from .services import _audit, notify

    with transaction.atomic():
        refund = _locked(refund.pk)
        problem = _ic_refusal(refund, user)
        if problem:
            raise PermissionDenied(problem)
        if not can_recommend(user, refund):
            raise Conflict('This refund is not waiting for Internal Control.')
        ApprovalDecision.objects.create(
            request=refund, stage=Stage.RECOMMEND, decision=ApprovalDecision.Decision.APPROVED,
            decided_by=user, reason=note,
        )
        refund.approval_stage = Stage.FINAL
        refund.save(update_fields=['approval_stage', 'updated_at'])
        RequestEvent.objects.create(request=refund, actor=user, action=RequestEvent.Action.RECOMMENDED, note=note)
        _audit(refund, AuditAction.SERVICE_REQUEST_REFUND_RECOMMENDED, request, user, note=note)
        notify(refund, 'refund_recommended', actor=user, note=note)
        return refund


def send_back(refund, *, user, reason, request=None):
    """Internal Control sends it back to the booker for changes."""
    from .services import _audit, notify

    with transaction.atomic():
        refund = _locked(refund.pk)
        problem = _ic_refusal(refund, user)
        if problem:
            raise PermissionDenied(problem)
        if not can_recommend(user, refund):
            raise Conflict('This refund is not waiting for Internal Control.')
        ApprovalDecision.objects.create(
            request=refund, stage=Stage.RECOMMEND, decision=ApprovalDecision.Decision.SENT_BACK,
            decided_by=user, reason=reason,
        )
        refund.status = Status.SENT_BACK
        refund.approval_stage = Stage.NONE
        refund.closed_reason = reason
        refund.save(update_fields=['status', 'approval_stage', 'closed_reason', 'updated_at'])
        RequestEvent.objects.create(request=refund, actor=user, action=RequestEvent.Action.SENT_BACK, note=reason)
        _audit(refund, AuditAction.SERVICE_REQUEST_REFUND_SENT_BACK, request, user, reason=reason)
        notify(refund, 'refund_sent_back', actor=user, note=reason)
        return refund


# The ED's approval and the money going back -----------------------------------

def approved(refund, user):
    """Called by services.approve as the ED approves (inside its transaction):
    a credit note comes off what the client owes; a transfer awaits Tourism
    Accounts. Returns the utilization move for the audit log, or None."""
    from .services import _move_utilization

    details = RefundDetails.objects.select_for_update().get(request=refund)
    original = _locked(details.original_id)
    # The original may have changed since the refund was made (audit 2026-12-09 H-1, M-1).
    if original.status not in ServiceRequest.THROUGH_STATUSES:
        raise Conflict(
            f'{original.reference} is now {original.get_status_display().lower()}, so it cannot be refunded. '
            'Reject this refund.'
        )
    typed_amount = refund.foreign_selling_price if refund.foreign_selling_price is not None else refund.selling_price
    figures = standing(original, exclude=refund)
    if in_basis(typed_amount, original, figures['currency']) > figures['refundable']:
        raise Conflict(
            f"At most {label(figures['refundable'], figures['currency'])} of {original.reference} can now be refunded "
            '(it was changed or refunded since). Reject this refund and make it again.'
        )
    moved = None
    if details.method == Method.CREDIT_NOTE:
        client = CreditClient.objects.select_for_update().get(pk=original.client_id)
        typed = refund.foreign_selling_price if refund.foreign_selling_price is not None else refund.selling_price
        problem = credit_note_problem(client, typed, original)
        if problem:
            raise Conflict(problem + ' Reject this refund and make it again.')
        moved = _move_utilization(
            client.pk, -typed, currency=client.currency, user=user,
            note=f'{refund.reference}: credit note for {original.reference}',
        )
        details.credit_restored = True
    else:
        details.payout_status = Payout.AWAITING
    details.save(update_fields=['credit_restored', 'payout_status'])
    refresh_original(original, newly_approved=refund, user=user)
    return moved


def refresh_original(original, newly_approved=None, user=None):
    """The original's refund status, from its approved refunds against what was
    paid. A change is an event and an audit entry (audit 2026-12-09 I-5)."""
    from .services import _audit

    before = original.refund_status
    amount, currency = paid(original)
    done = ServiceRequest.objects.filter(refund__original=original, status__in=ServiceRequest.THROUGH_STATUSES)
    if newly_approved is not None:
        done = done | ServiceRequest.objects.filter(pk=newly_approved.pk)
    total = _in(done.distinct(), currency)
    status = ServiceRequest.RefundStatus.NONE
    if total > 0:
        status = ServiceRequest.RefundStatus.REFUNDED if total >= amount else ServiceRequest.RefundStatus.PARTLY_REFUNDED
    if original.refund_status != status:
        original.refund_status = status
        original.save(update_fields=['refund_status', 'updated_at'])
        _audit(
            original, AuditAction.SERVICE_REQUEST_REFUND_STATUS_CHANGED, None, user,
            refund_status_before=before, refund_status=status,
            refund_reference=newly_approved.reference if newly_approved is not None else None,
        )
    if newly_approved is not None:
        RequestEvent.objects.create(
            request=original, actor=None, action=RequestEvent.Action.REFUND_APPROVED,
            note=f'{newly_approved.reference} approved. {original.get_refund_status_display()}.',
        )


def can_pay_out(user, refund, *, involved=None):
    """Tourism Accounts pays an approved transfer out once the head of Operations has reviewed it."""
    details = getattr(refund, 'refund', None) if refund.service == Service.REFUND else None
    return (
        details is not None
        and refund.status in ServiceRequest.THROUGH_STATUSES
        and refund.review_status == ServiceRequest.ReviewStatus.REVIEWED
        and details.payout_status == Payout.AWAITING
        and access.can_pay_out(user, involved=involved)
    )


class PayoutSerializer(serializers.Serializer):
    """The proof of the transfer: `evidence`, or up to five `evidence_files`."""

    evidence = EvidenceSerializer(required=False, allow_null=True)
    evidence_files = evidence_files_field()
    check_only = serializers.BooleanField(required=False, default=False)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            raise serializers.ValidationError({'non_field_errors': ['Send the proof as an object.']})
        values, field_errors = collect(self, data)
        take_evidence_files(values, field_errors, data)
        require_evidence(values, field_errors, 'Attach the proof of the transfer (an image or a PDF).')
        if field_errors:
            raise serializers.ValidationError(field_errors)
        return values


def pay_out(refund, evidence, *, user, request=None, extras=None):
    """Tourism Accounts marks a transfer paid out, with the proof (up to five files)."""
    from .services import _audit, check_files, check_new_proof, file_names, notify, recheck_files, save_extra_files

    if not access.can_pay_out(user):
        raise PermissionDenied('Only Tourism Accounts marks refunds paid out.')
    evidence, extras = check_files(
        evidence, extras or [], lambda item: check_new_proof(item, user, 'This file is already the proof for something else.'),
    )
    key = evidence['object_key']
    with transaction.atomic():
        refund = _locked(refund.pk)
        details = RefundDetails.objects.select_for_update().get(request=refund)
        refund.refund = details
        if not can_pay_out(user, refund):
            raise Conflict('This refund is not waiting to be paid out.')
        recheck_files([evidence, *extras], message='This file is already the proof for something else.')
        details.payout_status = Payout.PAID_OUT
        details.paid_out_at = timezone.now()
        details.paid_out_by = user
        details.payout_key = key
        details.payout_name = evidence['file_name'][:255]
        details.payout_type = evidence['content_type']
        details.payout_size = evidence['size']
        try:
            with transaction.atomic():
                details.save()
        except IntegrityError:
            raise ValidationError({'evidence': ['This file is already the proof for something else.']})
        save_extra_files(refund, EvidenceFile.Kind.PAYOUT, extras)
        RequestEvent.objects.create(
            request=refund, actor=user, action=RequestEvent.Action.PAID_OUT,
            note=f'{label(refund.foreign_selling_price or refund.selling_price, refund.pricing_currency)} transferred '
                 f'to {details.account_name}, {details.bank_name} {details.account_number}.',
        )
        _audit(refund, AuditAction.SERVICE_REQUEST_REFUND_PAID_OUT, request, user, proof=file_names(details.payout_name, refund.extra_files.filter(kind=EvidenceFile.Kind.PAYOUT)))
        notify(refund, 'refund_paid_out', actor=user)
        return refund


# Notices --------------------------------------------------------------------

def recipients(refund, event):
    """Who hears of a refund's events. The ED and the stakeholders (who include
    the ED) hear nothing until Internal Control has recommended it."""
    from .models import Audience

    def people(*purposes):
        return set(access.users_for(Service.REFUND, *purposes))

    submitter = {refund.submitted_by}
    first = people(Audience.Purpose.FIRST_APPROVAL)
    control = people(Audience.Purpose.RECOMMEND)
    final = people(Audience.Purpose.FINAL_APPROVAL)
    stakeholders = people(Audience.Purpose.NOTIFY)
    decisions = {(decision.stage, decision.decision) for decision in refund.decisions.all()}
    reached_control = (
        refund.approval_stage in (Stage.RECOMMEND, Stage.FINAL) or (Stage.FIRST, 'approved') in decisions
    )
    recommended = (Stage.RECOMMEND, 'approved') in decisions

    if event in ('refund_submitted', 'refund_resubmitted'):
        chosen = first | (control if event == 'refund_resubmitted' else set())
    elif event == 'refund_first_approved':
        chosen = control | submitter
    elif event == 'refund_recommended':
        chosen = final | submitter
    elif event == 'refund_sent_back':
        chosen = submitter
    elif event == 'refund_to_pay':
        chosen = set(review.accounts())
    elif event in ('approved', 'refund_paid_out'):
        chosen = submitter | first | control | final | stakeholders
    else:  # rejected or cancelled: everyone it had reached
        chosen = submitter | first | (control if reached_control else set())
        if recommended:
            chosen |= final | stakeholders
    return [person for person in chosen if person.is_active]


def messages(refund, actor_name, note):
    details = getattr(refund, 'refund', None)
    original = details.original.reference if details else ''
    amount = label(refund.foreign_selling_price if refund.foreign_selling_price is not None else refund.selling_price,
                   refund.pricing_currency)
    return {
        'refund_submitted': f'{actor_name} asks to refund {amount} of {original} ({refund.reference}). It needs your approval.',
        'refund_resubmitted': (
            f'{actor_name} changed refund {refund.reference} of {original} after Internal Control sent it back. '
            'It needs the first approval again.'
        ),
        'refund_first_approved': (
            f'{actor_name} gave the first approval to refund {refund.reference} ({amount} of {original}). '
            'Internal Control: check it, then recommend it to the ED or send it back.'
        ),
        'refund_recommended': (
            f'Internal Control ({actor_name}) recommends refund {refund.reference} ({amount} of {original}): {note}. '
            'It needs the final approval.'
        ),
        'refund_sent_back': f'{actor_name} (Internal Control) sent refund {refund.reference} back for changes: {note}',
        'refund_to_pay': (
            f'Refund {refund.reference} ({amount} of {original}) is approved and reviewed, for a transfer to '
            f'{details.account_name if details else ""}. Pay it out and attach the proof.'
        ),
        'refund_paid_out': f'{actor_name} paid out refund {refund.reference} ({amount} of {original}).',
    }
