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

from . import access
from .models import (
    SERVICE_CODES,
    PackageComponent,
    PackageDetails,
    PnrClaim,
    HotelDetails,
    OtherServiceDetails,
    VisaDetails,
    ApprovalDecision,
    Audience,
    ReferenceCounter,
    RequestEvent,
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
    if used.exclude(status__in=[Status.CANCELLED, Status.REJECTED], submitted_by=user).exists():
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
            PackageComponent.objects.create(
                request=service_request, position=position, kind=kind, details=details,
                selling_price=values['selling_price'], cost_price=values['cost_price'],
                foreign_amount=values.get('foreign_amount'),
            )
            if kind == 'ticket':
                PnrClaim.objects.create(pnr=values['pnr'], request=service_request)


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
            pk=data['created_from'], submitted_by=user, status__in=[Status.CANCELLED, Status.REJECTED],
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
                foreign_currency=data['foreign_currency'],
                foreign_amount=data.get('foreign_amount'),
                exchange_rate=data.get('exchange_rate'),
                amount_paid=data.get('amount_paid'),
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
                requested = data['foreign_amount'] if client.currency != 'NGN' else data['selling_price']
                fields.update(
                    client=client, requested_amount=requested, requested_currency=client.currency,
                    credit_limit_at_submit=client.credit_limit, utilization_at_submit=client.credit_utilization,
                )
                if client.available_balance - requested < 0:
                    fields.update(status=Status.PENDING_APPROVAL, approval_stage=ServiceRequest.ApprovalStage.FIRST)

            service_request = ServiceRequest.objects.create(**fields)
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
                note='Over the credit limit: needs approval.' if pending else '',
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
            status__in=[Status.CANCELLED, Status.REJECTED],
        ).exists():
            raise ValidationError({'evidence': [EVIDENCE_IN_USE]})
        # Another request took one of the PNRs while this one was being saved.
        if service == Service.TICKET and PnrClaim.objects.filter(pnr=data['pnr']).exists():
            raise ValidationError({'pnr': ['Another request already uses this PNR.']})
        if service == Service.PACKAGE:
            taken = {
                str(index): {'pnr': ['Another request already uses this PNR.']}
                for index, (kind, values) in enumerate(data['components'])
                if kind == 'ticket' and PnrClaim.objects.filter(pnr=values['pnr']).exists()
            }
            if taken:
                raise ValidationError({'components': taken})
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


def check_pnr_free(pnr):
    if PnrClaim.objects.filter(pnr=pnr).exists():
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
        if stage == ServiceRequest.ApprovalStage.FIRST:
            service_request.approval_stage = ServiceRequest.ApprovalStage.FINAL
            service_request.save(update_fields=['approval_stage', 'updated_at'])
            RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.FIRST_APPROVED)
            _audit(service_request, AuditAction.SERVICE_REQUEST_APPROVED, request, user, stage='first')
            notify(service_request, 'first_approved', actor=user)
            return service_request

        service_request.status = Status.APPROVED
        service_request.approval_stage = ServiceRequest.ApprovalStage.NONE
        moved = None
        if service_request.client_id and not service_request.utilization_applied:
            moved = _move_utilization(
                service_request.client_id, service_request.requested_amount,
                currency=service_request.requested_currency, user=user,
                note=f'{service_request.reference} approved',
            )
            service_request.utilization_applied = True
        service_request.save(update_fields=['status', 'approval_stage', 'utilization_applied', 'updated_at'])
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.APPROVED)
        _audit(service_request, AuditAction.SERVICE_REQUEST_APPROVED, request, user, stage='final', utilization=moved)
        notify(service_request, 'approved', actor=user)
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
    return 'You are not one of the first-stage approvers.'


# The submitter's actions ---------------------------------------------------

def complete(service_request, *, user, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this request can mark it completed.')
        if service_request.status not in (Status.SUBMITTED, Status.APPROVED):
            raise Conflict(
                'This request is waiting for approval and cannot be completed yet.'
                if service_request.status == Status.PENDING_APPROVAL
                else f'This request is {service_request.get_status_display().lower()} and cannot be completed.'
            )
        service_request.status = Status.COMPLETED
        service_request.completed_at = timezone.now()
        service_request.save(update_fields=['status', 'completed_at', 'updated_at'])
        RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.COMPLETED)
        _audit(service_request, AuditAction.SERVICE_REQUEST_COMPLETED, request, user)
        notify(service_request, 'completed', actor=user)
        return service_request


def cancel(service_request, *, user, reason, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if service_request.submitted_by_id != user.pk:
            raise PermissionDenied('Only the person who submitted this request can cancel it.')
        if service_request.status not in ServiceRequest.OPEN_STATUSES:
            raise Conflict(f'This request is {service_request.get_status_display().lower()} and cannot be cancelled.')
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
        return service_request


def _free_pnr(service_request):
    """A cancelled or rejected request gives up its PNRs (its ticket's or its package's flights')."""
    TicketDetails.objects.filter(request=service_request).update(active_pnr=None)
    PnrClaim.objects.filter(request=service_request).delete()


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
    if service_request.client_id:
        metadata.update(
            client_id=str(service_request.client_id),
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
    'completed': ('Request completed', 'service_request_completed'),
    'cancelled': ('Request cancelled', 'service_request_cancelled'),
}


def recipients(service_request, event):
    """Who is told of an event (the person who caused it is left out by notify)."""
    service = service_request.service
    stakeholders = set(access.users_for(service, Audience.Purpose.NOTIFY))
    went_through_approval = service_request.decisions.exists() or event in ('approval_needed', 'first_approved')
    approvers = set()
    if event == 'approval_needed' or went_through_approval:
        approvers = set(access.users_for(service, Audience.Purpose.FIRST_APPROVAL))
    final_approvers = set(access.users_for(service, Audience.Purpose.FINAL_APPROVAL))
    submitter = {service_request.submitted_by}

    if event == 'submitted':
        people = stakeholders
    elif event == 'approval_needed':
        people = stakeholders | approvers
    elif event == 'first_approved':
        people = submitter | final_approvers
    elif event in ('approved', 'rejected'):
        people = submitter | stakeholders | approvers | final_approvers
    else:  # completed, cancelled: everyone who was told about it
        people = stakeholders | approvers | (final_approvers if went_through_approval else set())
    return [person for person in people if person.is_active]


def _message(service_request, event, actor):
    who = display_name(actor)
    return {
        'submitted': f'{who} submitted {service_request.reference}.',
        'approval_needed': f'{who} submitted {service_request.reference}. It takes the client over its credit limit and needs your approval.',
        'first_approved': f'{who} gave the first approval to {service_request.reference}. It needs the final approval.',
        'approved': f'{who} gave the final approval to {service_request.reference}.',
        'rejected': f'{who} rejected {service_request.reference}: {service_request.closed_reason}',
        'completed': f'{who} marked {service_request.reference} completed.',
        'cancelled': f'{who} cancelled {service_request.reference}: {service_request.closed_reason}',
    }[event]


def notify(service_request, event, *, actor):
    heading, notification_type = EVENTS[event]
    body = _message(service_request, event, actor)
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
    rows += [
        ('Selling price', format_amount(service_request.selling_price)),
        ('Revenue', format_amount(service_request.revenue)),
    ]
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
