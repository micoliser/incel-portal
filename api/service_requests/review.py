"""The daily review of service requests (team review, 2026-12-07).

- A request that goes through (submitted within the client's credit, or given
  the final approval) is a transaction of that Lagos day and awaits review.
  There is no 5pm cut-off: a day is reviewed whenever the reviewer gets to it,
  and a reminder goes out at 5pm while anything is waiting.
- The reviewer (Audience purpose `review`: the head of Operations) marks each
  transaction reviewed, or all of a day's at once, or asks for changes with a
  reason. The submitter then changes and resubmits it
  (services.resubmit), and it awaits review again.
- A reviewed transaction is locked: its submitter can neither change nor
  cancel it. Until the day is closed the reviewer may reopen it (ask for
  changes again); Tourism Accounts is told.
- When every transaction of a past day is reviewed, Tourism Accounts (purposes
  `close_day` and `view_reviewed`) is told once, and closes the day. That is
  the final lock, except for an edit after review the reviewer grants
  (services.request_edit): that transaction alone can change, then is
  reviewed again (`locked_by_close`).
- The review mark is separate from the status. A day's transactions are its
  requests that went through and were not cancelled or rejected since; one
  waiting for approval again after a change keeps its day and holds it open.
"""

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit import log_audit
from audit.actions import AuditAction
from common.exceptions import Conflict

from . import access
from .models import Audience, RequestEvent, ReviewDay, Service, ServiceRequest

Status = ServiceRequest.Status
Review = ServiceRequest.ReviewStatus


def today():
    """Today in Lagos (settings.TIME_ZONE)."""
    return timezone.localdate()


def day_members(day):
    """A day's transactions."""
    return ServiceRequest.objects.filter(review_day=day).exclude(status__in=ServiceRequest.CLOSED_STATUSES)


def is_closed(day):
    return bool(day) and ReviewDay.objects.filter(day=day, closed_at__isnull=False).exists()


def enter_review(service_request):
    """The request just went through: it awaits review, in today's review unless
    it already belongs to a day (one approved again after a change keeps its own).
    Sets the fields; the caller saves them."""
    service_request.review_status = Review.AWAITING
    if service_request.review_day is None:
        service_request.review_day = today()
    return ['review_status', 'review_day']


def _locked(service_request):
    return ServiceRequest.objects.select_for_update().get(pk=service_request.pk)


def locked_by_close(service_request, closed=None):
    """Whether its day's close locks it. A closed day locks its transactions,
    except one the reviewer let the submitter edit (stage E), until it is
    reviewed again: granted an edit, or edited and not reviewed yet (closing
    needs everything reviewed, so nothing else in a closed day is unreviewed)."""
    if not (is_closed(service_request.review_day) if closed is None else closed):
        return False
    return (
        service_request.edit_status != ServiceRequest.EditStatus.GRANTED
        and service_request.review_status == Review.REVIEWED
    )


def refuse_if_day_closed(service_request):
    """For what an edit grant does not reopen (cancel, void): any closed day refuses."""
    if is_closed(service_request.review_day):
        raise Conflict(f'Tourism Accounts has closed {service_request.review_day:%d %b %Y}.')


def _refuse_if_closed(service_request):
    if locked_by_close(service_request):
        raise Conflict(
            f'Tourism Accounts has closed {service_request.review_day:%d %b %Y}, so this transaction can no longer '
            'be changed. Corrections are made with a new, linked transaction.'
        )


def can_review(user, service_request):
    return (
        service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.review_status == Review.AWAITING
        and access.can_review(user, service_request.service)
    )


def can_request_change(user, service_request):
    """Not on a refund: once the ED approves it its money may have moved, so the
    reviewer only marks it reviewed (stage G)."""
    return (
        service_request.service != Service.REFUND
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.review_status in (Review.AWAITING, Review.REVIEWED)
        and access.can_review(user, service_request.service)
    )


def _audit(service_request, action, request, user, **extra):
    from .services import _audit as audit_request

    audit_request(service_request, action, request, user, **extra)


def _review(service_request, user):
    service_request.review_status = Review.REVIEWED
    service_request.reviewed_at = timezone.now()
    service_request.reviewed_by = user
    service_request.review_note = ''
    service_request.save(update_fields=['review_status', 'reviewed_at', 'reviewed_by', 'review_note', 'updated_at'])
    RequestEvent.objects.create(request=service_request, actor=user, action=RequestEvent.Action.REVIEWED)


def mark_reviewed(service_request, *, user, request=None):
    with transaction.atomic():
        service_request = _locked(service_request)
        if not access.can_review(user, service_request.service):
            raise PermissionDenied('Only the reviewer (the head of Operations) reviews transactions.')
        _refuse_if_closed(service_request)
        if not can_review(user, service_request):
            raise Conflict(_not_awaiting(service_request))
        _review(service_request, user)
        _audit(service_request, AuditAction.SERVICE_REQUEST_REVIEWED, request, user)
        day = service_request.review_day
    tell_accounts_if_reviewed(day)
    return service_request


def _not_awaiting(service_request):
    if service_request.review_status == Review.REVIEWED:
        return 'This transaction is already reviewed.'
    if service_request.review_status == Review.CHANGES_REQUESTED:
        return 'Changes were asked for: it can be reviewed once the submitter resubmits it.'
    return 'This request is not a transaction awaiting review.'


def review_day(day, *, user, expected, request=None):
    """Mark every transaction of the day awaiting review (in the services this
    user reviews) reviewed. `expected` is the count the reviewer confirmed: if it
    no longer matches, nothing is done, so nobody approves what they never saw."""
    services = access.reviewable_services(user)
    if not services:
        raise PermissionDenied('Only the reviewer (the head of Operations) reviews transactions.')
    with transaction.atomic():
        if is_closed(day):
            raise Conflict(f'Tourism Accounts has closed {day:%d %b %Y}.')
        waiting = list(
            day_members(day).select_for_update()
            .filter(review_status=Review.AWAITING, service__in=services, status__in=ServiceRequest.THROUGH_STATUSES)
            .order_by('created_at')
        )
        if len(waiting) != expected:
            raise Conflict(
                f'{day:%d %b %Y} now has {len(waiting)} transaction{"s" if len(waiting) != 1 else ""} awaiting review, '
                f'not {expected}. Check the day again.'
            )
        for service_request in waiting:
            _review(service_request, user)
        if waiting:
            log_audit(
                action=AuditAction.SERVICE_REQUESTS_DAY_REVIEWED, request=request, actor_user=user,
                target_type='review_day', target_id=day.isoformat(),
                metadata={'day': day.isoformat(), 'count': len(waiting),
                          'references': [service_request.reference for service_request in waiting]},
            )
    tell_accounts_if_reviewed(day)
    return len(waiting)


def request_change(service_request, *, user, reason, request=None):
    """Ask the submitter to change the transaction. On a reviewed one this
    reopens it, and Tourism Accounts is told (the day cannot close meanwhile)."""
    from .services import notify

    with transaction.atomic():
        service_request = _locked(service_request)
        if not access.can_review(user, service_request.service):
            raise PermissionDenied('Only the reviewer (the head of Operations) asks for changes.')
        _refuse_if_closed(service_request)
        if service_request.service == Service.REFUND:
            raise Conflict('A refund the ED approved cannot be sent back for changes. Mark it reviewed.')
        if not can_request_change(user, service_request):
            raise Conflict(
                'Changes were already asked for on this transaction.'
                if service_request.review_status == Review.CHANGES_REQUESTED
                else 'Only a transaction that went through can be sent back for changes.'
            )
        reopened = service_request.review_status == Review.REVIEWED
        service_request.review_status = Review.CHANGES_REQUESTED
        service_request.review_note = reason
        service_request.save(update_fields=['review_status', 'review_note', 'updated_at'])
        RequestEvent.objects.create(
            request=service_request, actor=user, note=reason,
            action=RequestEvent.Action.REOPENED if reopened else RequestEvent.Action.CHANGES_REQUESTED,
        )
        _audit(
            service_request, AuditAction.SERVICE_REQUEST_CHANGES_REQUESTED, request, user,
            reason=reason, reopened=reopened,
        )
        if reopened:
            # Accounts may already have been told the day was done: they will be told again.
            ReviewDay.objects.filter(day=service_request.review_day).update(reviewed_notice_at=None)
        notify(service_request, 'changes_requested', actor=user)
        if reopened:
            notify(service_request, 'reopened', actor=user)
        return service_request


def close_day(day, *, user, request=None):
    if not access.can_close_day(user):
        raise PermissionDenied('Only Tourism Accounts closes days.')
    with transaction.atomic():
        record, _created = ReviewDay.objects.select_for_update().get_or_create(day=day)
        if record.closed_at:
            raise Conflict(f'{day:%d %b %Y} is already closed.')
        if day >= today():
            raise ValidationError({'day': ['A day can be closed once it is over.']})
        members = list(day_members(day).select_for_update())
        if not members:
            raise ValidationError({'day': ['This day has no transactions.']})
        open_ = [member for member in members if member.review_status != Review.REVIEWED]
        if open_:
            raise Conflict(
                f'{len(open_)} transaction{"s are" if len(open_) != 1 else " is"} not reviewed yet '
                '(awaiting review, sent back for changes, or waiting for approval again). '
                'The day can be closed once the reviewer has reviewed everything.'
            )
        record.closed_at = timezone.now()
        record.closed_by = user
        record.save(update_fields=['closed_at', 'closed_by'])
        log_audit(
            action=AuditAction.SERVICE_REQUESTS_DAY_CLOSED, request=request, actor_user=user,
            target_type='review_day', target_id=day.isoformat(),
            metadata={'day': day.isoformat(), 'count': len(members),
                      'references': sorted(member.reference for member in members)},
        )
        return record


# Days ------------------------------------------------------------------------

def day_summaries():
    """Each day that has transactions, newest first, with its counts. The counts
    cover every service: a day is closed as a whole."""
    rows = (
        ServiceRequest.objects.filter(review_day__isnull=False)
        .exclude(status__in=ServiceRequest.CLOSED_STATUSES)
        .values('review_day')
        .annotate(
            total=Count('id'),
            awaiting=Count('id', filter=Q(review_status=Review.AWAITING)),
            reviewed=Count('id', filter=Q(review_status=Review.REVIEWED)),
            changes_requested=Count('id', filter=Q(review_status=Review.CHANGES_REQUESTED)),
        )
        .order_by('-review_day')
    )
    return rows


def describe_days(rows, user):
    """The rows of `day_summaries` (one page of them) as the API returns them."""
    days = [row['review_day'] for row in rows]
    records = {record.day: record for record in ReviewDay.objects.filter(day__in=days).select_related('closed_by')}
    services = access.reviewable_services(user)
    mine = {}
    if services:
        mine = dict(
            ServiceRequest.objects.filter(
                review_day__in=days, review_status=Review.AWAITING, service__in=services,
                status__in=ServiceRequest.THROUGH_STATUSES,
            ).values('review_day').annotate(count=Count('id')).values_list('review_day', 'count')
        )
    closer = access.can_close_day(user)
    now = today()
    result = []
    for row in rows:
        day = row['review_day']
        record = records.get(day)
        closed = bool(record and record.closed_at)
        not_reviewed = row['total'] - row['reviewed']
        result.append({
            'day': day,
            'total': row['total'],
            'awaiting': row['awaiting'],
            'reviewed': row['reviewed'],
            'changes_requested': row['changes_requested'],
            # Waiting for approval again after a change.
            'pending_approval': not_reviewed - row['awaiting'] - row['changes_requested'],
            'closed_at': record.closed_at if closed else None,
            'closed_by': record.closed_by if closed else None,
            'can_review_all': 0 if closed else mine.get(day, 0),
            'can_close': closer and not closed and not_reviewed == 0 and day < now,
        })
    return result


# Notices -------------------------------------------------------------------

def accounts():
    """Tourism Accounts: whoever closes days or sees reviewed requests, for any service."""
    people = set()
    for service in Service.values:
        people |= set(access.users_for(service, Audience.Purpose.CLOSE_DAY, Audience.Purpose.VIEW_REVIEWED))
    return [person for person in people if person.is_active]


def reviewers():
    people = set()
    for service in Service.values:
        people |= set(access.users_for(service, Audience.Purpose.REVIEW))
    return [person for person in people if person.is_active]


def tell_accounts_if_reviewed(day):
    """Once a past day is fully reviewed, tell Tourism Accounts (once, or again
    after a transaction of it was reopened). A day still under way is told
    about by the nightly check (`tell_accounts_of_reviewed_days`)."""
    from .services import tell

    if day is None or day >= today():
        return False
    with transaction.atomic():
        record, _created = ReviewDay.objects.select_for_update().get_or_create(day=day)
        if record.closed_at or record.reviewed_notice_at:
            return False
        members = day_members(day)
        if not members.exists() or members.exclude(review_status=Review.REVIEWED).exists():
            return False
        record.reviewed_notice_at = timezone.now()
        record.save(update_fields=['reviewed_notice_at'])
        count = members.count()
        tell(
            accounts(), event='day_reviewed', heading='Day ready to close',
            title=f'Transactions of {day:%d %b %Y} reviewed',
            body=f'All {count} transaction{"s" if count != 1 else ""} of {day:%d %b %Y} are reviewed. '
                 'You can now check and close the day.',
            link_url=f'/service-requests/review?day={day.isoformat()}',
            payload={'day': day.isoformat(), 'event': 'day_reviewed'},
        )
        return True


def tell_accounts_of_reviewed_days():
    """Nightly: the days that finished fully reviewed."""
    told = 0
    days = (
        ServiceRequest.objects.filter(review_day__lt=today(), review_day__isnull=False)
        .exclude(review_day__in=ReviewDay.objects.filter(Q(closed_at__isnull=False) | Q(reviewed_notice_at__isnull=False)).values('day'))
        .values_list('review_day', flat=True).distinct()
    )
    for day in sorted(set(days)):
        told += tell_accounts_if_reviewed(day)
    return told


def remind_reviewers():
    """5pm: anything awaiting review is a reminder to the reviewers (in a closed
    day that is only a transaction edited after its close)."""
    from .services import tell

    waiting = ServiceRequest.objects.filter(
        review_status=Review.AWAITING, status__in=ServiceRequest.THROUGH_STATUSES,
    )
    count = waiting.count()
    if not count:
        return 0
    days = sorted(set(waiting.values_list('review_day', flat=True)))
    oldest = days[0]
    tell(
        reviewers(), event='review_reminder', heading='Transactions awaiting review',
        title=f'{count} transaction{"s" if count != 1 else ""} awaiting review',
        body=f'{count} transaction{"s are" if count != 1 else " is"} awaiting your review'
             + (f', the oldest from {oldest:%d %b %Y}.' if oldest < today() else ' today.'),
        link_url=f'/service-requests/review?day={oldest.isoformat()}',
        payload={'count': count, 'event': 'review_reminder'},
    )
    return count
