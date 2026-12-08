"""What happens to a service request, and who is told.

Every step runs in a transaction. A credit client's row is locked while its
balance is read and changed, so two requests cannot both spend the same
balance.
"""

import logging
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit import log_audit
from audit.actions import AuditAction
from clients.models import CreditClient, CreditClientChange
from common.exceptions import Conflict
from common.uploads import checked_upload
from common.users import display_name
from emails.services.base_email_service import BaseEmailService
from notifications.services import create_notification

from . import access, payments, refunds, review
from .models import (
    SERVICE_CODES,
    PackageComponent,
    PackageDetails,
    PnrClaim,
    HotelDetails,
    OtherServiceDetails,
    RefundDetails,
    VisaDetails,
    ApprovalDecision,
    Audience,
    ReferenceCounter,
    RequestEvent,
    RequestPayment,
    ReviewDay,
    Service,
    ServiceRequest,
    TicketDetails,
)
from .validation import COMPONENT_DETAIL_FIELDS, EVIDENCE_MAX_BYTES, EVIDENCE_TYPES

logger = logging.getLogger(__name__)
Status = ServiceRequest.Status


# Titles and references -----------------------------------------------------

def format_amount(amount):
    """₦149,300 for whole amounts, ₦149,300.50 otherwise."""
    if amount == amount.to_integral_value():
        return f'₦{int(amount):,}'
    return f'₦{amount:,.2f}'


def request_title(service, client_name, passengers, amount):
    """[TICKET] Client: [AFRIWINGS_STELLA CHIZENA ENOCK +1 | Amount: ₦149,300]"""
    label = SERVICE_CODES[service][1]
    passenger = passengers[0] if passengers else ''
    if len(passengers) > 1:
        passenger = f'{passenger} +{len(passengers) - 1}'
    party = f'{client_name}_{passenger}' if passenger else client_name
    return f'[{label}] Client: [{party} | Amount: {format_amount(amount)}]'


def next_reference(service):
    """TKT-2026-00042. Must run inside a transaction (the counter row is locked)."""
    year = timezone.localdate().year
    counter, _created = ReferenceCounter.objects.select_for_update().get_or_create(service=service, year=year)
    counter.last += 1
    counter.save(update_fields=['last'])
    return f'{SERVICE_CODES[service][0]}-{year}-{counter.last:05d}'


# Credit balance ------------------------------------------------------------

def charged_amount(client, data):
    """What a credit request takes from its client's balance: the selling price
    as typed, which is in the client's currency (validation fixes the pricing
    currency to it)."""
    return data['foreign_selling_price'] if client.currency != 'NGN' else data['selling_price']


def _move_utilization(client_id, amount, *, currency, user, note):
    """Add `amount` (negative to give back) to a locked client's utilization,
    and return the move ({before, after, currency}) for the audit log.

    `amount` is in `currency`, the client's currency when the request was
    submitted; it is refused if the client's currency is no longer that.
    Utilization cannot go below 0: if a give-back is more than the client's
    utilization (it was set lower by an edit or import since), it stops at 0
    and the history says by how much it fell short.
    """
    client = CreditClient.objects.select_for_update().get(pk=client_id)
    if client.currency != currency:
        raise Conflict(
            f"This request is in {currency} but the client's currency is now {client.currency}. "
            "Its credit cannot be moved until the client's currency is put back."
        )
    before = client.credit_utilization
    after = before + amount
    if after < 0:
        note = f'{note}: gave back {-amount:.2f} but utilization was only {before:.2f}, so it was set to 0.00'
        after = Decimal('0')
    client.credit_utilization = after
    client.updated_by = user
    client.save(update_fields=['credit_utilization', 'updated_by', 'updated_at'])
    CreditClientChange.objects.create(
        client=client, changed_by=user, source=CreditClientChange.Source.REQUEST, note=note[:255],
        changes={'credit_utilization': [f'{before:.2f}', f'{client.credit_utilization:.2f}']},
    )
    # For the audit entry of the action that moved it.
    return {'before': f'{before:.2f}', 'after': f'{client.credit_utilization:.2f}', 'currency': client.currency}


# Evidence ------------------------------------------------------------------

def evidence_prefix(user):
    prefix = getattr(settings, 'SERVICE_REQUEST_EVIDENCE_S3_PREFIX', 'service-request-evidence').strip('/')
    return f'{prefix or "service-request-evidence"}/{user.pk}/'


EVIDENCE_IN_USE = 'This file is already the evidence for another request.'


def _check_evidence(evidence, user):
    """The uploaded proof of payment: this user's, unused (except on their own
    cancelled or rejected requests, which "new request from this one" reuses),
    and an image or PDF of at most 5 MB."""
    key = evidence['object_key']
    if not key or not key.startswith(evidence_prefix(user)):
        raise ValidationError({'evidence': ['This file was not uploaded by you. Upload the payment evidence again.']})
    used = ServiceRequest.objects.filter(evidence_key=key)
    if used.exclude(status__in=ServiceRequest.CLOSED_STATUSES, submitted_by=user).exists():
        raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
    source = used.first()
    if source is None:
        evidence['size'], evidence['content_type'] = checked_upload(
            key, field='evidence', claimed_size=evidence['size'], claimed_type=evidence['content_type'],
            max_size=EVIDENCE_MAX_BYTES, allowed_types=EVIDENCE_TYPES,
        )
    else:
        # The file of the user's own closed request, already checked when that one
        # was saved: keep what was recorded then, not what the form says now.
        evidence['size'], evidence['content_type'] = source.evidence_size, source.evidence_type
    return evidence


# Creating ------------------------------------------------------------------

def _save_details(service, service_request, data):
    """Each service's own fields, exactly as its approval template has them."""
    if service == Service.TICKET:
        TicketDetails.objects.create(
            request=service_request,
            passengers=data['passengers'],
            airline=data['airline'],
            pnr=data['pnr'],
            active_pnr=data['pnr'],
            departure_date=data['departure_date'],
            return_date=data.get('return_date'),
            route=data['route'],
            vendor=data['vendor'],
            published_fare=data.get('published_fare'),
            net_commission=data.get('net_commission'),
            commission_given=data.get('commission_given'),
            balance_commission=data.get('balance_commission'),
            **{field: data.get(field) for field in DISCOUNT_CURRENCY_FIELDS},
        )
        PnrClaim.objects.create(pnr=data['pnr'], request=service_request)
    elif service == Service.VISA:
        VisaDetails.objects.create(
            request=service_request, applicants=data['applicants'], country=data['country'],
            visa_type=data['visa_type'], vendor=data['vendor'],
        )
    elif service == Service.HOTEL:
        HotelDetails.objects.create(
            request=service_request, guests=data['guests'], check_in=data['check_in'], check_out=data['check_out'],
            hotel_name=data['hotel_name'], location=data['location'], room_type=data.get('room_type', ''),
            vendor=data['vendor'],
        )
    elif service == Service.OTHER:
        OtherServiceDetails.objects.create(
            request=service_request, service_type=data['service_type'], provider=data['provider'],
            service_date=data['service_date'], duration=data['duration'], vendor=data['vendor'],
        )
    elif service == Service.PACKAGE:
        PackageDetails.objects.create(
            request=service_request, travellers=data['travellers'], travel_start=data['travel_start'],
            travel_end=data.get('travel_end'), package_name=data['package_name'], primary_vendor=data['primary_vendor'],
        )
        for position, (kind, values) in enumerate(data['components']):
            details = {name: _json(values.get(name)) for name in COMPONENT_DETAIL_FIELDS[kind]}
            if kind == 'ticket':
                details['balance_commission'] = _json(values.get('balance_commission'))
                for field in DISCOUNT_CURRENCY_FIELDS:
                    details[field] = _json(values.get(field))
                details['discount_rate'] = _rate(values.get('discount_rate'))
            PackageComponent.objects.create(
                request=service_request, position=position, kind=kind, details=details,
                selling_price=values['selling_price'], cost_price=values['cost_price'],
                foreign_selling_price=values.get('foreign_selling_price'),
                foreign_cost_price=values.get('foreign_cost_price'),
            )
            if kind == 'ticket':
                PnrClaim.objects.create(pnr=values['pnr'], request=service_request)


# A ticket discount in another currency: its currency, rate and amounts as typed.
DISCOUNT_CURRENCY_FIELDS = (
    'discount_currency', 'discount_rate', 'foreign_published_fare', 'foreign_net_commission',
    'foreign_commission_given', 'foreign_balance_commission',
)
# The request's pricing and payment in another currency.
REQUEST_CURRENCY_FIELDS = (
    'pricing_currency', 'pricing_rate', 'foreign_selling_price', 'foreign_cost_price', 'foreign_revenue',
    'payment_currency', 'payment_rate', 'foreign_amount_paid',
)


def _rate(value):
    """An exchange rate as stored in a component's details: text, without trailing zeros."""
    return None if value is None else f'{value.normalize():f}'


def _json(value):
    """A component detail as stored: dates as YYYY-MM-DD, amounts as text with 2 decimals."""
    if value is None:
        return None
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, Decimal):
        return f'{value:.2f}'
    return value


def create_ticket(data, *, user, request=None):
    return create_request(Service.TICKET, data, user=user, request=request, names=data['passengers'])


def create_request(service, data, *, user, names, request=None):
    """Save a checked request of any service: its credit check, details, history, audit and notices."""
    if not access.can_submit(user, service):
        raise PermissionDenied(f'Only Tourism / Operations can submit {Service(service).label.lower()} requests.')
    evidence = _check_evidence(data['evidence'], user) if data.get('evidence') else None

    source = None
    if data.get('created_from'):
        source = ServiceRequest.objects.filter(
            pk=data['created_from'], submitted_by=user, status__in=ServiceRequest.CLOSED_STATUSES,
        ).first()

    try:
        with transaction.atomic():
            fields = dict(
                service=service,
                reference=next_reference(service),
                title=request_title(service, data['client_name'], names, data['selling_price']),
                payment_type=data['payment_type'],
                party_type=data['party_type'],
                client_name=data['client_name'],
                selling_price=data['selling_price'],
                cost_price=data['cost_price'],
                revenue=data['revenue'],
                amount_paid=data.get('amount_paid'),
                part_payment_reason=data.get('part_payment_reason') or '',
                **{field: data.get(field) for field in REQUEST_CURRENCY_FIELDS},
                relationship_manager_id=_pk(data.get('relationship_manager')),
                referrer_id=_pk(data.get('referrer')),
                submitted_by=user,
                created_from=source,
                client_token=data.get('client_token'),
                status=Status.SUBMITTED,
            )
            if evidence:
                fields.update(
                    evidence_key=evidence['object_key'], evidence_name=evidence['file_name'][:255],
                    evidence_type=evidence['content_type'], evidence_size=evidence['size'],
                )

            client = None
            if data['payment_type'] == ServiceRequest.PaymentType.CREDIT:
                # Lock the client so its balance cannot change until this request is saved.
                client = CreditClient.objects.select_for_update().get(pk=data['client'].pk)
                # The request was checked against the client as it was read then;
                # refuse if it was deactivated or its currency changed since.
                if client.status != CreditClient.Status.ACTIVE:
                    raise Conflict('This client was set to inactive while the request was being submitted.')
                if client.currency != data['client'].currency:
                    raise Conflict(
                        "This client's currency changed while the request was being submitted. "
                        'Check the request again.'
                    )
                requested = charged_amount(client, data)
                fields.update(
                    client=client, requested_amount=requested, requested_currency=client.currency,
                    credit_limit_at_submit=client.credit_limit, utilization_at_submit=client.credit_utilization,
                    # A copy: later changes to the client's people do not change this request.
                    relationship_manager_id=client.relationship_manager_id, referrer_id=client.referrer_id,
                )
                if client.available_balance - requested < 0:
                    fields.update(status=Status.PENDING_APPROVAL, approval_stage=ServiceRequest.ApprovalStage.FIRST)

            if data.get('part_paid'):
                # Cash received below the selling price: a first approval, then the ED's (stage F).
                fields.update(status=Status.PENDING_APPROVAL, approval_stage=ServiceRequest.ApprovalStage.FIRST)
            if fields['status'] == Status.SUBMITTED:
                fields.update(review_status=ServiceRequest.ReviewStatus.AWAITING, review_day=review.today())
            service_request = ServiceRequest(**fields)
            payments.refresh_balance(service_request, save=False)
            service_request.save(force_insert=True)
            _save_details(service, service_request, data)
            moved = None
            if client and service_request.status == Status.SUBMITTED:
                moved = _move_utilization(
                    client.pk, service_request.requested_amount, currency=client.currency, user=user,
                    note=f'{service_request.reference} submitted',
                )
                service_request.utilization_applied = True
                service_request.save(update_fields=['utilization_applied'])

            pending = service_request.status == Status.PENDING_APPROVAL
            RequestEvent.objects.create(
                request=service_request, actor=user,
                action=RequestEvent.Action.SENT_FOR_APPROVAL if pending else RequestEvent.Action.SUBMITTED,
                note=_approval_note(service_request) if pending else '',
            )
            _audit(service_request, AuditAction.SERVICE_REQUEST_SUBMITTED, request, user, utilization=moved)
            notify(service_request, 'approval_needed' if pending else 'submitted', actor=user)
    except IntegrityError:
        # The same form was submitted twice at once: the first one won.
        earlier = submitted_with_token(user, data.get('client_token'))
        if earlier:
            return earlier
        # Another request took the same evidence file at the same moment.
        if evidence and ServiceRequest.objects.filter(evidence_key=evidence['object_key']).exclude(
            status__in=ServiceRequest.CLOSED_STATUSES,
        ).exists():
            raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
        # Another request took one of the PNRs while this one was being saved.
        taken = _pnr_errors(service, data)
        if taken:
            raise ValidationError(taken)
        raise
    return service_request


def submitted_with_token(user, token):
    """The request this user already submitted from the same form, if any.

    The form sends one token for all its attempts, so a retry after a lost
    response finds the request it already made instead of making (and
    charging) another.
    """
    if not token:
        return None
    return ServiceRequest.objects.filter(submitted_by=user, client_token=token).first()


def check_pnr_free(pnr, *, editing=None):
    """`editing`: the request being changed, whose own PNR does not count."""
    if PnrClaim.objects.filter(pnr=pnr).exclude(request=editing).exists():
        raise ValidationError({'pnr': ['Another request already uses this PNR.']})


# Approvals -----------------------------------------------------------------

def _locked(service_request):
    return ServiceRequest.objects.select_for_update().get(pk=service_request.pk)


def can_decide(user, service_request):
    """Whether this user may approve or reject the request at its current stage."""
    if service_request.status != Status.PENDING_APPROVAL or service_request.submitted_by_id == user.pk:
        return False
    return access.can_approve(user, service_request.approval_stage, service_request.service)


def approve(service_request, *, user, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if not can_decide(user, service_request):
            raise PermissionDenied(_decide_refusal(service_request, user))
        stage = service_request.approval_stage
        ApprovalDecision.objects.create(
            request=service_request, stage=stage, decision=ApprovalDecision.Decision.APPROVED, decided_by=user,
        )
        is_refund = service_request.service == Service.REFUND
        if stage == ServiceRequest.ApprovalStage.FIRST:
            # A refund goes to Internal Control next, then to the ED (stage G).
            service_request.approval_stage = (
                ServiceRequest.ApprovalStage.RECOMMEND if is_refund else ServiceRequest.ApprovalStage.FINAL
            )
            service_request.save(update_fields=['approval_stage', 'updated_at'])
            RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.FIRST_APPROVED)
            _audit(service_request, AuditAction.SERVICE_REQUEST_APPROVED, request, user, stage='first')
            notify(service_request, 'refund_first_approved' if is_refund else 'first_approved', actor=user)
            return service_request

        service_request.status = Status.APPROVED
        service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
        moved = None
        if is_refund:
            # A credit note comes off what the client owes; a transfer awaits Accounts.
            moved = refunds.approved(service_request, user)
        elif service_request.client_id and not service_request.utilization_applied:
            moved = _move_utilization(
                service_request.client_id, service_request.requested_amount,
                currency=service_request.requested_currency, user=user,
                note=f'{service_request.reference} approved',
            )
            service_request.utilization_applied = True
        # It went through: a transaction of the day it was approved (or of its own day, after a change).
        in_review = review.enter_review(service_request)
        service_request.save(update_fields=['status', 'approval_stage', 'utilization_applied', 'updated_at', *in_review])
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.APPROVED)
        _audit(service_request, AuditAction.SERVICE_REQUEST_APPROVED, request, user, stage='final', utilization=moved)
        notify(service_request, 'approved', actor=user)
        if is_refund and service_request.refund.method == RefundDetails.Method.TRANSFER:
            notify(service_request, 'refund_to_pay', actor=user)
        return service_request


def reject(service_request, *, user, reason, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if not can_decide(user, service_request):
            raise PermissionDenied(_decide_refusal(service_request, user))
        ApprovalDecision.objects.create(
            request=service_request, stage=service_request.approval_stage,
            decision=ApprovalDecision.Decision.REJECTED, decided_by=user, reason=reason,
        )
        service_request.status = Status.REJECTED
        service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
        service_request.closed_reason = reason
        service_request.save(update_fields=['status', 'approval_stage', 'closed_reason', 'updated_at'])
        _free_pnr(service_request)
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.REJECTED, note=reason)
        _audit(service_request, AuditAction.SERVICE_REQUEST_REJECTED, request, user)
        notify(service_request, 'rejected', actor=user)
        return service_request


def _decide_refusal(service_request, user):
    if service_request.status != Status.PENDING_APPROVAL:
        return 'This request is not waiting for approval.'
    if service_request.submitted_by_id == user.pk:
        return 'You cannot approve or reject your own request.'
    if service_request.approval_stage == ServiceRequest.ApprovalStage.FINAL:
        return 'This request is waiting for the final approval, which only the ED gives.'
    if service_request.approval_stage == ServiceRequest.ApprovalStage.RECOMMEND:
        return 'This refund is waiting for Internal Control to recommend it or send it back.'
    return 'You are not one of the first-stage approvers.'


# The submitter's actions ---------------------------------------------------

def can_cancel(user, service_request):
    """The submitter, while it is open, not reviewed and its day not closed. A
    refund only until the ED approves it (its money may already have moved)."""
    if service_request.service == Service.REFUND and service_request.status in ServiceRequest.THROUGH_STATUSES:
        return False
    return (
        service_request.submitted_by_id == user.pk
        and service_request.status in ServiceRequest.OPEN_STATUSES
        and service_request.review_status != ServiceRequest.ReviewStatus.REVIEWED
        and not review.is_closed(service_request.review_day)
    )


def can_resubmit(user, service_request):
    """The submitter, after the reviewer asked for changes, or once granted an
    edit after review (stage E; its day closed or not)."""
    if service_request.service == Service.REFUND:
        return refunds.can_change(user, service_request)
    if service_request.submitted_by_id != user.pk or service_request.status not in ServiceRequest.THROUGH_STATUSES:
        return False
    if service_request.edit_status == ServiceRequest.EditStatus.GRANTED:
        return service_request.edit_kind == ServiceRequest.EditKind.EDIT
    return (
        service_request.review_status == ServiceRequest.ReviewStatus.CHANGES_REQUESTED
        and not review.locked_by_close(service_request)
    )


def cancel(service_request, *, user, reason, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this request can cancel it.')
        if service_request.status not in ServiceRequest.OPEN_STATUSES:
            raise Conflict(f'This request is {service_request.get_status_display().lower()} and cannot be cancelled.')
        if service_request.service == Service.REFUND and service_request.status in ServiceRequest.THROUGH_STATUSES:
            raise Conflict('This refund has been approved, so it can no longer be cancelled.')
        review.refuse_if_day_closed(service_request)
        if service_request.review_status == ServiceRequest.ReviewStatus.REVIEWED:
            raise Conflict(
                'This transaction has been reviewed, so it can no longer be cancelled. '
                'Ask the reviewer to reopen it if it needs to change.'
            )
        moved = None
        if service_request.utilization_applied:
            moved = _move_utilization(
                service_request.client_id, -service_request.requested_amount,
                currency=service_request.requested_currency, user=user,
                note=f'{service_request.reference} cancelled',
            )
            service_request.utilization_applied = False
        service_request.status = Status.CANCELLED
        service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
        service_request.closed_reason = reason
        service_request.save(update_fields=['status', 'approval_stage', 'closed_reason', 'utilization_applied', 'updated_at'])
        _free_pnr(service_request)
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.CANCELLED, note=reason)
        _audit(service_request, AuditAction.SERVICE_REQUEST_CANCELLED, request, user, utilization=moved)
        notify(service_request, 'cancelled', actor=user)
        day = service_request.review_day
    # Cancelling the last unreviewed transaction of a past day completes its review.
    review.tell_accounts_if_reviewed(day)
    return service_request


def can_void(user, service_request):
    """The submitter, on the Lagos day it was submitted, once it went through
    (reviewed or not). Voiding undoes an issued booking at no cost; from the
    next day the way back is a refund."""
    return (
        service_request.submitted_by_id == user.pk
        and service_request.service != Service.REFUND
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and timezone.localdate(service_request.created_at) == review.today()
        and not review.is_closed(service_request.review_day)
        and not refunds.live_refunds(service_request).exists()
    )


def void(service_request, *, user, reason, request=None):
    """Void a transaction the day it was submitted: no approval. Its credit
    goes back, its PNRs and evidence are freed, and it leaves the day's review."""
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this request can void it.')
        if service_request.status not in ServiceRequest.THROUGH_STATUSES:
            raise Conflict(f'This request is {service_request.get_status_display().lower()} and cannot be voided.')
        if service_request.service == Service.REFUND:
            raise Conflict('A refund cannot be voided.')
        if timezone.localdate(service_request.created_at) != review.today():
            raise Conflict(
                'A transaction can be voided only on the day it was submitted. Make a refund request instead.'
            )
        if refunds.live_refunds(service_request).exists():
            raise Conflict('This transaction has a refund request. Cancel the refund before voiding it.')
        review.refuse_if_day_closed(service_request)
        moved = None
        if service_request.utilization_applied:
            moved = _move_utilization(
                service_request.client_id, -service_request.requested_amount,
                currency=service_request.requested_currency, user=user,
                note=f'{service_request.reference} voided',
            )
            service_request.utilization_applied = False
        service_request.status = Status.VOIDED
        service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
        service_request.closed_reason = reason
        # An edit asked for or granted has nothing left to change.
        service_request.edit_status = ServiceRequest.EditStatus.NONE
        service_request.save(update_fields=[
            'status', 'approval_stage', 'closed_reason', 'utilization_applied', 'edit_status', 'updated_at',
        ])
        _free_pnr(service_request)
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.VOIDED, note=reason)
        _audit(service_request, AuditAction.SERVICE_REQUEST_VOIDED, request, user, utilization=moved)
        notify(service_request, 'voided', actor=user)
        day = service_request.review_day
    review.tell_accounts_if_reviewed(day)
    return service_request


# Comments ------------------------------------------------------------------

MAX_COMMENT = 2000


def comment(service_request, *, user, text, request=None):
    """A comment on the request's history, by anyone who can see it, at any
    time (closed days included). It cannot be changed or removed. The
    submitter and earlier commenters get an in-app notice."""
    event = RequestEvent.objects.create(
        request=service_request, actor=user, action=RequestEvent.Action.COMMENTED, note=text,
    )
    log_audit(
        action=AuditAction.SERVICE_REQUEST_COMMENTED, request=request, actor_user=user,
        target_type='service_request', target_id=service_request.id,
        metadata={'reference': service_request.reference, 'title': service_request.title, 'event_id': str(event.id)},
    )
    earlier = RequestEvent.objects.filter(
        request=service_request, action=RequestEvent.Action.COMMENTED,
    ).exclude(pk=event.pk).values_list('actor_id', flat=True)
    people = {service_request.submitted_by_id, *earlier} - {user.pk, None}
    User = type(user)
    preview = text if len(text) <= 140 else f'{text[:139]}…'
    for person in User.objects.filter(pk__in=people, is_active=True):
        create_notification(
            recipient=person, actor=user, notification_type='service_request_commented',
            title=service_request.title, body=f'{display_name(user)} commented on {service_request.reference}: {preview}',
            link_url=f'/service-requests/requests/{service_request.id}',
            payload={'request_id': str(service_request.id), 'reference': service_request.reference, 'event': 'commented'},
            send_push=False,
        )
    return event


# Changes asked for by the reviewer -------------------------------------------

DETAIL_LABELS = {
    Service.TICKET: [
        ('party_type', 'Client or affiliate'), ('passengers', 'Passengers'), ('airline', 'Airline'), ('pnr', 'PNR'),
        ('departure_date', 'Departure date'), ('return_date', 'Return date'), ('route', 'Route'), ('vendor', 'Vendor'),
        ('published_fare', 'Published fare'), ('net_commission', 'Net commission'),
        ('commission_given', 'Commission given'), ('balance_commission', 'Balance commission'),
    ],
    Service.VISA: [('applicants', 'Applicants'), ('country', 'Country'), ('visa_type', 'Visa type'), ('vendor', 'Vendor')],
    Service.HOTEL: [
        ('guests', 'Guests'), ('check_in', 'Check-in'), ('check_out', 'Check-out'), ('hotel_name', 'Hotel'),
        ('location', 'Location'), ('room_type', 'Room type'), ('vendor', 'Vendor'),
    ],
    Service.OTHER: [
        ('service_type', 'Service type'), ('provider', 'Service provider'), ('service_date', 'Service date'),
        ('duration', 'Duration'), ('vendor', 'Vendor'),
    ],
    Service.PACKAGE: [
        ('travellers', 'Travellers'), ('travel_start', 'Travel start'), ('travel_end', 'Travel end'),
        ('package_name', 'Package name'), ('primary_vendor', 'Primary vendor'),
    ],
    Service.REFUND: [
        ('payee_name', 'Payee'), ('payment_purpose', 'Payment purpose'), ('vendor_refund', 'Airline / vendor refund'),
        ('cancellation_charge', 'Cancellation charge'), ('service_charge', 'Service charge'), ('reason', 'Reason'),
        ('client_approval', 'Client approval obtained'), ('method', 'Refund by'), ('bank_name', 'Bank'),
        ('account_number', 'Account number'), ('account_name', 'Account name'),
    ],
}
DETAILS_RELATION = {
    Service.TICKET: 'ticket', Service.VISA: 'visa', Service.HOTEL: 'hotel', Service.OTHER: 'other_service',
    Service.PACKAGE: 'package', Service.REFUND: 'refund',
}
DETAILS_MODEL = {
    Service.TICKET: TicketDetails, Service.VISA: VisaDetails, Service.HOTEL: HotelDetails,
    Service.OTHER: OtherServiceDetails, Service.PACKAGE: PackageDetails,
}


def _text(value):
    if value is None or value == '':
        return ''
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if isinstance(value, list):
        return ', '.join(str(item) for item in value)
    if isinstance(value, Decimal):
        return f'{value:,.2f}'
    if hasattr(value, 'strftime'):
        return value.strftime('%d %b %Y')
    if hasattr(value, 'pk'):
        return display_name(value)
    return str(value)


def _rate_text(rate):
    return f'{rate.normalize():,f}' if rate is not None else None


def snapshot(service_request):
    """The request as [label, text] pairs in form order, to show what a change changed."""
    rows = [
        ('Client' if service_request.party_type == 'client' else 'Affiliate', service_request.client_name),
        ('Relationship manager', service_request.relationship_manager),
        ('Referrer', service_request.referrer),
    ]
    details = getattr(service_request, DETAILS_RELATION[service_request.service], None)
    for field, label in DETAIL_LABELS[service_request.service]:
        source = service_request if field == 'party_type' else details
        display = getattr(source, f'get_{field}_display', None) if field == 'method' else None
        rows.append((label, display() if display else getattr(source, field, None) if source is not None else None))
    if service_request.service == Service.REFUND:
        rows += [
            ('Refund currency', service_request.pricing_currency),
            ('Amount to refund (in refund currency)', service_request.foreign_selling_price),
            ('Amount to refund', service_request.selling_price),
            ('Supporting document', service_request.evidence_name),
        ]
        return [(label, _text(value)) for label, value in rows]
    if service_request.service == Service.PACKAGE:
        for component in service_request.components.all():
            foreign = ''
            if component.foreign_selling_price is not None:
                currency = service_request.pricing_currency
                foreign = (
                    f' · {currency} selling {component.foreign_selling_price:,.2f}'
                    f' · {currency} cost {_text(component.foreign_cost_price) or "-"}'
                )
            own = component.details
            if component.kind == 'ticket' and own.get('discount_currency'):
                foreign += f" · discount in {own['discount_currency']} at {own.get('discount_rate')}"
            rows.append((
                f'{component.get_kind_display()} {component.position + 1}',
                f'{component_summary(component)} · selling {component.selling_price:,.2f} · '
                f'cost {component.cost_price:,.2f}{foreign}',
            ))
    if details is not None and service_request.service == Service.TICKET:
        rows += [
            ('Discount currency', details.discount_currency),
            ('Discount rate', _rate_text(details.discount_rate)),
            ('Published fare (in discount currency)', details.foreign_published_fare),
            ('Net commission (in discount currency)', details.foreign_net_commission),
            ('Commission given (in discount currency)', details.foreign_commission_given),
        ]
    rows += [
        ('Pricing currency', service_request.pricing_currency),
        ('Pricing rate', _rate_text(service_request.pricing_rate)),
        ('Selling price (in pricing currency)', service_request.foreign_selling_price),
        ('Cost price (in pricing currency)', service_request.foreign_cost_price),
        ('Selling price', service_request.selling_price),
        ('Cost price', service_request.cost_price),
        ('Revenue', service_request.revenue),
        ('Payment currency', service_request.payment_currency),
        ('Payment rate', _rate_text(service_request.payment_rate)),
        ('Amount received (in payment currency)', service_request.foreign_amount_paid),
        ('Amount received', service_request.amount_paid),
        ('Payment evidence', service_request.evidence_name),
        ('Why it was part paid', service_request.part_payment_reason),
        ('Charged to the client', service_request.requested_amount),
    ]
    return [(label, _text(value)) for label, value in rows]


def changes_between(before, after):
    """[[label, old, new], ...] for the rows that differ (rows only on one side included)."""
    old, new = dict(before), dict(after)
    labels = [label for label, _value in after] + [label for label, _value in before if label not in new]
    return [[label, old.get(label, ''), new.get(label, '')] for label in labels if old.get(label, '') != new.get(label, '')]


def resubmit(service_request, data, *, user, names, request=None):
    """Save the submitter's changes after the reviewer asked for them, and send
    it back for review.

    Everything can change except the service, cash or credit, and the credit
    client. If the amount charged to a credit client changes, the old amount is
    given back and the new one charged; if the new one takes the client over
    its limit, it needs the two approvals again (and is charged when approved).
    """
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this request can change it.')
        review._refuse_if_closed(service_request)
        if not can_resubmit(user, service_request):
            raise Conflict(
                'This request can be changed only after the reviewer asks for changes, '
                'or once the reviewer grants an edit you asked for.'
            )
        # An edit after review (stage E): one round, then it is reviewed again.
        editing = service_request.edit_status == ServiceRequest.EditStatus.GRANTED
        after_close = editing and review.is_closed(service_request.review_day)
        _check_unchangeable(service_request, data)

        service = service_request.service
        before = snapshot(service_request)
        owed_before = payments.owed_in_naira(service_request)
        evidence = data.get('evidence')
        if evidence and evidence['object_key'] != service_request.evidence_key:
            evidence = _check_evidence(evidence, user)
            service_request.evidence_key = evidence['object_key']
            service_request.evidence_name = evidence['file_name'][:255]
            service_request.evidence_type = evidence['content_type']
            service_request.evidence_size = evidence['size']

        service_request.title = request_title(service, data['client_name'], names, data['selling_price'])
        service_request.party_type = data['party_type']
        service_request.client_name = data['client_name']
        for field in ('selling_price', 'cost_price', 'revenue'):
            setattr(service_request, field, data[field])
        for field in ('amount_paid', *REQUEST_CURRENCY_FIELDS):
            setattr(service_request, field, data.get(field))
        service_request.part_payment_reason = data.get('part_payment_reason') or ''
        if service_request.payment_type == ServiceRequest.PaymentType.CASH:
            service_request.relationship_manager_id = _pk(data.get('relationship_manager'))
            service_request.referrer_id = _pk(data.get('referrer'))

        # The service's own fields: replaced as a whole, PNRs included.
        _free_pnr(service_request)
        DETAILS_MODEL[service].objects.filter(request=service_request).delete()
        PackageComponent.objects.filter(request=service_request).delete()
        try:
            with transaction.atomic():
                _save_details(service, service_request, data)
        except IntegrityError:
            raise ValidationError(_pnr_errors(service, data) or {'pnr': ['Another request already uses this PNR.']})

        moves = []
        pending = False
        if service_request.payment_type == ServiceRequest.PaymentType.CREDIT:
            pending, moves = _recharge(service_request, data, user)
        elif data.get('part_paid') and payments.owed_in_naira(service_request) > owed_before:
            # A part payment that now leaves more owed than was approved (or a
            # new one) needs the two approvals again.
            pending = True
            service_request.status = Status.PENDING_APPROVAL
            service_request.approval_stage = ServiceRequest.ApprovalStage.FIRST
        payments.refresh_balance(service_request, save=False)

        Review = ServiceRequest.ReviewStatus
        service_request.review_status = Review.NONE if pending else Review.AWAITING
        service_request.review_note = ''
        if editing:
            service_request.edit_status = ServiceRequest.EditStatus.NONE
            service_request.edit_kind = ServiceRequest.EditKind.NONE
            service_request.edit_reason = ''
            service_request.edited_after_close = service_request.edited_after_close or after_close
        service_request.save()

        fresh = ServiceRequest.objects.select_related(
            'relationship_manager', 'referrer', *DETAILS_RELATION.values(),
        ).prefetch_related('components').get(pk=service_request.pk)
        changes = changes_between(before, snapshot(fresh))
        RequestEvent.objects.create(
            request=service_request, actor=user, changes=changes,
            action=RequestEvent.Action.EDITED if editing else RequestEvent.Action.RESUBMITTED,
            note='Its day had been closed.' if after_close else '',
        )
        if pending:
            RequestEvent.objects.create(
                request=service_request, actor=user, action=RequestEvent.Action.SENT_FOR_APPROVAL,
                note=(
                    'The changed amount takes the client over its credit limit: it needs approval again.'
                    if service_request.payment_type == ServiceRequest.PaymentType.CREDIT
                    else 'More is now owed than was approved: the part payment needs approval again.'
                ),
            )
        _audit(
            service_request,
            AuditAction.SERVICE_REQUEST_EDITED if editing else AuditAction.SERVICE_REQUEST_RESUBMITTED,
            request, user, utilization=moves[-1] if moves else None, changes=changes,
            **({'given_back': moves[0]} if len(moves) > 1 else {}),
            **({'after_close': after_close} if editing else {}),
        )
        if editing and not after_close:
            # Accounts may already have been told the day was done: they will be told again.
            ReviewDay.objects.filter(day=service_request.review_day).update(reviewed_notice_at=None)
        notify(service_request, 'approval_needed' if pending else ('edited' if editing else 'resubmitted'), actor=user)
        if after_close:
            # A closed day changed: Accounts, and everyone told when it was submitted, hear of it.
            notify(service_request, 'edited_after_close', actor=user)
        return service_request


# Edit after review (stage E), and adding a later payment (stage F) ------------
#
# Both follow one pattern: the submitter asks, the reviewer (head of
# Operations) grants or declines, then the submitter makes one change (an edit
# through `resubmit`, or a payment through `add_payment`) and it is reviewed again.

Kind = ServiceRequest.EditKind

ASK = {
    # kind: (events asked, granted, declined; audit actions asked, granted, declined; notice events)
    Kind.EDIT: (
        (RequestEvent.Action.EDIT_REQUESTED, RequestEvent.Action.EDIT_GRANTED, RequestEvent.Action.EDIT_DECLINED),
        (AuditAction.SERVICE_REQUEST_EDIT_REQUESTED, AuditAction.SERVICE_REQUEST_EDIT_GRANTED,
         AuditAction.SERVICE_REQUEST_EDIT_DECLINED),
        ('edit_requested', 'edit_granted', 'edit_declined'),
    ),
    Kind.PAYMENT: (
        (RequestEvent.Action.PAYMENT_REQUESTED, RequestEvent.Action.PAYMENT_GRANTED, RequestEvent.Action.PAYMENT_DECLINED),
        (AuditAction.SERVICE_REQUEST_PAYMENT_REQUESTED, AuditAction.SERVICE_REQUEST_PAYMENT_GRANTED,
         AuditAction.SERVICE_REQUEST_PAYMENT_DECLINED),
        ('payment_requested', 'payment_granted', 'payment_declined'),
    ),
}


def _may_ask(user, service_request):
    """The submitter, once the transaction is reviewed (its day closed or not),
    with nothing else asked for or granted."""
    return (
        service_request.submitted_by_id == user.pk
        and service_request.service != Service.REFUND
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.review_status == ServiceRequest.ReviewStatus.REVIEWED
        and service_request.edit_status == ServiceRequest.EditStatus.NONE
    )


def can_request_edit(user, service_request):
    return _may_ask(user, service_request)


def can_request_payment(user, service_request):
    """Also: a cash transaction that still owes something."""
    return (
        _may_ask(user, service_request)
        and service_request.payment_type == ServiceRequest.PaymentType.CASH
        and service_request.balance_due is not None
        and service_request.balance_due > 0
    )


def can_add_payment(user, service_request):
    return (
        service_request.submitted_by_id == user.pk
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.edit_status == ServiceRequest.EditStatus.GRANTED
        and service_request.edit_kind == Kind.PAYMENT
    )


def can_decide_edit(user, service_request):
    """The reviewer (head of Operations) grants or declines what was asked."""
    return (
        service_request.edit_status == ServiceRequest.EditStatus.REQUESTED
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and access.can_review(user, service_request.service)
    )


def request_edit(service_request, *, user, reason, request=None):
    return _ask(service_request, user=user, kind=Kind.EDIT, reason=reason, request=request)


def request_payment(service_request, *, user, note='', request=None):
    return _ask(service_request, user=user, kind=Kind.PAYMENT, reason=note, request=request)


def _ask(service_request, *, user, kind, reason, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied(
                'Only the person who submitted this transaction can '
                + ('ask to edit it.' if kind == Kind.EDIT else 'ask to add a payment.')
            )
        allowed = can_request_edit if kind == Kind.EDIT else can_request_payment
        if not allowed(user, service_request):
            raise Conflict(_ask_refusal(service_request, kind))
        service_request.edit_status = ServiceRequest.EditStatus.REQUESTED
        service_request.edit_kind = kind
        service_request.edit_reason = reason
        service_request.save(update_fields=['edit_status', 'edit_kind', 'edit_reason', 'updated_at'])
        events, actions, notices = ASK[kind]
        RequestEvent.objects.create(request=service_request, actor=user, action=events[0], note=reason)
        _audit(service_request, actions[0], request, user, reason=reason)
        notify(service_request, notices[0], actor=user)
        return service_request


def _ask_refusal(service_request, kind):
    asked = 'An edit' if service_request.edit_kind == Kind.EDIT else 'A payment'
    if service_request.edit_status == ServiceRequest.EditStatus.REQUESTED:
        return f'{asked} has already been asked for. The head of Operations grants or declines it.'
    if service_request.edit_status == ServiceRequest.EditStatus.GRANTED:
        return f'{asked} has already been granted: make it first.'
    if service_request.status not in ServiceRequest.THROUGH_STATUSES:
        return f'This request is {service_request.get_status_display().lower()} and cannot be changed.'
    if service_request.review_status != ServiceRequest.ReviewStatus.REVIEWED:
        if kind == Kind.EDIT:
            return 'An edit can be asked for once the transaction is reviewed. Until then the reviewer asks for changes.'
        return 'A payment can be added once the transaction is reviewed.'
    return 'Nothing is owed on this transaction.'


def grant_edit(service_request, *, user, request=None):
    return _decide_edit(service_request, user=user, grant=True, request=request)


def decline_edit(service_request, *, user, reason, request=None):
    return _decide_edit(service_request, user=user, grant=False, reason=reason, request=request)


def _decide_edit(service_request, *, user, grant, reason='', request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if not access.can_review(user, service_request.service):
            raise PermissionDenied('Only the head of Operations grants or declines this.')
        if not can_decide_edit(user, service_request):
            raise Conflict('Nothing is waiting to be granted or declined on this transaction.')
        kind = service_request.edit_kind or Kind.EDIT
        if grant:
            service_request.edit_status = ServiceRequest.EditStatus.GRANTED
        else:
            service_request.edit_status = ServiceRequest.EditStatus.NONE
            service_request.edit_kind = Kind.NONE
            service_request.edit_reason = ''
        service_request.save(update_fields=['edit_status', 'edit_kind', 'edit_reason', 'updated_at'])
        events, actions, notices = ASK[kind]
        RequestEvent.objects.create(
            request=service_request, actor=user, note=reason, action=events[1] if grant else events[2],
        )
        _audit(service_request, actions[1] if grant else actions[2], request, user, **({} if grant else {'reason': reason}))
        notify(service_request, notices[1] if grant else notices[2], actor=user, note=reason)
        return service_request


def add_payment(service_request, data, *, user, request=None):
    """Record a later payment the head of Operations granted (one), with its
    proof. The transaction is then reviewed again; Tourism Accounts is told."""
    evidence = _check_payment_evidence(data['evidence'], user)
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this transaction can add a payment.')
        if not can_add_payment(user, service_request):
            raise Conflict('A payment can be added once the head of Operations grants it.')
        try:
            with transaction.atomic():
                payment = RequestPayment.objects.create(
                    request=service_request, amount=data['amount'], currency=data.get('currency') or '',
                    rate=data.get('rate'), foreign_amount=data.get('foreign_amount'),
                    evidence_key=evidence['object_key'], evidence_name=evidence['file_name'][:255],
                    evidence_type=evidence['content_type'], evidence_size=evidence['size'], recorded_by=user,
                )
        except IntegrityError:
            raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
        after_close = review.is_closed(service_request.review_day)
        payments.refresh_balance(service_request, save=False)
        service_request.edit_status = ServiceRequest.EditStatus.NONE
        service_request.edit_kind = Kind.NONE
        service_request.edit_reason = ''
        service_request.review_status = ServiceRequest.ReviewStatus.AWAITING
        service_request.review_note = ''
        service_request.save()
        described = payments.describe(payment.amount, payment.currency, payment.rate, payment.foreign_amount)
        RequestEvent.objects.create(
            request=service_request, actor=user, action=RequestEvent.Action.PAYMENT_ADDED,
            note=f'{described} received. ' + _balance_text(service_request),
        )
        _audit(
            service_request, AuditAction.SERVICE_REQUEST_PAYMENT_ADDED, request, user,
            payment_id=str(payment.id), amount=f'{payment.amount:.2f}', currency=payment.currency,
            foreign_amount=f'{payment.foreign_amount:.2f}' if payment.foreign_amount is not None else None,
            payment_status=service_request.payment_status, after_close=after_close,
        )
        if not after_close:
            # Accounts may already have been told the day was done: they will be told again.
            ReviewDay.objects.filter(day=service_request.review_day).update(reviewed_notice_at=None)
        notify(service_request, 'payment_added', actor=user, note=described)
        return service_request


def _balance_text(service_request):
    due, currency = service_request.balance_due, service_request.balance_currency
    if due is None:  # credit
        return ''
    label = (lambda amount: f'₦{amount:,.2f}') if currency == payments.NAIRA else (lambda amount: f'{currency} {amount:,.2f}')
    if due > 0:
        return f'Still owed: {label(due)}.'
    if due < 0:
        return f'Paid in full, with {label(-due)} more than the selling price.'
    return 'Paid in full.'


def _check_payment_evidence(evidence, user):
    """A later payment's proof: this user's upload, used by nothing else."""
    key = evidence['object_key']
    if not key or not key.startswith(evidence_prefix(user)):
        raise ValidationError({'evidence': ['This file was not uploaded by you. Upload the payment evidence again.']})
    if ServiceRequest.objects.filter(evidence_key=key).exists() or RequestPayment.objects.filter(evidence_key=key).exists():
        raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
    evidence['size'], evidence['content_type'] = checked_upload(
        key, field='evidence', claimed_size=evidence['size'], claimed_type=evidence['content_type'],
        max_size=EVIDENCE_MAX_BYTES, allowed_types=EVIDENCE_TYPES,
    )
    return evidence


def remind_unpaid_balances():
    """Mondays at 9am: each person told about cash transactions that still owe
    something gets one list of them (in the portal and by email; stage F)."""
    owed = {}
    for service_request in payments.unpaid().select_related('submitted_by').order_by('created_at'):
        for person in recipients(service_request, 'approved'):
            owed.setdefault(person, []).append(service_request)
    for person, items in owed.items():
        count = len(items)
        rows = [
            (item.reference, f'{_owed_label(item)} owed by {item.client_name} ({item.get_payment_status_display().lower()})')
            for item in items
        ]
        body = f'{count} transaction{"s" if count != 1 else ""} still {"owe" if count != 1 else "owes"} money: ' + '; '.join(
            f'{reference}: {text}' for reference, text in rows
        )
        create_notification(
            recipient=person, actor=None, notification_type='service_request_unpaid_balances',
            title='Unpaid balances', body=body[:1000], link_url='/service-requests/requests?payment_status=unpaid',
            payload={'event': 'unpaid_balances', 'count': count}, send_push=False,
        )
        email = (person.email or '').strip()
        if email:
            BaseEmailService.send_email(
                subject=f'Unpaid balances: {count} transaction{"s" if count != 1 else ""}',
                recipients=[email],
                template_name='emails/service_requests/request_update.html',
                context={
                    'title': 'Unpaid balances', 'rows': rows, 'heading': 'Unpaid balances',
                    'message': 'These transactions still owe money. Add each payment as it comes in.',
                    'recipient_name': display_name(person), 'button_label': 'Open the requests',
                    'link_url': f'{getattr(settings, "PORTAL_BASE_URL", "")}/service-requests/requests?payment_status=unpaid',
                },
            )
    return len(owed)


def _owed_label(service_request):
    due, currency = service_request.balance_due, service_request.balance_currency
    if due is None:  # credit
        return ''
    return f'₦{due:,.2f}' if currency == payments.NAIRA else f'{currency} {due:,.2f}'


def _approval_note(service_request):
    if service_request.payment_type == ServiceRequest.PaymentType.CREDIT:
        return 'Over the credit limit: needs approval.'
    return f'Part paid ({_owed_label(service_request)} still owed): needs approval. {service_request.part_payment_reason}'


def _check_unchangeable(service_request, data):
    if data['payment_type'] != service_request.payment_type:
        raise ValidationError({'payment_type': ['Cash or credit cannot be changed. Cancel the request and start a new one.']})
    if service_request.payment_type == ServiceRequest.PaymentType.CREDIT and (
        data.get('client') is None or data['client'].pk != service_request.client_id
    ):
        raise ValidationError({'client_id': ['The credit client cannot be changed. Cancel the request and start a new one.']})


def _recharge(service_request, data, user):
    """A changed credit amount: give the old one back and charge the new one,
    or send it for approval if the client cannot cover it. Returns (pending, moves)."""
    client = CreditClient.objects.select_for_update().get(pk=service_request.client_id)
    if client.currency != service_request.requested_currency:
        raise Conflict(
            f"This request is in {service_request.requested_currency} but the client's currency is now "
            f'{client.currency}. Its credit cannot be changed until the currency is put back.'
        )
    requested = charged_amount(client, data)
    if requested == service_request.requested_amount:
        return False, []
    moves = []
    reference = service_request.reference
    if service_request.utilization_applied:
        moves.append(_move_utilization(
            client.pk, -service_request.requested_amount, currency=client.currency, user=user,
            note=f'{reference} changed: {service_request.requested_amount:.2f} given back',
        ))
        service_request.utilization_applied = False
        client.refresh_from_db()
    service_request.requested_amount = requested
    service_request.credit_limit_at_submit = client.credit_limit
    service_request.utilization_at_submit = client.credit_utilization
    if client.available_balance - requested < 0:
        service_request.status = Status.PENDING_APPROVAL
        service_request.approval_stage = ServiceRequest.ApprovalStage.FIRST
        return True, moves
    moves.append(_move_utilization(
        client.pk, requested, currency=client.currency, user=user, note=f'{reference} changed: {requested:.2f} charged',
    ))
    service_request.utilization_applied = True
    return False, moves


def _pnr_errors(service, data):
    if service == Service.TICKET:
        return {'pnr': ['Another request already uses this PNR.']} if PnrClaim.objects.filter(pnr=data['pnr']).exists() else None
    if service == Service.PACKAGE:
        taken = {
            str(index): {'pnr': ['Another request already uses this PNR.']}
            for index, (kind, values) in enumerate(data['components'])
            if kind == 'ticket' and PnrClaim.objects.filter(pnr=values['pnr']).exists()
        }
        return {'components': taken} if taken else None
    return None


def _free_pnr(service_request):
    """A cancelled or rejected request gives up its PNRs (its ticket's or its package's flights')."""
    TicketDetails.objects.filter(request=service_request).update(active_pnr=None)
    PnrClaim.objects.filter(request=service_request).delete()


def _pk(instance):
    return instance.pk if instance is not None else None


def _audit(service_request, action, request, user, *, utilization=None, **extra):
    """An audit entry that tells the whole money story on its own: the request's
    prices, the client and amount charged (credit), and how the client's
    utilization moved if this action moved it."""
    metadata = {
        'reference': service_request.reference,
        'title': service_request.title,
        'service': service_request.service,
        'payment_type': service_request.payment_type,
        'client_name': service_request.client_name,
        'selling_price': f'{service_request.selling_price:.2f}',
        'cost_price': f'{service_request.cost_price:.2f}',
        'revenue': f'{service_request.revenue:.2f}',
        **extra,
    }
    for person in ('relationship_manager', 'referrer'):
        person_id = getattr(service_request, f'{person}_id')
        if person_id:
            metadata[f'{person}_id'] = str(person_id)
    if service_request.client_id:
        metadata['client_id'] = str(service_request.client_id)
    if service_request.requested_amount is not None:  # not on a refund
        metadata.update(
            requested_amount=f'{service_request.requested_amount:.2f}',
            requested_currency=service_request.requested_currency,
        )
    if utilization:
        metadata['utilization'] = utilization
    log_audit(
        action=action, request=request, actor_user=user, target_type='service_request',
        target_id=service_request.id, metadata=metadata,
    )


# Notifications -------------------------------------------------------------

EVENTS = {
    # event: (heading, notification type)
    'submitted': ('New service request', 'service_request_submitted'),
    'approval_needed': ('Approval needed', 'service_request_approval_needed'),
    'first_approved': ('Final approval needed', 'service_request_approval_needed'),
    'approved': ('Request approved', 'service_request_approved'),
    'rejected': ('Request rejected', 'service_request_rejected'),
    'cancelled': ('Request cancelled', 'service_request_cancelled'),
    'voided': ('Transaction voided', 'service_request_voided'),
    'changes_requested': ('Changes requested', 'service_request_changes_requested'),
    'reopened': ('Reviewed transaction reopened', 'service_request_reopened'),
    'resubmitted': ('Changed and resubmitted', 'service_request_resubmitted'),
    'edit_requested': ('Edit requested', 'service_request_edit_requested'),
    'edit_granted': ('Edit granted', 'service_request_edit_decided'),
    'edit_declined': ('Edit declined', 'service_request_edit_decided'),
    'edited': ('Edited after review', 'service_request_edited'),
    'edited_after_close': ('Closed day changed', 'service_request_edited'),
    'payment_requested': ('Payment to add', 'service_request_payment_requested'),
    'payment_granted': ('Payment granted', 'service_request_payment_decided'),
    'payment_declined': ('Payment declined', 'service_request_payment_decided'),
    'payment_added': ('Payment added', 'service_request_payment_added'),
    # Refunds (stage G).
    'refund_submitted': ('Refund to approve', 'service_request_approval_needed'),
    'refund_resubmitted': ('Changed refund to approve', 'service_request_approval_needed'),
    'refund_first_approved': ('Refund to check', 'service_request_refund_to_check'),
    'refund_recommended': ('Refund recommended', 'service_request_approval_needed'),
    'refund_sent_back': ('Refund sent back', 'service_request_refund_sent_back'),
    'refund_to_pay': ('Refund to pay out', 'service_request_refund_to_pay'),
    'refund_paid_out': ('Refund paid out', 'service_request_refund_paid_out'),
    # Not about one request (review.py sends them with `tell`).
    'day_reviewed': ('Day ready to close', 'service_request_day_reviewed'),
    'review_reminder': ('Transactions awaiting review', 'service_request_review_reminder'),
}


def recipients(service_request, event):
    """Who is told of an event (the person who caused it is left out by notify)."""
    service = service_request.service
    if service == Service.REFUND:
        return refunds.recipients(service_request, event)
    stakeholders = set(access.users_for(service, Audience.Purpose.NOTIFY))
    went_through_approval = service_request.decisions.exists() or event in ('approval_needed', 'first_approved')
    approvers = set()
    if event == 'approval_needed' or went_through_approval:
        approvers = set(access.users_for(service, Audience.Purpose.FIRST_APPROVAL))
    final_approvers = set(access.users_for(service, Audience.Purpose.FINAL_APPROVAL))
    submitter = {service_request.submitted_by}

    if event == 'changes_requested':
        return [person for person in submitter if person.is_active]
    if event == 'reopened':
        return review.accounts()
    if event in ('resubmitted', 'edit_requested', 'edited', 'payment_requested'):
        return [person for person in access.users_for(service, Audience.Purpose.REVIEW) if person.is_active]
    if event in ('edit_granted', 'edit_declined', 'payment_granted', 'payment_declined'):
        return [person for person in submitter if person.is_active]
    if event == 'payment_added':
        # Back to the reviewers for review, and Tourism Accounts.
        people = set(access.users_for(service, Audience.Purpose.REVIEW)) | set(review.accounts())
        return [person for person in people if person.is_active]
    if event == 'edited_after_close':
        # Tourism Accounts, and everyone told when it went through (the reviewers already were).
        people = stakeholders | approvers | (final_approvers if went_through_approval else set()) | set(review.accounts())
        return [person for person in people if person.is_active]
    if event == 'submitted':
        people = stakeholders
    elif event == 'approval_needed':
        people = stakeholders | approvers
    elif event == 'first_approved':
        people = submitter | final_approvers
    elif event in ('approved', 'rejected'):
        people = submitter | stakeholders | approvers | final_approvers
    elif event == 'voided':
        # Everyone who was told about it, and the reviewer if it was in the review.
        reviewers = set(access.users_for(service, Audience.Purpose.REVIEW)) if service_request.review_day else set()
        people = stakeholders | approvers | (final_approvers if went_through_approval else set()) | reviewers
        return [person for person in people if person.is_active]
    else:  # cancelled: everyone who was told about it
        people = stakeholders | approvers | (final_approvers if went_through_approval else set())
    return [person for person in people if person.is_active]


def _message(service_request, event, actor, note=''):
    who = display_name(actor)
    if event.startswith('refund_'):
        return refunds.messages(service_request, who, note)[event]
    day = _day(service_request.review_day) if service_request.review_day else ''
    return {
        'submitted': f'{who} submitted {service_request.reference}.',
        'approval_needed': (
            f'{who} submitted {service_request.reference}. It takes the client over its credit limit and needs your approval.'
            if service_request.payment_type == ServiceRequest.PaymentType.CREDIT
            else f'{who} submitted {service_request.reference}, part paid ({_owed_label(service_request)} still owed): '
                 f'{service_request.part_payment_reason}. It needs your approval.'
        ),
        'first_approved': f'{who} gave the first approval to {service_request.reference}. It needs the final approval.',
        'approved': f'{who} gave the final approval to {service_request.reference}.',
        'rejected': f'{who} rejected {service_request.reference}: {service_request.closed_reason}',
        'cancelled': f'{who} cancelled {service_request.reference}: {service_request.closed_reason}',
        'voided': f'{who} voided {service_request.reference} (same day, no charge): {service_request.closed_reason}',
        'changes_requested': f'{who} asked for changes to {service_request.reference}: {service_request.review_note}',
        'reopened': (
            f'{who} reopened {service_request.reference} of {_day(service_request.review_day)}, which had been '
            f'reviewed, for changes: {service_request.review_note}. The day cannot be closed until it is reviewed again.'
            if service_request.review_day else ''
        ),
        'resubmitted': f'{who} changed {service_request.reference} as asked and resubmitted it for review.',
        'edit_requested': (
            f'{who} asks to edit {service_request.reference}, which has been reviewed: {service_request.edit_reason}. '
            'Grant or decline it.'
        ),
        'edit_granted': f'{who} granted your edit of {service_request.reference}. Make the changes: it is then reviewed again.',
        'edit_declined': f'{who} declined your edit of {service_request.reference}: {note}',
        'edited': f'{who} edited {service_request.reference} after its review. It needs reviewing again.',
        'payment_requested': (
            f'{who} asks to add a payment to {service_request.reference} ({_owed_label(service_request)} still owed)'
            + (f': {service_request.edit_reason}' if service_request.edit_reason else '') + '. Grant or decline it.'
        ),
        'payment_granted': f'{who} granted adding a payment to {service_request.reference}. Add it with its proof.',
        'payment_declined': f'{who} declined adding a payment to {service_request.reference}: {note}',
        'payment_added': (
            f'{who} added a payment of {note} to {service_request.reference}. {_balance_text(service_request)} '
            'It needs reviewing again.'
        ),
        'edited_after_close': (
            f'{who} edited {service_request.reference} of {day} after Tourism Accounts closed the day. '
            'The head of Operations reviews it again.'
        ),
    }[event]


def notify(service_request, event, *, actor, note=''):
    heading, notification_type = EVENTS[event]
    body = _message(service_request, event, actor, note)
    path = f'/service-requests/requests/{service_request.id}'
    context = email_context(service_request)
    for person in recipients(service_request, event):
        if person.pk == actor.pk:
            continue
        create_notification(
            recipient=person, actor=actor, notification_type=notification_type,
            title=service_request.title, body=body, link_url=path,
            payload={'request_id': str(service_request.id), 'reference': service_request.reference, 'event': event},
        )
        email = (person.email or '').strip()
        if email:
            BaseEmailService.send_email(
                subject=f'{heading}: {service_request.title}',
                recipients=[email],
                template_name='emails/service_requests/request_update.html',
                context={**context, 'heading': heading, 'message': body, 'recipient_name': display_name(person)},
            )


def tell(people, *, event, heading, title, body, link_url, payload, actor=None):
    """A notice about the review as a whole (a day, a reminder), not one request:
    in the portal, by push and by email."""
    _heading, notification_type = EVENTS[event]
    for person in people:
        create_notification(
            recipient=person, actor=actor, notification_type=notification_type,
            title=title, body=body, link_url=link_url, payload=payload,
        )
        email = (person.email or '').strip()
        if email:
            BaseEmailService.send_email(
                subject=f'{heading}: {title}',
                recipients=[email],
                template_name='emails/service_requests/request_update.html',
                context={
                    'title': title, 'rows': [], 'heading': heading, 'message': body,
                    'recipient_name': display_name(person), 'button_label': 'Open the review',
                    'link_url': f'{getattr(settings, "PORTAL_BASE_URL", "")}{link_url}',
                },
            )


def email_context(service_request):
    ticket = getattr(service_request, 'ticket', None) if service_request.service == Service.TICKET else None
    rows = [
        ('Reference', service_request.reference),
        ('Status', service_request.get_status_display()),
        ('Payment', service_request.get_payment_type_display()),
        (service_request.get_party_type_display(), service_request.client_name),
    ]
    if ticket:
        rows += [
            ('Passengers', ', '.join(ticket.passengers)),
            ('Airline', ticket.airline),
            ('PNR', ticket.pnr),
            ('Travel date', ticket.departure_date.strftime('%d %b %Y')
                + (f' – {ticket.return_date.strftime("%d %b %Y")}' if ticket.return_date else '')),
            ('Route', ticket.route),
        ]
    rows += service_detail_rows(service_request)
    if service_request.service == Service.REFUND:
        amount = format_amount(service_request.selling_price)
        if service_request.foreign_selling_price is not None:
            amount = f'{service_request.pricing_currency} {service_request.foreign_selling_price:,.2f} ({amount})'
        rows += [('Amount to refund', amount), ('Submitted by', display_name(service_request.submitted_by))]
        return {
            'title': service_request.title, 'rows': rows,
            'link_url': f'{getattr(settings, "PORTAL_BASE_URL", "")}/service-requests/requests/{service_request.id}',
        }
    selling, revenue = format_amount(service_request.selling_price), format_amount(service_request.revenue)
    if service_request.pricing_currency and service_request.foreign_selling_price is not None:
        currency = service_request.pricing_currency
        selling = f'{currency} {service_request.foreign_selling_price:,.2f} ({selling})'
        if service_request.foreign_revenue is not None:
            revenue = f'{currency} {service_request.foreign_revenue:,.2f} ({revenue})'
    rows += [('Selling price', selling), ('Revenue', revenue)]
    if service_request.requested_amount is not None:
        balance = service_request.balance_after_request
        rows.append(('Balance after request', f'{service_request.requested_currency} {balance:,.2f}'))
    rows.append(('Submitted by', display_name(service_request.submitted_by)))
    return {
        'title': service_request.title,
        'rows': rows,
        'link_url': f'{getattr(settings, "PORTAL_BASE_URL", "")}/service-requests/requests/{service_request.id}',
    }


def _day(value):
    return value.strftime('%d %b %Y')


def service_detail_rows(service_request):
    """The visa, hotel or other-service fields, for emails (tickets are listed above)."""
    service = service_request.service
    if service == Service.VISA:
        visa = service_request.visa
        return [('Applicants', ', '.join(visa.applicants)), ('Visa', f'{visa.country}, {visa.visa_type}'),
                ('Vendor', visa.vendor)]
    if service == Service.HOTEL:
        hotel = service_request.hotel
        return [('Guests', ', '.join(hotel.guests)), ('Hotel', f'{hotel.hotel_name}, {hotel.location}'),
                *([('Room type', hotel.room_type)] if hotel.room_type else []),
                ('Stay', f'{_day(hotel.check_in)} – {_day(hotel.check_out)}'), ('Vendor', hotel.vendor)]
    if service == Service.PACKAGE:
        package = service_request.package
        dates = _day(package.travel_start) + (f' – {_day(package.travel_end)}' if package.travel_end else '')
        rows = [('Package', package.package_name), ('Travellers', ', '.join(package.travellers)),
                ('Travel dates', dates), ('Primary vendor', package.primary_vendor)]
        for component in service_request.components.all():
            rows.append((
                f'{component.get_kind_display()} {component.position + 1}',
                f'{component_summary(component)} · {format_amount(component.selling_price)}',
            ))
        return rows
    if service == Service.REFUND:
        refund = service_request.refund
        rows = [('Refund of', f'{refund.original.reference} ({refund.original.get_service_display()})'),
                ('Payee', refund.payee_name), ('Reason', refund.reason), ('Refund by', refund.get_method_display())]
        if refund.method == RefundDetails.Method.TRANSFER:
            rows.append(('Bank', f'{refund.bank_name}, {refund.account_number} ({refund.account_name})'))
        return rows
    if service == Service.OTHER:
        other = service_request.other_service
        return [('Service', other.service_type), ('Provider', other.provider),
                ('Date', f'{_day(other.service_date)}, {other.duration}'), ('Vendor', other.vendor)]
    return []


def component_summary(component):
    """A package component in a few words, for emails and the audit log."""
    details = component.details
    if component.kind == 'ticket':
        return f"{details.get('airline', '')} {details.get('route', '')} ({details.get('pnr', '')})".strip()
    if component.kind == 'hotel':
        return f"{details.get('hotel_name', '')}, {details.get('location', '')}"
    if component.kind == 'visa':
        return f"{details.get('country', '')} {details.get('visa_type', '')}".strip()
    return details.get('service_type', '')
