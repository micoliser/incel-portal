"""What happens to a service request, and who is told.

Every step runs in a transaction. A credit client's row is locked while its
balance is read and changed, so two requests cannot both spend the same
balance.
"""

import json
import logging
from decimal import Decimal

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit import log_audit
from audit.actions import AuditAction
from clients.models import CreditClient, CreditClientChange, CreditClientRepayment
from common.exceptions import Conflict
from common.uploads import checked_upload
from common.users import display_name
from notifications.services import create_notification

from . import access, mailing, payments, refunds, review
from .flights import flight_lines, flights_text
from .models import (
    SERVICE_CODES,
    SupervisorBackup,
    PackageComponent,
    PackageDetails,
    PnrClaim,
    HotelDetails,
    OtherServiceDetails,
    RefundDetails,
    VisaDetails,
    ApprovalDecision,
    Audience,
    EvidenceFile,
    HeldChange,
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
CLOSED = ServiceRequest.CLOSED_STATUSES


def _in_use(key, *, user=None, own=None):
    """Whether a file is already proof somewhere: a live request's evidence (or
    a refund's client approval document), a later payment's, a payout's. With `user`, their own
    cancelled, rejected and voided requests may give theirs up (to a copy);
    `own`, the request being changed, does not count."""
    first = ServiceRequest.objects.filter(evidence_key=key)
    # A refund's client approval document counts as its own files do (2026-12-21).
    own_kinds = (EvidenceFile.Kind.EVIDENCE, EvidenceFile.Kind.APPROVAL)
    extra = EvidenceFile.objects.filter(object_key=key, kind__in=own_kinds)
    if user is not None:
        first = first.exclude(status__in=CLOSED, submitted_by=user)
        extra = extra.exclude(request__status__in=CLOSED, request__submitted_by=user)
    if own is not None:
        first = first.exclude(pk=own.pk)
        extra = extra.exclude(request=own)
    return (
        first.exists() or extra.exists()
        or RequestPayment.objects.filter(evidence_key=key).exists()
        or RefundDetails.objects.filter(payout_key=key).exists()
        or EvidenceFile.objects.filter(object_key=key).exclude(kind__in=own_kinds).exists()
        or CreditClientRepayment.objects.filter(proof_key=key).exists()  # a client's repayment (2026-12-18)
    )


def _recorded(key):
    """Size and type recorded when a file was first saved, if it was."""
    first = ServiceRequest.objects.filter(evidence_key=key).first()
    if first is not None:
        return first.evidence_size, first.evidence_type
    extra = EvidenceFile.objects.filter(object_key=key).first()
    return (extra.size, extra.content_type) if extra is not None else None


def _check_evidence(evidence, user, own=None):
    """One file of a request's payment evidence (or a refund's supporting
    document): this user's upload, not used elsewhere (except on their own
    cancelled or rejected requests, which "new request from this one" reuses,
    or on `own`, the request being changed), and an image or PDF of at most 5 MB."""
    key = evidence['object_key']
    if not key or not key.startswith(evidence_prefix(user)):
        raise ValidationError({'evidence': ['This file was not uploaded by you. Upload the payment evidence again.']})
    if _in_use(key, user=user, own=own):
        raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
    recorded = _recorded(key)
    if recorded is None:
        evidence['size'], evidence['content_type'] = checked_upload(
            key, field='evidence', claimed_size=evidence['size'], claimed_type=evidence['content_type'],
            max_size=EVIDENCE_MAX_BYTES, allowed_types=EVIDENCE_TYPES,
        )
    else:
        # A file already checked when it was saved (the user's own closed request,
        # or this one): keep what was recorded then, not what the form says now.
        evidence['size'], evidence['content_type'] = recorded
    return evidence


def check_new_proof(evidence, user, in_use_message=EVIDENCE_IN_USE):
    """A later payment's or a payout's proof file: this user's upload, used by nothing else."""
    key = evidence['object_key']
    if not key or not key.startswith(evidence_prefix(user)):
        raise ValidationError({'evidence': ['This file was not uploaded by you. Upload it again.']})
    if _in_use(key):
        raise ValidationError({'evidence': [in_use_message]})
    evidence['size'], evidence['content_type'] = checked_upload(
        key, field='evidence', claimed_size=evidence['size'], claimed_type=evidence['content_type'],
        max_size=EVIDENCE_MAX_BYTES, allowed_types=EVIDENCE_TYPES,
    )
    return evidence


def check_files(evidence, extras, check):
    """Each file checked by `check`; with several, a problem names its file.
    Returns (the first, the others) as checked; `extras` None stays None."""
    files = ([evidence] if evidence else []) + list(extras or [])
    checked = []
    for item in files:
        try:
            checked.append(check(item))
        except ValidationError as exc:
            if len(files) < 2:
                raise
            detail = exc.detail.get('evidence') if isinstance(exc.detail, dict) else exc.detail
            messages = detail if isinstance(detail, list) else [detail]
            raise ValidationError({'evidence': [f"{item['file_name']}: {message}" for message in messages]})
    if not evidence:
        return None, ([] if extras is not None else None)
    return checked[0], (checked[1:] if extras is not None else None)


def recheck_files(files, *, user=None, own=None, message=EVIDENCE_IN_USE):
    """Inside the transaction that saves them: lock each file's key, then check
    again that nothing took it since it was checked (two saves at the same moment
    would otherwise both pass; audit 2026-12-09 L-2). The same rules as the check:
    `user` and `own` as for `_in_use`."""
    keys = sorted({item['object_key'] for item in files if item})
    if not keys:
        return
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            for key in keys:  # always in the same order, so two saves cannot wait on each other
                cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'service-request-file:{key}'])
    for key in keys:
        if _in_use(key, user=user, own=own):
            raise ValidationError({'evidence': [message]})


def save_extra_files(service_request, kind, extras, payment=None):
    """Keep the second to fifth files (None: leave the ones kept as they are)."""
    if extras is None:
        return
    EvidenceFile.objects.filter(request=service_request, kind=kind, payment=payment).delete()
    EvidenceFile.objects.bulk_create([
        EvidenceFile(
            request=service_request, payment=payment, kind=kind, position=position, object_key=item['object_key'],
            file_name=item['file_name'][:255], content_type=item['content_type'], size=item['size'],
        )
        for position, item in enumerate(extras, start=2)
    ])


def extra_files(owner, kind):
    """An owner's kept extra files of a kind, in order (uses a prefetch when there is one)."""
    return [item for item in owner.extra_files.all() if item.kind == kind]


def file_names(first, extras):
    """The names of an upload's files, for the history, emails and exports."""
    return ', '.join([first, *(item.file_name for item in extras)]) if first else ''


def evidence_names(service_request):
    return file_names(service_request.evidence_name, extra_files(service_request, EvidenceFile.Kind.EVIDENCE))


def approval_files(service_request):
    """A refund's client approval document files, in order (2026-12-21)."""
    return extra_files(service_request, EvidenceFile.Kind.APPROVAL)


def approval_names(service_request):
    return ', '.join(item.file_name for item in approval_files(service_request))


def save_approval_files(service_request, files):
    """Keep a refund's client approval document files, all of them as rows (1 to 5)."""
    EvidenceFile.objects.filter(request=service_request, kind=EvidenceFile.Kind.APPROVAL).delete()
    EvidenceFile.objects.bulk_create([
        EvidenceFile(
            request=service_request, kind=EvidenceFile.Kind.APPROVAL, position=position,
            object_key=item['object_key'], file_name=item['file_name'][:255],
            content_type=item['content_type'], size=item['size'],
        )
        for position, item in enumerate(files, start=1)
    ])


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
            flights=data.get('flights'),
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
            beneficiaries=data.get('beneficiaries') or None,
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
                participant_prices=values.get('participant_prices'),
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
    evidence, extras = check_files(data.get('evidence'), data.get('extra_evidence'), lambda item: _check_evidence(item, user))

    source = None
    if data.get('created_from'):
        source = ServiceRequest.objects.filter(
            pk=data['created_from'], submitted_by=user, status__in=ServiceRequest.CLOSED_STATUSES,
        ).first()

    try:
        with transaction.atomic():
            recheck_files([evidence, *(extras or [])], user=user)
            fields = dict(
                service=service,
                reference=next_reference(service),
                title=request_title(service, data['client_name'], names, data['selling_price']),
                payment_type=data['payment_type'],
                party_type=data['party_type'],
                client_name=data['client_name'],
                cash_client_id=_pk(data.get('cash_client')),
                selling_price=data['selling_price'],
                cost_price=data['cost_price'],
                revenue=data['revenue'],
                participant_prices=data.get('participant_prices'),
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
                    fields.update(status=Status.PENDING_APPROVAL, approval_stage=ServiceRequest.ApprovalStage.REVIEW)

            if data.get('part_paid'):
                # Cash received below the selling price: a first approval, then the ED's (stage F),
                # with the day the client says it will pay the rest (2026-12-18).
                fields.update(status=Status.PENDING_APPROVAL, approval_stage=ServiceRequest.ApprovalStage.REVIEW)
            # Since 2026-12-18 the head of Operations reviews it before the approvals.
            fields['pay_by'] = data.get('pay_by') if data.get('part_paid') else None
            if fields['status'] == Status.SUBMITTED:
                fields.update(review_status=ServiceRequest.ReviewStatus.AWAITING, review_day=review.today())
            service_request = ServiceRequest(**fields)
            payments.refresh_balance(service_request, save=False)
            service_request.save(force_insert=True)
            save_extra_files(service_request, EvidenceFile.Kind.EVIDENCE, extras)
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
    """Whether this user may send on, approve or send back the request (or a
    change to it held for approval) at its current stage: the head of
    Operations (or their backup) at the review before the approvals
    (2026-12-18), the approvers at theirs. Never their own request, and never
    both that review and the first approval (2026-12-21)."""
    if service_request.submitted_by_id == user.pk:
        return False
    if service_request.status != Status.PENDING_APPROVAL and not _holds_change(service_request):
        return False
    if service_request.approval_stage == ServiceRequest.ApprovalStage.REVIEW:
        return access.can_review(user, service_request.service)
    if not access.can_approve(user, service_request.approval_stage, service_request.service):
        return False
    return (
        service_request.approval_stage != ServiceRequest.ApprovalStage.FIRST
        or not review.reviewed_before_approval(user, service_request)
    )


def can_reject(user, service_request):
    """The approvers decline; the head of Operations' review only sends on or back."""
    return (
        service_request.approval_stage != ServiceRequest.ApprovalStage.REVIEW and can_decide(user, service_request)
    )


def can_send_back(user, service_request):
    """Back to its submitter for changes, from the review before the approvals
    or any approval (2026-12-18). Internal Control's check of a refund has its
    own (refunds.send_back)."""
    return (
        service_request.approval_stage != ServiceRequest.ApprovalStage.RECOMMEND
        and can_decide(user, service_request)
    )


def _with_comment(text, comment):
    return f'{text} Comment: {comment}' if comment else text


def approve(service_request, *, user, comment='', request=None):
    """Send on (the head of Operations' review) or approve, with an optional
    comment (2026-12-18), shown in the history and the notices."""
    with transaction.atomic():
        service_request = _locked(service_request)
        _check_can_decide(user, service_request)
        stage = service_request.approval_stage
        ApprovalDecision.objects.create(
            request=service_request, stage=stage, decision=ApprovalDecision.Decision.APPROVED, decided_by=user,
            reason=comment,
        )
        is_refund = service_request.service == Service.REFUND
        if stage == ServiceRequest.ApprovalStage.REVIEW:
            service_request.approval_stage = ServiceRequest.ApprovalStage.FIRST
            service_request.save(update_fields=['approval_stage', 'updated_at'])
            RequestEvent.objects.create(
                request=service_request, actor=user, action=RequestEvent.Action.REVIEW_PASSED, note=comment,
            )
            _audit(service_request, AuditAction.SERVICE_REQUEST_REVIEW_PASSED, request, user, comment=comment)
            notify(service_request, 'review_passed', actor=user, note=comment)
            return service_request
        if stage == ServiceRequest.ApprovalStage.FIRST:
            # A refund goes to Internal Control next, then to the ED (stage G).
            service_request.approval_stage = (
                ServiceRequest.ApprovalStage.RECOMMEND if is_refund else ServiceRequest.ApprovalStage.FINAL
            )
            service_request.save(update_fields=['approval_stage', 'updated_at'])
            RequestEvent.objects.create(
                request=service_request, actor=user, action=RequestEvent.Action.FIRST_APPROVED, note=comment,
            )
            _audit(service_request, AuditAction.SERVICE_REQUEST_APPROVED, request, user, stage='first', comment=comment)
            notify(service_request, 'refund_first_approved' if is_refund else 'first_approved', actor=user, note=comment)
            return service_request

        if _holds_change(service_request):
            return _approve_change(service_request, user, request, comment=comment)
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
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.APPROVED, note=comment)
        # The head of Operations' review before the approvals is its review (2026-12-18).
        counted = review.count_early_review(service_request)
        _audit(
            service_request, AuditAction.SERVICE_REQUEST_APPROVED, request, user, stage='final', utilization=moved,
            comment=comment,
        )
        notify(service_request, 'approved', actor=user, note=comment)
        if counted:
            transaction.on_commit(lambda: review.after_early_review(service_request.pk, counted))
        return service_request


def reject(service_request, *, user, reason, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        _check_can_decide(user, service_request)
        if service_request.approval_stage == ServiceRequest.ApprovalStage.REVIEW:
            raise Conflict('The review before the approvals sends a request on or back for changes; it does not decline it.')
        ApprovalDecision.objects.create(
            request=service_request, stage=service_request.approval_stage,
            decision=ApprovalDecision.Decision.REJECTED, decided_by=user, reason=reason,
        )
        if _holds_change(service_request):
            return _reject_change(service_request, user, reason, request)
        service_request.status = Status.REJECTED
        service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
        service_request.closed_reason = reason
        service_request.save(update_fields=['status', 'approval_stage', 'closed_reason', 'updated_at'])
        _free_pnr(service_request)
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.REJECTED, note=reason)
        _audit(service_request, AuditAction.SERVICE_REQUEST_REJECTED, request, user)
        notify(service_request, 'rejected', actor=user)
        return service_request


def send_back(service_request, *, user, reason, request=None):
    """Back to its submitter for changes (2026-12-18), from the head of
    Operations' review before the approvals or from any approval. The
    submitter changes it and it starts again at that review. A change held
    for approval is dropped instead: the transaction stays as it was and its
    submitter can make the change again."""
    with transaction.atomic():
        service_request = _locked(service_request)
        _check_can_decide(user, service_request)
        stage = service_request.approval_stage
        if stage == ServiceRequest.ApprovalStage.RECOMMEND:
            raise Conflict('Internal Control sends a refund back from its own check.')
        ApprovalDecision.objects.create(
            request=service_request, stage=stage, decision=ApprovalDecision.Decision.SENT_BACK, decided_by=user,
            reason=reason,
        )
        held = _holds_change(service_request)
        if held:
            HeldChange.objects.filter(request=service_request).delete()
            service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
            service_request.save(update_fields=['approval_stage', 'updated_at'])
            note = f'The change was sent back: {reason} The transaction stays as it was; make the change again.'
        else:
            service_request.status = Status.SENT_BACK
            service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
            service_request.closed_reason = reason
            service_request.save(update_fields=['status', 'approval_stage', 'closed_reason', 'updated_at'])
            note = reason
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.SENT_BACK, note=note)
        _audit(service_request, AuditAction.SERVICE_REQUEST_SENT_BACK, request, user, stage=stage, reason=reason,
               change=held)
        notify(service_request, 'change_sent_back' if held else 'sent_back', actor=user, note=reason)
        return service_request


def _approve_change(service_request, user, request, comment=''):
    """The final approval of a held change: checked again, then applied (charged
    even over the limit, as it is approved) and back in the review."""
    held = HeldChange.objects.select_for_update().get(request=service_request)
    data, names = _validated_change(service_request, held)
    # As it is now, not when the change was made: it may have been reviewed since,
    # and an edit granted before the review is used up too (audit 2026-12-21 S-4).
    editing = service_request.edit_status == ServiceRequest.EditStatus.GRANTED
    after_review = editing and _was_reviewed(service_request)
    service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
    try:
        changes, moves = _apply_change(
            service_request, data, user=held.created_by, names=names, editing=editing, approved_by=user,
        )
    except ValidationError as error:
        raise Conflict(
            f'This change can no longer be saved as it was made: {_first_message(error.detail)} '
            'Reject it so the submitter can make it again.'
        )
    held.delete()
    counted = review.count_early_review(service_request)
    RequestEvent.objects.create(
        request=service_request, actor=user, action=RequestEvent.Action.APPROVED, changes=changes,
        note=_with_comment(
            'The change was approved and applied.'
            + ('' if counted else ' The transaction is reviewed again.'), comment,
        ),
    )
    _audit(
        service_request, AuditAction.SERVICE_REQUEST_APPROVED, request, user, stage='final', change=True,
        utilization=moves[-1] if moves else None, changes=changes, comment=comment,
        **({'given_back': moves[0]} if len(moves) > 1 else {}),
    )
    if after_review:
        ReviewDay.objects.filter(day=service_request.review_day).update(reviewed_notice_at=None)
    notify(service_request, 'change_approved', actor=user, note=comment)
    if counted:
        transaction.on_commit(lambda: review.after_early_review(service_request.pk, counted))
    if after_review:
        notify(service_request, 'edited_after_review', actor=user)
    return service_request


def _reject_change(service_request, user, reason, request):
    """A held change rejected: dropped. The transaction stays as it was; an edit
    granted after review stays granted, so a different change can be made."""
    HeldChange.objects.filter(request=service_request).delete()
    service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
    service_request.save(update_fields=['approval_stage', 'updated_at'])
    RequestEvent.objects.create(
        request=service_request, actor=user, action=RequestEvent.Action.REJECTED,
        note=f'The change was rejected: {reason} The transaction stays as it was.',
    )
    _audit(service_request, AuditAction.SERVICE_REQUEST_REJECTED, request, user, change=True, reason=reason)
    notify(service_request, 'change_rejected', actor=user, note=reason)
    return service_request


def _first_message(detail):
    """The first message in a DRF error detail, however nested."""
    while isinstance(detail, dict | list) and detail:
        detail = next(iter(detail.values())) if isinstance(detail, dict) else detail[0]
    return str(detail) if detail else ''


def _drop_held_change(service_request):
    """A transaction closed while a change waited for approval: the change goes too."""
    if _holds_change(service_request):
        HeldChange.objects.filter(request=service_request).delete()


def _check_can_decide(user, service_request):
    """Raise when this user cannot approve or reject now: 409 when the request
    moved on (decided already, or past the stage this user decides: a double
    click, or someone else was first), 403 when it is about who they are
    (audit 2026-12-09 L-6)."""
    if can_decide(user, service_request):
        return
    message = _decide_refusal(service_request, user)
    if service_request.submitted_by_id != user.pk and _moved_on(user, service_request):
        raise Conflict(message)
    raise PermissionDenied(message)


STAGE_ORDER = ['review', 'first', 'recommend', 'final']


def _moved_on(user, service_request):
    """Whether the request is no longer waiting, or is past a stage this user decides."""
    if service_request.status != Status.PENDING_APPROVAL and not _holds_change(service_request):
        return True
    stage = service_request.approval_stage
    if stage not in STAGE_ORDER:
        return False
    return any(
        access.can_review(user, service_request.service) if earlier == 'review'
        else access.can_approve(user, earlier, service_request.service)
        for earlier in STAGE_ORDER[:STAGE_ORDER.index(stage)] if earlier != 'recommend'
    ) or (
        service_request.service == Service.REFUND and stage == 'final' and access.can_recommend(user)
    )


def _decide_refusal(service_request, user):
    if service_request.status != Status.PENDING_APPROVAL and not _holds_change(service_request):
        return 'This request is not waiting for approval.'
    if service_request.submitted_by_id == user.pk:
        return 'You cannot approve, send back or reject your own request.'
    if service_request.approval_stage == ServiceRequest.ApprovalStage.REVIEW:
        return 'This request is waiting for the head of Operations to review it before the approvals.'
    if service_request.approval_stage == ServiceRequest.ApprovalStage.FINAL:
        return 'This request is waiting for the final approval, which only the ED gives.'
    if service_request.approval_stage == ServiceRequest.ApprovalStage.RECOMMEND:
        return 'This refund is waiting for Internal Control to recommend it or send it back.'
    if review.reviewed_before_approval(user, service_request):
        return 'You reviewed this request before the approvals, so someone else must give the first approval.'
    return 'You are not one of the first-stage approvers.'


# The submitter's actions ---------------------------------------------------

def can_cancel(user, service_request):
    """The submitter, while it is open and was never reviewed (one edited after
    its review may already be in Accounts' export). A refund only until the ED approves it (its money may already have moved)."""
    if service_request.service == Service.REFUND and service_request.status in ServiceRequest.THROUGH_STATUSES:
        return False
    return (
        service_request.submitted_by_id == user.pk
        and service_request.status in ServiceRequest.OPEN_STATUSES
        and service_request.review_status != ServiceRequest.ReviewStatus.REVIEWED
        and service_request.reviewed_at is None
        # Its money would go back twice: once now, once by the refund (audit 2026-12-09 H-1).
        and not refunds.live_refunds(service_request).exists()
    )


def can_resubmit(user, service_request):
    """The submitter, after the reviewer asked for changes, or once granted an
    edit after review (stage E)."""
    if service_request.service == Service.REFUND:
        return refunds.can_change(user, service_request)
    if service_request.submitted_by_id != user.pk:
        return False
    if service_request.status == Status.SENT_BACK:
        return True  # sent back from the head of Operations' review or an approval (2026-12-18)
    if service_request.status not in ServiceRequest.THROUGH_STATUSES:
        return False
    if _holds_change(service_request):
        return False
    if service_request.edit_status == ServiceRequest.EditStatus.GRANTED:
        return service_request.edit_kind == ServiceRequest.EditKind.EDIT
    return service_request.review_status == ServiceRequest.ReviewStatus.CHANGES_REQUESTED


def cancel(service_request, *, user, reason, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this request can cancel it.')
        if service_request.status not in ServiceRequest.OPEN_STATUSES:
            raise Conflict(f'This request is {service_request.get_status_display().lower()} and cannot be cancelled.')
        if service_request.service == Service.REFUND and service_request.status in ServiceRequest.THROUGH_STATUSES:
            raise Conflict('This refund has been approved, so it can no longer be cancelled.')
        if service_request.review_status == ServiceRequest.ReviewStatus.REVIEWED or service_request.reviewed_at:
            raise Conflict(
                'This transaction has been reviewed, so it can no longer be cancelled. '
                'Ask to edit it if it needs to change.'
            )
        if refunds.live_refunds(service_request).exists():
            raise Conflict('This transaction has a refund request. Cancel the refund before cancelling it.')
        _drop_held_change(service_request)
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
        # Confirmed money goes back through a refund (2026-12-21).
        and not payments.any_confirmed(service_request)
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
        if payments.any_confirmed(service_request):
            raise Conflict(
                'Tourism Accounts has confirmed a payment on this transaction, so it can no longer be voided. '
                'Make a refund request to give the money back.'
            )
        _drop_held_change(service_request)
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


def comment(service_request, *, user, text, urgent=False, request=None):
    """A comment on the request's history, by anyone who can see it, at any
    time. It cannot be changed or removed. Everyone involved in the request and
    earlier commenters are told in the portal and by push. An urgent comment
    (2026-12-18) is also emailed (group addresses as in mailing.py; never to
    the commenter's own address)."""
    event = RequestEvent.objects.create(
        request=service_request, actor=user, action=RequestEvent.Action.COMMENTED, note=text, urgent=urgent,
    )
    log_audit(
        action=AuditAction.SERVICE_REQUEST_COMMENTED, request=request, actor_user=user,
        target_type='service_request', target_id=service_request.id,
        metadata={
            'reference': service_request.reference, 'title': service_request.title, 'event_id': str(event.id),
            'urgent': urgent,
        },
    )
    earlier = RequestEvent.objects.filter(
        request=service_request, action=RequestEvent.Action.COMMENTED,
    ).exclude(pk=event.pk).values_list('actor_id', flat=True)
    User = type(user)
    people = set(User.objects.filter(pk__in={service_request.submitted_by_id, *earlier} - {None}, is_active=True))
    people |= set(involved(service_request))
    people |= set(access.salespeople_of(service_request))
    people.discard(user)
    # Only those who can still open it (an earlier commenter may have moved on; audit 2026-12-09 I-5).
    people = [
        person for person in people
        if ServiceRequest.objects.filter(access.visible_condition(person), pk=service_request.pk).exists()
    ]
    preview = text if len(text) <= 140 else f'{text[:139]}…'
    body = f'{display_name(user)} commented on {service_request.reference}' + (' (urgent)' if urgent else '') + f': {preview}'
    for person in people:
        create_notification(
            recipient=person, actor=user, notification_type='service_request_commented',
            title=service_request.title, body=body,
            link_url=f'/service-requests/requests/{service_request.id}',
            payload={
                'request_id': str(service_request.id), 'reference': service_request.reference, 'event': 'commented',
                'urgent': urgent,
            },
        )
    if urgent:
        # Only those who acted on it (2026-12-22).
        doers = acted(service_request)
        emailed = [person for person in people if person in doers]
        mailing.send(
            mailing.addresses(emailed, actor=user),
            subject=f'Urgent comment: {service_request.title}',
            context={
                **email_context(service_request), 'heading': 'Urgent comment',
                'message': f'{display_name(user)} commented on {service_request.reference}: {text}',
            },
        )
    return event


def involved(service_request):
    """Everyone with a part in the request: those told when it was submitted
    (and, once it went to approval, the approvers), its reviewers, and Tourism
    Accounts once it has been reviewed. For a refund, everyone it has reached."""
    service = service_request.service
    if service == Service.REFUND:
        people = set(refunds.recipients(service_request, 'cancelled'))
    else:
        people = set(recipients(service_request, 'cancelled'))
    people |= set(access.users_for(service, Audience.Purpose.REVIEW))
    if service_request.review_status == ServiceRequest.ReviewStatus.REVIEWED:
        people |= set(review.accounts())
    people.add(service_request.submitted_by)
    return [person for person in people if person.is_active]


# Changes asked for by the reviewer -------------------------------------------

DETAIL_LABELS = {
    Service.TICKET: [
        ('party_type', 'Client or affiliate'), ('passengers', 'Passengers'), ('airline', 'Airline'), ('pnr', 'PNR'),
        ('departure_date', 'Departure date'), ('return_date', 'Return date'), ('route', 'Route'), ('flights', 'Flights'),
        ('vendor', 'Vendor'), ('published_fare', 'Published fare'), ('net_commission', 'Net commission'),
        ('commission_given', 'Commission given'), ('balance_commission', 'Balance commission'),
    ],
    Service.VISA: [('applicants', 'Applicants'), ('country', 'Country'), ('visa_type', 'Visa type'), ('vendor', 'Vendor')],
    Service.HOTEL: [
        ('guests', 'Guests'), ('check_in', 'Check-in'), ('check_out', 'Check-out'), ('hotel_name', 'Hotel'),
        ('location', 'Location'), ('room_type', 'Room type'), ('vendor', 'Vendor'),
    ],
    Service.OTHER: [
        ('beneficiaries', 'People'), ('service_type', 'Service type'), ('provider', 'Service provider'), ('service_date', 'Service date'),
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
    if isinstance(value, list) and value and isinstance(value[0], dict):
        return flights_text(value)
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
            ('Client approval document', approval_names(service_request)),
            ('Payment evidence', evidence_names(service_request)),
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
            label = f'{component.get_kind_display()} {component.position + 1}'
            rows.append((
                label,
                f'{component_summary(component)} · selling {component.selling_price:,.2f} · '
                f'cost {component.cost_price:,.2f}{foreign}',
            ))
            rows += _people_rows(component.participant_prices, f'{label}: ', service_request.pricing_currency)
    if details is not None and service_request.service == Service.TICKET:
        rows += [
            ('Discount currency', details.discount_currency),
            ('Discount rate', _rate_text(details.discount_rate)),
            ('Published fare (in discount currency)', details.foreign_published_fare),
            ('Net commission (in discount currency)', details.foreign_net_commission),
            ('Commission given (in discount currency)', details.foreign_commission_given),
        ]
    rows += _people_rows(service_request.participant_prices, '', service_request.pricing_currency)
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
        ('Payment evidence', evidence_names(service_request)),
        ('Why it was part paid', service_request.part_payment_reason),
        ('Charged to the client', service_request.requested_amount),
    ]
    return [(label, _text(value)) for label, value in rows]


def _people_rows(people, prefix, pricing_currency):
    """Each person's prices, one row each, for the history of changes."""
    rows = []
    for position, person in enumerate(people or []):
        parts = []
        if person.get('published_fare') is not None:
            parts.append(
                f"fare {_amount(person['published_fare'])} · net {_amount(person.get('net_commission'))} · "
                f"given {_amount(person.get('commission_given'))}"
            )
        if person.get('foreign_selling_price') is not None:
            parts.append(
                f"{pricing_currency} selling {_amount(person['foreign_selling_price'])} · "
                f"{pricing_currency} cost {_amount(person.get('foreign_cost_price'))}"
            )
        parts.append(f"selling {_amount(person.get('selling_price'))} · cost {_amount(person.get('cost_price'))}")
        rows.append((f"{prefix}{position + 1}. {person.get('name', '')}", ' · '.join(parts)))
    return rows


def _amount(text):
    return '-' if text is None else f'{Decimal(text):,.2f}'


def changes_between(before, after):
    """[[label, old, new], ...] for the rows that differ (rows only on one side included)."""
    old, new = dict(before), dict(after)
    labels = [label for label, _value in after] + [label for label, _value in before if label not in new]
    return [[label, old.get(label, ''), new.get(label, '')] for label in labels if old.get(label, '') != new.get(label, '')]


class _NeedsApproval(Exception):
    """Raised inside `_apply_change` to roll the change back and hold it instead."""

    def __init__(self, changes, note):
        super().__init__(note)
        self.changes = changes
        self.note = note


def resubmit(service_request, data, *, user, names, raw=None, request=None):
    """Save the submitter's changes after the reviewer asked for them, or an
    edit after review, and send it back for review.

    Everything can change except the service, cash or credit, and the credit
    client. If the amount charged to a credit client changes, the old amount is
    given back and the new one charged. A change that takes the client over its
    limit (or, cash, leaves more owed than was approved) is not applied: it is
    held for the two approvals and the transaction stands as it was until then
    (see `HeldChange`). `raw`: the form as sent, kept with a held change.
    """
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this request can change it.')
        if _holds_change(service_request):
            raise Conflict('A change to this transaction is already waiting for approval.')
        if not can_resubmit(user, service_request):
            raise Conflict(
                'This request can be changed only after the reviewer asks for changes or sends it back, '
                'or once the reviewer grants an edit you asked for.'
            )
        if service_request.status == Status.SENT_BACK:
            _check_unchangeable(service_request, data)
            if data.get('client_token'):
                service_request.change_token = data['client_token']
                service_request.save(update_fields=['change_token'])
            return _resubmit_sent_back(service_request, data, user=user, names=names, request=request)
        # An edit (stage E; before its review too since 2026-12-18): one round, then it is reviewed (again).
        editing = service_request.edit_status == ServiceRequest.EditStatus.GRANTED
        _check_unchangeable(service_request, data)
        if data.get('client_token'):
            service_request.change_token = data['client_token']
            service_request.save(update_fields=['change_token'])
        try:
            with transaction.atomic():
                changes, moves = _apply_change(service_request, data, user=user, names=names, editing=editing)
        except _NeedsApproval as held:
            return _hold_change(
                service_request.pk, raw, held, user=user, editing=editing and _was_reviewed(service_request),
                request=request,
            )
        # Edited once it had been reviewed: Accounts may already have it (an edit
        # before its first review is just reviewed, 2026-12-18).
        after_review = editing and _was_reviewed(service_request)

        RequestEvent.objects.create(
            request=service_request, actor=user, changes=changes,
            action=RequestEvent.Action.EDITED if editing else RequestEvent.Action.RESUBMITTED,
        )
        _audit(
            service_request,
            AuditAction.SERVICE_REQUEST_EDITED if editing else AuditAction.SERVICE_REQUEST_RESUBMITTED,
            request, user, utilization=moves[-1] if moves else None, changes=changes,
            **({'given_back': moves[0]} if len(moves) > 1 else {}),
        )
        if after_review:
            # Accounts may already have been told the day was done: they will be told again.
            ReviewDay.objects.filter(day=service_request.review_day).update(reviewed_notice_at=None)
        notify(service_request, 'edited' if editing else 'resubmitted', actor=user)
        if after_review:
            # A reviewed transaction changed: Accounts, and everyone told when it went through, hear of it.
            notify(service_request, 'edited_after_review', actor=user)
        return service_request


def _was_reviewed(service_request):
    """It has been reviewed at least once (Accounts and the export may have it)."""
    return service_request.reviewed_at is not None


def _resubmit_sent_back(service_request, data, *, user, names, request=None):
    """The submitter's changes to a request sent back from the head of
    Operations' review or an approval (2026-12-18). Nothing was charged to a
    credit client yet. If it still needs approval it starts again at the head
    of Operations' review; if not (the over-limit amount was lowered, or the
    cash is now paid in full) it goes through like a new submission."""
    changes, _moves = _apply_change(service_request, data, user=user, names=names, editing=False, sent_back=True)
    needs = (
        data.get('part_paid')
        if service_request.payment_type == ServiceRequest.PaymentType.CASH
        else CreditClient.objects.get(pk=service_request.client_id).available_balance - service_request.requested_amount < 0
    )
    service_request.closed_reason = ''
    moved = None
    if needs:
        service_request.status = Status.PENDING_APPROVAL
        service_request.approval_stage = ServiceRequest.ApprovalStage.REVIEW
        service_request.save()
    else:
        service_request.status = Status.SUBMITTED
        service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
        service_request.review_status = ServiceRequest.ReviewStatus.AWAITING
        service_request.review_day = review.today()
        if service_request.client_id:
            moved = _move_utilization(
                service_request.client_id, service_request.requested_amount,
                currency=service_request.requested_currency, user=user,
                note=f'{service_request.reference} submitted',
            )
            service_request.utilization_applied = True
        service_request.save()
    RequestEvent.objects.create(
        request=service_request, actor=user, changes=changes, action=RequestEvent.Action.RESUBMITTED,
    )
    RequestEvent.objects.create(
        request=service_request, actor=user,
        action=RequestEvent.Action.SENT_FOR_APPROVAL if needs else RequestEvent.Action.SUBMITTED,
        note=(
            _approval_note(service_request) + " The head of Operations reviews it before the approvals."
            if needs else 'It no longer needs approval: it went through.'
        ),
    )
    _audit(
        service_request, AuditAction.SERVICE_REQUEST_RESUBMITTED, request, user, changes=changes, utilization=moved,
        sent_back=True,
    )
    notify(service_request, 'resubmitted' if needs else 'submitted', actor=user)
    return service_request


def _apply_change(service_request, data, *, user, names, editing, approved_by=None, sent_back=False):
    """Apply a checked change to the locked request and save it, back in the
    review. Raises _NeedsApproval when it needs the two approvals (never when
    `approved_by` is given: it was approved). Returns (changes, utilization moves)."""
    service = service_request.service
    mover = approved_by or user
    before = snapshot(service_request)
    owed_before = payments.owed_in_naira(service_request)
    paid_before = (*payments.as_paid(service_request), service_request.evidence_key)
    evidence, extras = check_files(
        data.get('evidence'), data.get('extra_evidence'), lambda item: _check_evidence(item, user, service_request),
    )
    recheck_files([evidence, *(extras or [])], user=user, own=service_request)
    save_extra_files(service_request, EvidenceFile.Kind.EVIDENCE, extras)
    if evidence and evidence['object_key'] != service_request.evidence_key:
        service_request.evidence_key = evidence['object_key']
        service_request.evidence_name = evidence['file_name'][:255]
        service_request.evidence_type = evidence['content_type']
        service_request.evidence_size = evidence['size']

    service_request.title = request_title(service, data['client_name'], names, data['selling_price'])
    service_request.party_type = data['party_type']
    service_request.client_name = data['client_name']
    service_request.participant_prices = data.get('participant_prices')
    for field in ('selling_price', 'cost_price', 'revenue'):
        setattr(service_request, field, data[field])
    for field in ('amount_paid', *REQUEST_CURRENCY_FIELDS):
        setattr(service_request, field, data.get(field))
    if (*payments.as_paid(service_request), service_request.evidence_key) != paid_before:
        # The payment made at submission changed: Tourism Accounts confirms it (again).
        _set_check(service_request, payments.Confirmation.WAITING)
    service_request.part_payment_reason = data.get('part_payment_reason') or ''
    pay_by = data.get('pay_by') if data.get('part_paid') else None
    if pay_by is None and (payments.balance(service_request)[1] or 0) > 0:
        # Still owed because Accounts did not receive a payment: its day stays (audit 2026-12-21 S-3).
        pay_by = service_request.pay_by
    if pay_by != service_request.pay_by:
        service_request.pay_by = pay_by
        service_request.pay_by_reminded_on = None
    if service_request.payment_type == ServiceRequest.PaymentType.CASH:
        service_request.cash_client_id = _pk(data.get('cash_client'))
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

    # Refunds already made must still fit in what the client paid (audit 2026-12-09 M-1).
    if service_request.status in ServiceRequest.THROUGH_STATUSES and refunds.live_refunds(service_request).exists():
        figures = refunds.standing(service_request, confirmed_only=False)
        if figures['refunded'] > figures['paid']:
            raise ValidationError({'selling_price': [
                f"{refunds.label(figures['refunded'], figures['currency'])} has already been refunded or is being "
                f"refunded, more than this change leaves paid ({refunds.label(figures['paid'], figures['currency'])})."
            ]})

    def changes_now():
        fresh = ServiceRequest.objects.select_related(
            'relationship_manager', 'referrer', *DETAILS_RELATION.values(),
        ).prefetch_related('components').get(pk=service_request.pk)
        return changes_between(before, snapshot(fresh))

    moves = []
    if sent_back:
        # Nothing was charged: only what it would take is worked out again (the caller decides).
        if service_request.payment_type == ServiceRequest.PaymentType.CREDIT:
            client = CreditClient.objects.select_for_update().get(pk=service_request.client_id)
            if client.currency != service_request.requested_currency:
                raise Conflict(
                    f"This request is in {service_request.requested_currency} but the client's currency is now "
                    f'{client.currency}. Cancel it and make a new one.'
                )
            service_request.requested_amount = charged_amount(client, data)
            service_request.credit_limit_at_submit = client.credit_limit
            service_request.utilization_at_submit = client.credit_utilization
        payments.refresh_balance(service_request, save=False)
        service_request.save()
        return changes_now(), moves
    if service_request.payment_type == ServiceRequest.PaymentType.CREDIT:
        pending, moves = _recharge(service_request, data, mover, approved=approved_by is not None)
        if pending:
            service_request.save()
            raise _NeedsApproval(changes_now(), 'The changed amount takes the client over its credit limit.')
    elif (
        approved_by is None and data.get('part_paid')
        and payments.owed_in_naira(service_request) > owed_before
    ):
        service_request.save()
        raise _NeedsApproval(changes_now(), 'More is now owed than was approved on this part payment.')
    payments.refresh_balance(service_request, save=False)

    service_request.review_status = ServiceRequest.ReviewStatus.AWAITING
    service_request.review_note = ''
    if editing:
        service_request.edit_status = ServiceRequest.EditStatus.NONE
        service_request.edit_kind = ServiceRequest.EditKind.NONE
        service_request.edit_reason = ''
        if _was_reviewed(service_request):
            service_request.edited_after_review = True
    service_request.save()
    return changes_now(), moves


def _holds_change(service_request):
    """A change to this transaction is waiting for approval."""
    return (
        service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.approval_stage != ServiceRequest.ApprovalStage.NONE
    )


def _storable(raw):
    """The form as sent, as JSON, without what only matters on the first try."""
    data = json.loads(json.dumps(dict(raw or {}), cls=DjangoJSONEncoder))
    for key in ('check_only', 'client_token'):
        data.pop(key, None)
    return data


def _hold_change(pk, raw, held, *, user, editing, request=None):
    """The change was rolled back: keep it for the two approvals. The transaction
    stays as it was (its charge, PNRs, review and exports) until then."""
    service_request = ServiceRequest.objects.select_for_update().get(pk=pk)
    HeldChange.objects.create(
        request=service_request, data=_storable(raw), changes=held.changes, after_review=editing,
        reason=held.note, created_by=user,
    )
    # The head of Operations reviews it before the approvals (2026-12-18).
    service_request.approval_stage = ServiceRequest.ApprovalStage.REVIEW
    service_request.save(update_fields=['approval_stage', 'updated_at'])
    RequestEvent.objects.create(
        request=service_request, actor=user, action=RequestEvent.Action.SENT_FOR_APPROVAL, changes=held.changes,
        note=f'{held.note} The change needs approval; until then the transaction stays as it was.',
    )
    _audit(
        service_request,
        AuditAction.SERVICE_REQUEST_EDITED if editing else AuditAction.SERVICE_REQUEST_RESUBMITTED,
        request, user, changes=held.changes, held_for_approval=True,
    )
    notify(service_request, 'change_approval_needed', actor=user, note=held.note)
    return service_request


def _validated_change(service_request, held):
    """The held form, checked again by the same rules as when it was made."""
    from .validation import SERIALIZERS

    serializer = SERIALIZERS[service_request.service](
        data=held.data, context={'editing': service_request, 'made_on': timezone.localdate(held.created_at)},
    )
    if not serializer.is_valid():
        raise Conflict(
            f'This change can no longer be saved as it was made: {_first_message(serializer.errors)} '
            'Send it back so the submitter can make it again.'
        )
    data = serializer.validated_data
    _check_unchangeable(service_request, data)
    if service_request.service == Service.TICKET:
        check_pnr_free(data['pnr'], editing=service_request)
    names = data.get(serializer.names_field, []) if serializer.names_field else []
    return data, names


# Edit after review (stage E) --------------------------------------------------
#
# The submitter asks, the reviewer (head of Operations) grants or declines, then
# the submitter makes one edit through `resubmit` and it is reviewed again. A
# later payment (stage F) is no longer asked for (2026-12-21): see `add_payment`.

Kind = ServiceRequest.EditKind

ASK = {
    # kind: (events asked, granted, declined; audit actions asked, granted, declined; notice events)
    Kind.EDIT: (
        (RequestEvent.Action.EDIT_REQUESTED, RequestEvent.Action.EDIT_GRANTED, RequestEvent.Action.EDIT_DECLINED),
        (AuditAction.SERVICE_REQUEST_EDIT_REQUESTED, AuditAction.SERVICE_REQUEST_EDIT_GRANTED,
         AuditAction.SERVICE_REQUEST_EDIT_DECLINED),
        ('edit_requested', 'edit_granted', 'edit_declined'),
    ),
}


def _may_ask(user, service_request, *, before_review=False):
    """The submitter, once the transaction is reviewed (or, `before_review`,
    while it awaits review), with nothing else asked for or granted and no
    change waiting for approval."""
    reviewed = (ServiceRequest.ReviewStatus.REVIEWED,)
    if before_review:
        reviewed += (ServiceRequest.ReviewStatus.AWAITING,)
    return (
        service_request.submitted_by_id == user.pk
        and service_request.service != Service.REFUND
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.review_status in reviewed
        and service_request.edit_status == ServiceRequest.EditStatus.NONE
        and not _holds_change(service_request)
    )


def can_request_edit(user, service_request):
    """Before its review too (2026-12-18): the head of Operations grants it."""
    return _may_ask(user, service_request, before_review=True)


def can_add_payment(user, service_request):
    """The submitter, on a reviewed cash transaction that still owes something,
    without asking first (2026-12-21); one at a time: not while an earlier
    payment waits for Tourism Accounts to confirm it."""
    return (
        _may_ask(user, service_request)
        and service_request.payment_type == ServiceRequest.PaymentType.CASH
        and service_request.balance_due is not None
        and service_request.balance_due > 0
        and not payments.waiting(service_request)
    )


def payment_refusal(service_request):
    if service_request.payment_type != ServiceRequest.PaymentType.CASH or service_request.service == Service.REFUND:
        return 'Payments are added on cash transactions only.'
    if service_request.status not in ServiceRequest.THROUGH_STATUSES:
        return f'This request is {service_request.get_status_display().lower()}, so no payment can be added.'
    if service_request.edit_status != ServiceRequest.EditStatus.NONE:
        return 'An edit of this transaction was asked for: finish it first.'
    if _holds_change(service_request):
        return 'A change to this transaction is waiting for approval.'
    if service_request.review_status != ServiceRequest.ReviewStatus.REVIEWED:
        return 'A payment can be added once the head of Operations has reviewed the transaction.'
    if payments.waiting(service_request):
        return 'Tourism Accounts must confirm the last payment before another is added.'
    return 'Nothing is owed on this transaction.'


def edit_deciders(service_request):
    """Who grants or declines an edit asked for: the reviewers (the
    head of Operations). When their backup asked, the head of Operations
    decides. When the reviewer asked, nobody decides their own: the
    line manager of their department (the Tourism manager) does, or the final
    approvers (the ED) if it has none (audit 2026-12-09 M-3)."""
    submitter = service_request.submitted_by
    service = service_request.service
    reviewers = [person for person in access.users_for(service, Audience.Purpose.REVIEW) if person.is_active]
    if not access.can_review(submitter, service):
        return reviewers
    # Backups of the supervisors who review this service, not of other units (audit 2026-12-21 S-14).
    backing = SupervisorBackup.objects.filter(is_active=True, unit__in=Audience.objects.filter(
        service=service, purpose=Audience.Purpose.REVIEW, kind=Audience.Kind.UNIT_SUPERVISOR, is_active=True,
    ).values('unit'))
    if backing.filter(person=submitter).exists():
        # The head of Operations' backup asked: the head of Operations decides
        # (2026-12-21), not another backup.
        backups = set(backing.values_list('person_id', flat=True))
        heads = [person for person in reviewers if person.pk != submitter.pk and person.pk not in backups]
        if heads:
            return heads
    profile = getattr(submitter, 'staff_profile', None)
    department = profile.department if profile else None
    manager = department.line_manager if department and department.is_active else None
    if manager is not None and manager.is_active and manager.pk != submitter.pk:
        return [manager]
    return [
        person for person in access.users_for(service, Audience.Purpose.FINAL_APPROVAL)
        if person.is_active and person.pk != submitter.pk
    ]


def can_decide_edit(user, service_request):
    """Whether this user grants or declines what was asked (see `edit_deciders`)."""
    if (
        service_request.edit_status != ServiceRequest.EditStatus.REQUESTED
        or service_request.status not in ServiceRequest.THROUGH_STATUSES
        or service_request.submitted_by_id == user.pk
    ):
        return False
    if not access.can_review(service_request.submitted_by, service_request.service):
        return access.can_review(user, service_request.service)
    return any(person.pk == user.pk for person in edit_deciders(service_request))


def request_edit(service_request, *, user, reason, request=None):
    return _ask(service_request, user=user, kind=Kind.EDIT, reason=reason, request=request)


def _ask(service_request, *, user, kind, reason, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied(
                'Only the person who submitted this transaction can ask to edit it.'
            )
        if not can_request_edit(user, service_request):
            raise Conflict(_ask_refusal(service_request))
        service_request.edit_status = ServiceRequest.EditStatus.REQUESTED
        service_request.edit_kind = kind
        service_request.edit_reason = reason
        service_request.save(update_fields=['edit_status', 'edit_kind', 'edit_reason', 'updated_at'])
        events, actions, notices = ASK[kind]
        RequestEvent.objects.create(request=service_request, actor=user, action=events[0], note=reason)
        _audit(service_request, actions[0], request, user, reason=reason)
        notify(service_request, notices[0], actor=user)
        return service_request


def _ask_refusal(service_request):
    if service_request.edit_status == ServiceRequest.EditStatus.REQUESTED:
        return f'An edit has already been asked for. {_deciders_label(service_request)} grants or declines it.'
    if service_request.edit_status == ServiceRequest.EditStatus.GRANTED:
        return 'An edit has already been granted: make it first.'
    if service_request.status not in ServiceRequest.THROUGH_STATUSES:
        return f'This request is {service_request.get_status_display().lower()} and cannot be changed.'
    if _holds_change(service_request):
        return 'A change to this transaction is waiting for approval.'
    return 'The reviewer asked for changes: make them with "Make the changes".'


def _deciders_label(service_request):
    if not access.can_review(service_request.submitted_by, service_request.service):
        return 'The head of Operations'
    names = [display_name(person) for person in edit_deciders(service_request)]
    return ', '.join(names) if names else 'Another approver'


def grant_edit(service_request, *, user, request=None):
    return _decide_edit(service_request, user=user, grant=True, request=request)


def decline_edit(service_request, *, user, reason, request=None):
    return _decide_edit(service_request, user=user, grant=False, reason=reason, request=request)


def _decide_edit(service_request, *, user, grant, reason='', request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id == user.pk:
            raise PermissionDenied(
                'You cannot grant or decline what you asked for yourself. '
                f'{_deciders_label(service_request)} decides it.'
            )
        if service_request.edit_status != ServiceRequest.EditStatus.REQUESTED or (
            service_request.status not in ServiceRequest.THROUGH_STATUSES
        ):
            raise Conflict('Nothing is waiting to be granted or declined on this transaction.')
        if not can_decide_edit(user, service_request):
            raise PermissionDenied(f'Only {_deciders_label(service_request).lower()} grants or declines this.')
        kind = Kind.EDIT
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


def check_pay_by(service_request, data):
    """A later payment that still leaves something owed needs the new day the
    client will pay (2026-12-18). Returns what is owed after it, in Naira."""
    from .validation import pay_by_problem

    after = list(service_request.payments.all()) + [RequestPayment(
        request=service_request, amount=data['amount'], currency=data.get('currency') or '',
        foreign_amount=data.get('foreign_amount'),
    )]
    _status, due, _currency = payments.balance(service_request, after)
    if due is not None and due > 0:
        problem = pay_by_problem(data.get('pay_by'))
        if problem:
            raise ValidationError({'pay_by': [problem]})
    return due


def add_payment(service_request, data, *, user, request=None):
    """Record a later payment with its proof (without asking first, 2026-12-21).
    The transaction is then reviewed again, then Tourism Accounts confirms it."""
    evidence, extras = check_files(data['evidence'], data.get('extra_evidence') or [], lambda item: check_new_proof(item, user))
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this transaction can add a payment.')
        if not can_add_payment(user, service_request):
            raise Conflict(payment_refusal(service_request))
        recheck_files([evidence, *extras])
        still_owed = check_pay_by(service_request, data)
        try:
            with transaction.atomic():
                payment = RequestPayment.objects.create(
                    request=service_request, amount=data['amount'], currency=data.get('currency') or '',
                    rate=data.get('rate'), foreign_amount=data.get('foreign_amount'),
                    evidence_key=evidence['object_key'], evidence_name=evidence['file_name'][:255],
                    evidence_type=evidence['content_type'], evidence_size=evidence['size'], recorded_by=user,
                    # A token already used here (a form kept open for a second payment) is not kept again.
                    client_token=None if service_request.payments.filter(client_token=data.get('client_token')).exists()
                    else data.get('client_token'),
                )
                save_extra_files(service_request, EvidenceFile.Kind.PAYMENT, extras, payment=payment)
        except IntegrityError:
            raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
        payments.refresh_balance(service_request, save=False)
        if still_owed is not None and still_owed > 0 and data.get('pay_by') != service_request.pay_by:
            service_request.pay_by = data['pay_by']
            service_request.pay_by_reminded_on = None
        service_request.edit_status = ServiceRequest.EditStatus.NONE
        service_request.edit_kind = Kind.NONE
        service_request.edit_reason = ''
        service_request.review_status = ServiceRequest.ReviewStatus.AWAITING
        service_request.review_note = ''
        service_request.save()
        described = payments.describe(payment.amount, payment.currency, payment.rate, payment.foreign_amount)
        RequestEvent.objects.create(
            request=service_request, actor=user, action=RequestEvent.Action.PAYMENT_ADDED,
            note=f'{described} received. ' + _balance_text(service_request) + (
                f' The client will pay the rest by {service_request.pay_by:%d %b %Y}.'
                if service_request.balance_due and service_request.balance_due > 0 and service_request.pay_by else ''
            ),
        )
        _audit(
            service_request, AuditAction.SERVICE_REQUEST_PAYMENT_ADDED, request, user,
            payment_id=str(payment.id), amount=f'{payment.amount:.2f}', currency=payment.currency,
            foreign_amount=f'{payment.foreign_amount:.2f}' if payment.foreign_amount is not None else None,
            payment_status=service_request.payment_status,
        )
        # Accounts may already have been told the day was done: they will be told again.
        ReviewDay.objects.filter(day=service_request.review_day).update(reviewed_notice_at=None)
        notify(service_request, 'payment_added', actor=user, note=described)
        return service_request


def _set_check(item, confirmation, user=None, reason=''):
    """Set (not save) Tourism Accounts' answer on a payment."""
    item.payment_confirmation = confirmation
    item.payment_checked_by = user
    item.payment_checked_at = timezone.now() if user else None
    item.payment_refusal = reason


CHECK_FIELDS = ['payment_confirmation', 'payment_checked_by', 'payment_checked_at', 'payment_refusal']


def can_confirm_payment(user, service_request):
    """Tourism Accounts, once the head of Operations reviewed the transaction,
    while a payment on it waits. Never on their own transaction."""
    return (
        service_request.submitted_by_id != user.pk
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.review_status == ServiceRequest.ReviewStatus.REVIEWED
        and access.can_confirm_payments(user, service_request.service)
        and bool(payments.waiting(service_request))
    )


def confirm_payment(service_request, *, user, payment=None, amount, request=None):
    """Tourism Accounts confirms that a payment arrived (2026-12-21)."""
    return _check_payment(service_request, user=user, payment=payment, amount=amount, received=True, request=request)


def payment_not_received(service_request, *, user, payment=None, amount, reason, request=None):
    """It did not arrive: it stays in the history but no longer counts, so it is owed again."""
    return _check_payment(
        service_request, user=user, payment=payment, amount=amount, received=False, reason=reason, request=request,
    )


def _check_payment(service_request, *, user, payment, amount, received, reason='', request=None):
    """`payment`: a later payment's id, None for the one made at submission.
    `amount`: in Naira as the user saw it."""
    with transaction.atomic():
        service_request = _locked(service_request)
        if not access.can_confirm_payments(user, service_request.service):
            raise PermissionDenied('Only Tourism Accounts confirms payments.')
        if service_request.submitted_by_id == user.pk:
            raise PermissionDenied('You cannot confirm a payment on your own transaction.')
        waiting = payments.waiting(service_request)
        if service_request.status in ServiceRequest.THROUGH_STATUSES and waiting and (
            service_request.review_status != ServiceRequest.ReviewStatus.REVIEWED
        ):
            raise Conflict('The head of Operations reviews this transaction before its payment is confirmed.')
        wanted = payment or service_request.pk
        item = next((each for each in waiting if each.pk == wanted), None)
        if item is None or not can_confirm_payment(user, service_request):
            raise Conflict('This payment is not waiting to be confirmed.')
        naira, currency, rate, typed = payments.as_paid(item)
        if naira != amount:
            raise Conflict('This payment has changed since you opened it. Refresh the page and check it again.')
        _set_check(
            item, payments.Confirmation.CONFIRMED if received else payments.Confirmation.NOT_RECEIVED, user, reason,
        )
        item.save(update_fields=CHECK_FIELDS)
        service_request = ServiceRequest.objects.get(pk=service_request.pk)
        payments.refresh_balance(service_request)
        if not received and service_request.pay_by is None and (service_request.balance_due or 0) > 0:
            # Owed again with no day to pay by: today, so it is overdue from tomorrow and the
            # Monday reminder lists it (2026-12-21). Not in today's "due today" reminder.
            service_request.pay_by = service_request.pay_by_reminded_on = review.today()
            service_request.save(update_fields=['pay_by', 'pay_by_reminded_on', 'updated_at'])
        described = payments.describe(naira, currency, rate, typed)
        note = f'{described}. {_balance_text(service_request)}' if received else f'{described}: {reason}'
        RequestEvent.objects.create(
            request=service_request, actor=user, note=note,
            action=RequestEvent.Action.PAYMENT_CONFIRMED if received else RequestEvent.Action.PAYMENT_NOT_RECEIVED,
        )
        _audit(
            service_request,
            AuditAction.SERVICE_REQUEST_PAYMENT_CONFIRMED if received else AuditAction.SERVICE_REQUEST_PAYMENT_NOT_RECEIVED,
            request, user, payment_id=str(payment) if payment else 'submission', amount=f'{naira:.2f}', currency=currency,
            foreign_amount=f'{typed:.2f}' if typed is not None else None,
            payment_status=service_request.payment_status, **({} if received else {'reason': reason}),
        )
        if refunds.live_refunds(service_request).exists():
            # More is confirmed than when it was refunded: "Refunded" may now be "Partly refunded".
            refunds.refresh_original(service_request, user=user)
        notify(service_request, 'payment_confirmed' if received else 'payment_not_received', actor=user, note=note)
        return service_request


def tell_payments_to_confirm(reviewed, user):
    """Just reviewed: tell Tourism Accounts of the cash payments to confirm. A
    whole day reviewed at once is one notice, not one per transaction."""
    waiting = [service_request for service_request in reviewed if payments.waiting(service_request)]
    if len(waiting) == 1:
        [service_request] = waiting
        owed = [payments.describe(*payments.as_paid(item)) for item in payments.waiting(service_request)]
        notify(service_request, 'payment_to_confirm', actor=user, note=' and '.join(owed))
        return
    groups = {}
    for service_request in waiting:
        people = frozenset(access.users_for(service_request.service, Audience.Purpose.ACCOUNTS))
        groups.setdefault(people, []).append(service_request)
    for people, items in groups.items():
        tell(
            people, event='payments_to_confirm', heading='Payments to confirm',
            title=f'{len(items)} transactions have payments to confirm',
            body=f'{display_name(user)} reviewed {len(items)} cash transactions. Check that each payment arrived, '
                 'then confirm it or mark it not received.',
            link_url='/service-requests/payments', payload={'event': 'payments_to_confirm', 'count': len(items)},
            button_label='Open the payments',
        )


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


def remind_unpaid_balances():
    """Mondays at 9am: one list (in the portal and by email; stage F) of the
    cash transactions whose payment is OVERDUE (still owing, past the day the
    client said it would pay; 2026-12-18), to each submitter (their own), the
    service's reviewers (the head of Operations), Tourism Accounts and
    Internal Control (every one). Transactions with no date given (part paid
    before 2026-12-18) are not overdue, so not listed."""
    overdue = payments.unpaid().filter(pay_by__lt=review.today())
    return _send_payment_list(
        overdue, title='Overdue payments', notification_type='service_request_unpaid_balances',
        event='unpaid_balances', link='/service-requests/requests?payment_status=overdue',
        summary=lambda count: f'{count} transaction{"s" if count != 1 else ""} {"are" if count != 1 else "is"} '
                              'past the day the client said it would pay: ',
        message='The clients said they would pay these by now. Follow them up, and add each payment as it comes in.',
    )


def remind_payments_due():
    """Daily at 9am (2026-12-18): the cash transactions the client said it would
    pay today, to the same people as the Monday list. Each is reminded once on
    its day."""
    today = review.today()
    due = payments.unpaid().filter(pay_by=today).exclude(pay_by_reminded_on=today)
    ids = list(due.values_list('pk', flat=True))
    told = _send_payment_list(
        ServiceRequest.objects.filter(pk__in=ids), title='Payments due today',
        notification_type='service_request_payment_due', event='payments_due',
        link='/service-requests/requests?payment_status=due_today',
        summary=lambda count: f'{count} client{"s" if count != 1 else ""} said {"they" if count != 1 else "it"} '
                              'would pay today: ',
        message='The clients said they would pay these today. Add each payment as it comes in.',
    )
    ServiceRequest.objects.filter(pk__in=ids).update(pay_by_reminded_on=today)
    return told


def _send_payment_list(items, *, title, notification_type, event, link, summary, message):
    """One list per person (in the portal) and per address (by email) of these
    cash transactions: each submitter gets their own, the service's reviewers,
    Tourism Accounts and Internal Control get every one. Returns how many people."""
    office = set(review.accounts()) | set(access.users_for(Service.REFUND, Audience.Purpose.RECOMMEND))
    reviewers = {}
    owed = {}
    # Emailed: not the reviewers' backups, only the main ones (2026-12-22).
    emailed = set(office)
    for service_request in items.select_related('submitted_by').order_by('pay_by', 'created_at'):
        service = service_request.service
        if service not in reviewers:
            everyone = set(access.users_for(service, Audience.Purpose.REVIEW))
            reviewers[service] = (everyone, main_of(everyone, service, Audience.Purpose.REVIEW))
        everyone, main = reviewers[service]
        emailed |= {service_request.submitted_by} | main
        for person in {service_request.submitted_by} | everyone | office:
            if person.is_active:
                owed.setdefault(person, []).append(service_request)

    def row(item):
        return (
            item.reference,
            f'{_owed_label(item)} owed by {item.client_name} ({item.get_payment_status_display().lower()}), '
            f'to be paid by {_pay_by_label(item)}',
        )

    by_address = {}
    for person, entries in owed.items():
        body = summary(len(entries)) + '; '.join(f'{reference}: {text}' for reference, text in map(row, entries))
        create_notification(
            recipient=person, actor=None, notification_type=notification_type,
            title=title, body=body[:1000], link_url=link,
            payload={'event': event, 'count': len(entries)}, send_push=False,
        )
        # One email per address: a group mailbox gets everything its people would (2026-12-18).
        if person not in emailed:
            continue
        for address, name in mailing.addresses([person]).items():
            entry = by_address.setdefault(address, {'name': name, 'items': {}})
            for item in entries:
                entry['items'][item.pk] = item
    for address, entry in by_address.items():
        entries = sorted(entry['items'].values(), key=lambda item: (item.pay_by, item.created_at))
        count = len(entries)
        mailing.send(
            {address: entry['name']}, subject=f'{title}: {count} transaction{"s" if count != 1 else ""}',
            context={
                'title': title, 'rows': [row(item) for item in entries], 'heading': title, 'message': message,
                'button_label': 'Open the requests', 'link_url': mailing.portal_link(link),
            },
        )
    return len(owed)


def last_rates():
    """The last rate to Naira used for each foreign currency, on a transaction
    or a later payment that was not cancelled, rejected or voided:
    {currency: (rate, when)}. The forms warn when a typed rate is far from it
    (a typo such as 15,000 for 1,500; audit 2026-12-09 I-2)."""
    from .validation import FOREIGN_CURRENCIES

    live = ServiceRequest.objects.exclude(status__in=CLOSED)
    found = {}
    for currency in FOREIGN_CURRENCIES:
        candidates = [
            live.filter(pricing_currency=currency, pricing_rate__isnull=False)
            .order_by('-created_at').values_list('pricing_rate', 'created_at').first(),
            live.filter(payment_currency=currency, payment_rate__isnull=False)
            .order_by('-created_at').values_list('payment_rate', 'created_at').first(),
            RequestPayment.objects.filter(currency=currency, rate__isnull=False)
            .order_by('-created_at').values_list('rate', 'created_at').first(),
        ]
        candidates = [item for item in candidates if item]
        if candidates:
            found[currency] = max(candidates, key=lambda item: item[1])
    return found


def _owed_label(service_request):
    due, currency = service_request.balance_due, service_request.balance_currency
    if due is None:  # credit
        return ''
    return f'₦{due:,.2f}' if currency == payments.NAIRA else f'{currency} {due:,.2f}'


def _pay_by_label(service_request):
    return f'{service_request.pay_by:%d %b %Y}' if service_request.pay_by else 'no date given'


def _approval_note(service_request):
    if service_request.payment_type == ServiceRequest.PaymentType.CREDIT:
        return 'Over the credit limit: needs approval.'
    return (
        f'Part paid ({_owed_label(service_request)} still owed, to be paid by {_pay_by_label(service_request)}): '
        f'needs approval. {service_request.part_payment_reason}'
    )


def _check_unchangeable(service_request, data):
    if data['payment_type'] != service_request.payment_type:
        raise ValidationError({'payment_type': ['Cash or credit cannot be changed. Cancel the request and start a new one.']})
    if service_request.payment_type == ServiceRequest.PaymentType.CREDIT and (
        data.get('client') is None or data['client'].pk != service_request.client_id
    ):
        raise ValidationError({'client_id': ['The credit client cannot be changed. Cancel the request and start a new one.']})


def _recharge(service_request, data, user, *, approved=False):
    """A changed credit amount: give the old one back and charge the new one.
    Returns (pending, moves): pending when the client cannot cover it and it was
    not approved (the caller then rolls it all back and holds the change)."""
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
    if client.available_balance - requested < 0 and not approved:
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
    if service_request.cash_client_id:
        metadata['cash_client_id'] = str(service_request.cash_client_id)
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
    'approval_needed': ('Review and approval needed', 'service_request_review_needed'),
    'first_approved': ('Final approval needed', 'service_request_approval_needed'),
    'approved': ('Request approved', 'service_request_approved'),
    'rejected': ('Request rejected', 'service_request_rejected'),
    'cancelled': ('Request cancelled', 'service_request_cancelled'),
    'voided': ('Transaction voided', 'service_request_voided'),
    'changes_requested': ('Changes requested', 'service_request_changes_requested'),
    'resubmitted': ('Changed and resubmitted', 'service_request_resubmitted'),
    'edit_requested': ('Edit requested', 'service_request_edit_requested'),
    'edit_granted': ('Edit granted', 'service_request_edit_decided'),
    'edit_declined': ('Edit declined', 'service_request_edit_decided'),
    'edited': ('Edited after review', 'service_request_edited'),
    'edited_after_review': ('Reviewed transaction changed', 'service_request_edited'),
    'payment_added': ('Payment added', 'service_request_payment_added'),
    # Tourism Accounts confirms payments (2026-12-21).
    'payment_to_confirm': ('Payment to confirm', 'service_request_payment_requested'),
    'payments_to_confirm': ('Payments to confirm', 'service_request_payment_requested'),
    'payment_confirmed': ('Payment confirmed', 'service_request_payment_decided'),
    'payment_not_received': ('Payment not received', 'service_request_payment_decided'),
    # A change held for approval (audit 2026-12-09 H-2).
    'change_approval_needed': ('Change to approve', 'service_request_approval_needed'),
    'change_approved': ('Change approved', 'service_request_approved'),
    'change_rejected': ('Change rejected', 'service_request_rejected'),
    # 2026-12-18: the head of Operations sent it on for approval, or it was sent back.
    'review_passed': ('Approval needed', 'service_request_approval_needed'),
    'sent_back': ('Sent back for changes', 'service_request_sent_back'),
    'change_sent_back': ('Change sent back', 'service_request_sent_back'),
    # Refunds (stage G).
    'refund_submitted': ('Refund to review and approve', 'service_request_review_needed'),
    'refund_resubmitted': ('Changed refund to approve', 'service_request_approval_needed'),
    'refund_first_approved': ('Refund to check', 'service_request_refund_to_check'),
    'refund_recommended': ('Refund recommended', 'service_request_approval_needed'),
    'refund_sent_back': ('Refund sent back', 'service_request_refund_sent_back'),
    'refund_to_pay': ('Refund to pay out', 'service_request_refund_to_pay'),
    'refund_paid_out': ('Refund paid out', 'service_request_refund_paid_out'),
    # Not about one request (review.py sends them with `tell`).
    'day_reviewed': ('Day reviewed', 'service_request_day_reviewed'),
    'review_reminder': ('Transactions awaiting review', 'service_request_review_reminder'),
}


def recipients(service_request, event):
    """Who is told of an event (the person who caused it is left out by notify)."""
    service = service_request.service
    if service == Service.REFUND:
        return refunds.recipients(service_request, event)
    stakeholders = set(access.users_for(service, Audience.Purpose.NOTIFY))
    went_through_approval = service_request.decisions.exists() or event in (
        'approval_needed', 'first_approved', 'change_approval_needed', 'review_passed',
    )
    approvers = set()
    if event == 'approval_needed' or went_through_approval:
        approvers = set(access.users_for(service, Audience.Purpose.FIRST_APPROVAL))
    final_approvers = set(access.users_for(service, Audience.Purpose.FINAL_APPROVAL))
    submitter = {service_request.submitted_by}

    reviewers = set(access.users_for(service, Audience.Purpose.REVIEW))
    if event in ('changes_requested', 'sent_back', 'change_sent_back'):
        return [person for person in submitter if person.is_active]
    if event == 'review_passed':
        # The first approvers' turn; the submitter follows it.
        return [person for person in submitter | approvers if person.is_active]
    if event == 'change_approval_needed':
        # The head of Operations reviews it first (2026-12-18); the approvers hear of it.
        return [person for person in stakeholders | reviewers | approvers if person.is_active]
    if event == 'edit_requested':
        return edit_deciders(service_request)
    if event in ('resubmitted', 'edited'):
        return [person for person in reviewers if person.is_active]
    if event in ('edit_granted', 'edit_declined', 'payment_confirmed'):
        return [person for person in submitter if person.is_active]
    if event == 'payment_added':
        # Back to the reviewers for review; Tourism Accounts is told once it is their turn (2026-12-21).
        return [person for person in reviewers if person.is_active]
    if event == 'payment_to_confirm':
        return list(access.users_for(service, Audience.Purpose.ACCOUNTS))
    if event == 'payment_not_received':
        return [person for person in submitter | reviewers if person.is_active]
    if event == 'edited_after_review':
        # Tourism Accounts, and everyone told when it went through (the reviewers already were).
        people = stakeholders | approvers | (final_approvers if went_through_approval else set()) | set(review.accounts())
        return [person for person in people if person.is_active]
    if event in ('change_approved', 'change_rejected'):
        people = submitter | approvers | final_approvers | reviewers
        return [person for person in people if person.is_active]
    if event == 'submitted':
        people = stakeholders
    elif event == 'approval_needed':
        # Everyone hears of it; the head of Operations reviews it first (2026-12-18).
        people = stakeholders | reviewers | approvers
    elif event == 'first_approved':
        people = submitter | final_approvers
    elif event in ('approved', 'rejected'):
        people = submitter | stakeholders | approvers | final_approvers
    elif event == 'voided':
        # Everyone who was told about it, and the reviewer if it was in the review.
        people = (
            stakeholders | approvers | (final_approvers if went_through_approval else set())
            | (reviewers if service_request.review_day else set())
        )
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
            f'{who} submitted {service_request.reference}. It takes the client over its credit limit and needs approval.'
            if service_request.payment_type == ServiceRequest.PaymentType.CREDIT
            else f'{who} submitted {service_request.reference}, part paid ({_owed_label(service_request)} still owed, '
                 f'to be paid by {_pay_by_label(service_request)}): {service_request.part_payment_reason}. '
                 'It needs approval.'
        ) + " The head of Operations reviews it first.",
        'review_passed': _with_comment(
            f'{who} reviewed {"the change to " if _holds_change(service_request) else ""}{service_request.reference} '
            'and sent it for approval. It needs your approval.', note,
        ),
        'sent_back': f'{who} sent {service_request.reference} back for changes: {note} Make the changes and resubmit it.',
        'change_sent_back': (
            f'{who} sent the change to {service_request.reference} back: {note} The transaction stays as it was; '
            'make the change again.'
        ),
        'first_approved': _with_comment(
            f'{who} gave the first approval to {service_request.reference}. It needs the final approval.', note,
        ),
        'approved': _with_comment(f'{who} gave the final approval to {service_request.reference}.', note),
        'rejected': f'{who} rejected {service_request.reference}: {service_request.closed_reason}',
        'cancelled': f'{who} cancelled {service_request.reference}: {service_request.closed_reason}',
        'voided': f'{who} voided {service_request.reference} (same day, no charge): {service_request.closed_reason}',
        'changes_requested': f'{who} asked for changes to {service_request.reference}: {service_request.review_note}',
        'resubmitted': f'{who} changed {service_request.reference} as asked and resubmitted it for review.',
        'edit_requested': (
            f'{who} asks to edit {service_request.reference}'
            + (', which has been reviewed' if service_request.review_status == ServiceRequest.ReviewStatus.REVIEWED
               else ' before its review')
            + f': {service_request.edit_reason}. Grant or decline it.'
        ),
        'edit_granted': f'{who} granted your edit of {service_request.reference}. Make the changes: it is then reviewed again.',
        'edit_declined': f'{who} declined your edit of {service_request.reference}: {note}',
        'edited': (
            f'{who} edited {service_request.reference}'
            + (' after its review. It needs reviewing again.' if _was_reviewed(service_request) else '. It needs reviewing.')
        ),
        'payment_to_confirm': (
            f'{who} reviewed {service_request.reference}. Check that the payment of {note} arrived, '
            'then confirm it or mark it not received.'
        ),
        'payment_confirmed': f'{who} confirmed the payment on {service_request.reference}: {note}',
        'payment_not_received': (
            f'{who} says a payment on {service_request.reference} was not received. {note} It no longer counts. '
            f'{_balance_text(service_request)} Add the payment again, with its proof, once it arrives.'
        ),
        'payment_added': (
            f'{who} added a payment of {note} to {service_request.reference}. {_balance_text(service_request)} '
            'It needs reviewing again.'
        ),
        'change_approval_needed': (
            f'{who} changed {service_request.reference}. {note} The change needs your approval; '
            'until then the transaction stays as it was.'
        ),
        'change_approved': _with_comment(f'{who} approved the change to {service_request.reference}.', note),
        'change_rejected': (
            f'{who} rejected the change to {service_request.reference}: {note} The transaction stays as it was.'
        ),
        'edited_after_review': (
            f'{who} edited {service_request.reference} of {day} after its review. '
            'The head of Operations reviews it again.'
        ),
    }[event]


# Its salesperson is told of these in the portal too (2026-12-21).
BROADCAST_EVENTS = {
    'submitted', 'approval_needed', 'approved', 'rejected', 'cancelled', 'voided', 'edited_after_review',
    'refund_paid_out',
}

# Emails (2026-12-22, the ED): a request's creation and its end go to everyone
# involved; otherwise only whoever must act next is emailed. Everyone listed in
# `recipients` is still told in the portal and by push.
Purpose = Audience.Purpose
# The stage whose main people act next.
TURN_STAGE = {
    'approval_needed': Purpose.REVIEW, 'resubmitted': Purpose.REVIEW, 'edited': Purpose.REVIEW,
    'change_approval_needed': Purpose.REVIEW, 'payment_added': Purpose.REVIEW,
    'refund_submitted': Purpose.REVIEW, 'refund_resubmitted': Purpose.REVIEW,
    'review_passed': Purpose.FIRST_APPROVAL,
    'first_approved': Purpose.FINAL_APPROVAL, 'refund_recommended': Purpose.FINAL_APPROVAL,
    'refund_first_approved': Purpose.RECOMMEND,
}
# The submitter acts next, or hears of their own ask.
SUBMITTER_EVENTS = {
    'sent_back', 'change_sent_back', 'changes_requested', 'edit_granted', 'edit_declined', 'refund_sent_back',
}
# Tourism Accounts acts next: emailed as listed.
ACCOUNTS_EVENTS = {'payment_to_confirm', 'refund_to_pay'}
# Everyone involved, its relationship manager and referrer too.
EVERYONE_EVENTS = {
    'submitted', 'approved', 'cancelled', 'voided', 'edited_after_review', 'payment_confirmed',
    'payment_not_received', 'refund_paid_out',
}
# The submitter and everyone who acted on it before.
REJECTION_EVENTS = {'rejected', 'change_rejected'}


def acted(service_request):
    """The submitter and everyone who acted on the request (comments are not acts)."""
    from django.contrib.auth import get_user_model

    ids = set(
        RequestEvent.objects.filter(request=service_request, actor__isnull=False)
        .exclude(action=RequestEvent.Action.COMMENTED).values_list('actor_id', flat=True)
    )
    ids |= set(service_request.decisions.values_list('decided_by_id', flat=True))
    ids.add(service_request.submitted_by_id)
    return set(get_user_model().objects.filter(pk__in=ids - {None}, is_active=True))


def everyone_involved(service_request, people=()):
    """Those told of the event, everyone told of every request of the service,
    everyone who acted on it, and its relationship manager and referrer."""
    found = set(people) | set(access.users_for(service_request.service, Purpose.NOTIFY)) | acted(service_request)
    found |= {getattr(service_request, 'relationship_manager', None), getattr(service_request, 'referrer', None)}
    return {person for person in found if person is not None and person.is_active}


def can_act(service_request, purpose):
    """Who may act at this stage of the request: not its submitter, and not
    whoever reviewed it for its first approval."""
    people = {
        person for person in access.users_for(service_request.service, purpose)
        if person.is_active and person.pk != service_request.submitted_by_id
    }
    if purpose == Purpose.FIRST_APPROVAL:
        people = {person for person in people if not review.reviewed_before_approval(person, service_request)}
    return people


def main_of(people, service, *purposes):
    """The main ones among these people, or all of them when none is (2026-12-22)."""
    people = set(people)
    main = set()
    for purpose in purposes:
        main |= set(access.main_users(service, purpose))
    return (people & main) or people


def turn(service_request, purpose):
    """Whose turn it is at this stage: its main people, or everyone who can act."""
    return main_of(can_act(service_request, purpose), service_request.service, purpose)


def emailed_for(service_request, event, people):
    """Who is emailed of an event (see the rules above `acted`)."""
    if event in TURN_STAGE:
        return turn(service_request, TURN_STAGE[event])
    if event == 'edit_requested':
        return main_of(
            edit_deciders(service_request), service_request.service, Purpose.REVIEW, Purpose.FINAL_APPROVAL,
        )
    if event in SUBMITTER_EVENTS:
        return {service_request.submitted_by}
    if event in REJECTION_EVENTS or (event == 'cancelled' and service_request.service == Service.REFUND):
        return acted(service_request)
    if event in EVERYONE_EVENTS:
        return everyone_involved(service_request, people)
    return set(people)  # Tourism Accounts' turn, a held change approved


def notify(service_request, event, *, actor, note=''):
    heading, notification_type = EVENTS[event]
    body = _message(service_request, event, actor, note)
    path = f'/service-requests/requests/{service_request.id}'
    people = recipients(service_request, event)
    in_portal = set(people)
    if event in BROADCAST_EVENTS:
        # Its salesperson too, who can open it (2026-12-21); by email as below.
        in_portal |= set(access.salespeople_of(service_request))
    for person in in_portal:
        if person.pk == actor.pk:
            continue
        create_notification(
            recipient=person, actor=actor, notification_type=notification_type,
            title=service_request.title, body=body, link_url=path,
            payload={'request_id': str(service_request.id), 'reference': service_request.reference, 'event': event},
        )
    found = mailing.addresses(emailed_for(service_request, event, people), actor=actor)
    mailing.send(
        found, subject=f'{heading}: {service_request.title}',
        context={**email_context(service_request), 'heading': heading, 'message': body},
    )


def tell(people, *, event, heading, title, body, link_url, payload, actor=None, button_label='Open the review',
         emailed=None):
    """A notice about the review as a whole (a day, a reminder), not one request:
    in the portal, by push and by email (group addresses as in mailing.py).
    `emailed`: who of them is emailed, if not all."""
    _heading, notification_type = EVENTS[event]
    people = list(people)
    for person in people:
        create_notification(
            recipient=person, actor=actor, notification_type=notification_type,
            title=title, body=body, link_url=link_url, payload=payload,
        )
    mailing.send(
        mailing.addresses(people if emailed is None else emailed, actor=actor), subject=f'{heading}: {title}',
        context={
            'title': title, 'rows': [], 'heading': heading, 'message': body,
            'button_label': button_label, 'link_url': mailing.portal_link(link_url),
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
        ]
        if ticket.flights:
            rows += [(f'Flight {n}', line) for n, line in enumerate(flight_lines(ticket.flights), start=1)]
        else:
            rows += [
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
        people = [('People', ', '.join(other.beneficiaries))] if other.beneficiaries else []
        return [*people, ('Service', other.service_type), ('Provider', other.provider),
                ('Date', f'{_day(other.service_date)}, {other.duration}'), ('Vendor', other.vendor)]
    return []


def component_summary(component):
    """A package component in a few words, for emails and the audit log."""
    details = component.details
    if component.kind == 'ticket':
        route = flights_text(details.get('flights')) or details.get('route', '')
        return f"{details.get('airline', '')} {route} ({details.get('pnr', '')})".strip()
    if component.kind == 'hotel':
        return f"{details.get('hotel_name', '')}, {details.get('location', '')}"
    if component.kind == 'visa':
        return f"{details.get('country', '')} {details.get('visa_type', '')}".strip()
    return details.get('service_type', '')
