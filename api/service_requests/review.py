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
  cancel it, and the reviewer no longer asks for changes on it. The one way
  to change it is an edit after review: the submitter asks, the reviewer
  grants (services.request_edit), it changes once and is reviewed again, and
  Tourism Accounts is told. A later payment works the same way.
- When every transaction of a past day is reviewed, Tourism Accounts (purposes
  `close_day`, i.e. `Purpose.ACCOUNTS`, and `view_reviewed`) is told once, so
  it can export the day. Closing days was removed on 2026-12-08: the review is
  the lock.
- The review mark is separate from the status. A day's transactions are its
  requests that went through and were not cancelled or rejected since; one
  waiting for approval again after a change keeps its day and holds it open.
"""

from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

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


def _early_reviews(request_id):
    from .models import ApprovalDecision

    return ApprovalDecision.objects.filter(
        request=request_id, stage=ServiceRequest.ApprovalStage.REVIEW, decision=ApprovalDecision.Decision.APPROVED,
    ).order_by('-created_at').values('decided_by')


def reviewed_before_approval(user, service_request):
    """Whether this user did the head of Operations' review that sent the
    request to its first approval: someone else gives that approval (2026-12-21)."""
    latest = _early_reviews(service_request.pk).first()
    return latest is not None and latest['decided_by'] == user.pk


def sent_to_first_approval_by(user):
    """The same, as the ids of every request now at its first approval."""
    return (
        ServiceRequest.objects.filter(approval_stage=ServiceRequest.ApprovalStage.FIRST)
        .annotate(early_reviewer=Subquery(_early_reviews(OuterRef('pk'))[:1]))
        .filter(early_reviewer=user.pk).values('pk')
    )


# The note of the second "reviewed it" entry made until 2026-12-21; the history leaves those out.
EARLY_REVIEW_NOTE = 'Reviewed before the approvals: that review counts, so it joins its day already reviewed.'


def count_early_review(service_request):
    """Once approved, the head of Operations' review before the approvals
    (2026-12-18) is the transaction's review: it joins its day reviewed, by
    them. Only a review of this round of approvals counts (made after it last
    went for approval). Returns the reviewer, or None when there was no such
    review (requests sent for approval before 2026-12-18): it then awaits
    review as before. Sets and saves the fields; the caller holds the lock."""
    from .models import ApprovalDecision

    sent = (
        service_request.events.filter(action=RequestEvent.Action.SENT_FOR_APPROVAL)
        .order_by('-created_at').values_list('created_at', flat=True).first()
    )
    decisions = service_request.decisions.filter(
        stage=ServiceRequest.ApprovalStage.REVIEW, decision=ApprovalDecision.Decision.APPROVED,
    )
    if sent is not None:
        decisions = decisions.filter(created_at__gte=sent)
    decision = decisions.select_related('decided_by').order_by('-created_at').first()
    if decision is None:
        return None
    reviewer = decision.decided_by
    service_request.review_status = Review.REVIEWED
    service_request.reviewed_at = timezone.now()
    service_request.reviewed_by = reviewer
    service_request.review_note = ''
    service_request.save(update_fields=['review_status', 'reviewed_at', 'reviewed_by', 'review_note', 'updated_at'])
    # No history entry: the review is there already, from before the approvals (2026-12-21).
    return reviewer


def after_early_review(pk, reviewer):
    """After the approval that made an early review count (on commit): a refund
    transfer can now be paid out, a cash payment confirmed, and the day may now be fully reviewed."""
    service_request = ServiceRequest.objects.select_related('refund').get(pk=pk)
    tell_accounts_to_pay([service_request], reviewer)
    if service_request.review_day:
        tell_accounts_if_reviewed(service_request.review_day)


def can_review(user, service_request):
    """Never their own transaction (2026-12-21): the head of Operations or their
    backup reviews it, whichever did not submit it."""
    return (
        service_request.submitted_by_id != user.pk
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.review_status == Review.AWAITING
        and access.can_review(user, service_request.service)
    )


def can_request_change(user, service_request):
    """While it awaits review. Once reviewed, a change goes through an edit the
    submitter asks for. Not on a refund: once the ED approves it its money may
    have moved, so the reviewer only marks it reviewed (stage G)."""
    return (
        service_request.submitted_by_id != user.pk
        and service_request.service != Service.REFUND
        and service_request.status in ServiceRequest.THROUGH_STATUSES
        and service_request.review_status == Review.AWAITING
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
        if service_request.submitted_by_id == user.pk:
            raise PermissionDenied('You cannot review your own transaction.')
        if not can_review(user, service_request):
            raise Conflict(_not_awaiting(service_request))
        _review(service_request, user)
        _audit(service_request, AuditAction.SERVICE_REQUEST_REVIEWED, request, user)
        day = service_request.review_day
    tell_accounts_to_pay([service_request], user)
    tell_accounts_if_reviewed(day)
    return service_request


def tell_accounts_to_pay(reviewed, user):
    """What Tourism Accounts does once a transaction is reviewed: tell them of a
    refund transfer to pay out, and of cash payments to confirm (2026-12-21)."""
    from .services import notify, tell_payments_to_confirm

    tell_payments_to_confirm(reviewed, user)
    for service_request in reviewed:
        if service_request.service != Service.REFUND:
            continue
        details = getattr(service_request, 'refund', None)
        if details is not None and details.payout_status == details.PayoutStatus.AWAITING:
            notify(service_request, 'refund_to_pay', actor=user)


def _not_awaiting(service_request):
    if service_request.review_status == Review.REVIEWED:
        return 'This transaction is already reviewed.'
    if service_request.review_status == Review.CHANGES_REQUESTED:
        return 'Changes were asked for: it can be reviewed once the submitter resubmits it.'
    return 'This request is not a transaction awaiting review.'


def review_day(day, *, user, expected, request=None):
    """Mark every transaction of the day awaiting review (in the services this
    user reviews, not their own) reviewed. `expected` is the count the reviewer confirmed: if it
    no longer matches, nothing is done, so nobody approves what they never saw."""
    services = access.reviewable_services(user)
    if not services:
        raise PermissionDenied('Only the reviewer (the head of Operations) reviews transactions.')
    with transaction.atomic():
        waiting = list(
            day_members(day).select_for_update()
            .filter(review_status=Review.AWAITING, service__in=services, status__in=ServiceRequest.THROUGH_STATUSES)
            .exclude(submitted_by=user)
            .order_by('created_at')
        )
        if len(waiting) != expected:
            raise Conflict(
                f'{day:%d %b %Y} now has {len(waiting)} transaction{"s" if len(waiting) != 1 else ""} awaiting review, '
                f'not {expected}. Check the day again.'
            )
        for service_request in waiting:
            _review(service_request, user)
        reviewed = list(waiting)
        if waiting:
            log_audit(
                action=AuditAction.SERVICE_REQUESTS_DAY_REVIEWED, request=request, actor_user=user,
                target_type='review_day', target_id=day.isoformat(),
                metadata={'day': day.isoformat(), 'count': len(waiting),
                          'references': [service_request.reference for service_request in waiting]},
            )
    tell_accounts_to_pay(reviewed, user)
    tell_accounts_if_reviewed(day)
    return len(waiting)


def request_change(service_request, *, user, reason, request=None):
    """Ask the submitter to change a transaction awaiting review."""
    from .services import notify

    with transaction.atomic():
        service_request = _locked(service_request)
        if not access.can_review(user, service_request.service):
            raise PermissionDenied('Only the reviewer (the head of Operations) asks for changes.')
        if service_request.submitted_by_id == user.pk:
            raise PermissionDenied('You cannot review your own transaction.')
        if service_request.service == Service.REFUND:
            raise Conflict('A refund the ED approved cannot be sent back for changes. Mark it reviewed.')
        if not can_request_change(user, service_request):
            raise Conflict(
                'Changes were already asked for on this transaction.'
                if service_request.review_status == Review.CHANGES_REQUESTED
                else 'This transaction is reviewed: its submitter can ask to edit it.'
                if service_request.review_status == Review.REVIEWED
                else 'Only a transaction that went through can be sent back for changes.'
            )
        service_request.review_status = Review.CHANGES_REQUESTED
        service_request.review_note = reason
        service_request.save(update_fields=['review_status', 'review_note', 'updated_at'])
        RequestEvent.objects.create(
            request=service_request, actor=user, note=reason, action=RequestEvent.Action.CHANGES_REQUESTED,
        )
        _audit(service_request, AuditAction.SERVICE_REQUEST_CHANGES_REQUESTED, request, user, reason=reason)
        notify(service_request, 'changes_requested', actor=user)
        return service_request


# Days ------------------------------------------------------------------------

def day_summaries():
    """Each day that has transactions, newest first, with its counts, every service included."""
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
    services = access.reviewable_services(user)
    mine = {}
    if services:
        mine = dict(
            ServiceRequest.objects.filter(
                review_day__in=days, review_status=Review.AWAITING, service__in=services,
                status__in=ServiceRequest.THROUGH_STATUSES,
            ).exclude(submitted_by=user).values('review_day').annotate(count=Count('id')).values_list('review_day', 'count')
        )
    result = []
    for row in rows:
        day = row['review_day']
        not_reviewed = row['total'] - row['reviewed']
        result.append({
            'day': day,
            'total': row['total'],
            'awaiting': row['awaiting'],
            'reviewed': row['reviewed'],
            'changes_requested': row['changes_requested'],
            # Waiting for approval again after a change.
            'pending_approval': not_reviewed - row['awaiting'] - row['changes_requested'],
            'can_review_all': mine.get(day, 0),
        })
    return result


# Notices -------------------------------------------------------------------

def accounts():
    """Tourism Accounts: whoever is in it, for any service."""
    people = set()
    for service in Service.values:
        people |= set(access.users_for(service, Audience.Purpose.ACCOUNTS))
    return [person for person in people if person.is_active]


def reviewers():
    people = set()
    for service in Service.values:
        people |= set(access.users_for(service, Audience.Purpose.REVIEW))
    return [person for person in people if person.is_active]


def main_reviewers():
    """The main reviewers (the head of Operations, not their backups; 2026-12-22),
    or every reviewer of a service with none ticked."""
    from .services import main_of

    people = set()
    for service in Service.values:
        people |= main_of(access.users_for(service, Audience.Purpose.REVIEW), service, Audience.Purpose.REVIEW)
    return [person for person in people if person.is_active]


def tell_accounts_if_reviewed(day):
    """Once a past day is fully reviewed, tell Tourism Accounts, so it can export
    it (once, or again after a transaction of it was edited or paid). A day still
    under way is told about by the nightly check (`tell_accounts_of_reviewed_days`)."""
    from .services import tell

    if day is None or day >= today():
        return False
    with transaction.atomic():
        record, _created = ReviewDay.objects.select_for_update().get_or_create(day=day)
        if record.reviewed_notice_at:
            return False
        members = day_members(day)
        if not members.exists() or members.exclude(review_status=Review.REVIEWED).exists():
            return False
        record.reviewed_notice_at = timezone.now()
        record.save(update_fields=['reviewed_notice_at'])
        count = members.count()
        tell(
            accounts(), event='day_reviewed', heading='Day reviewed',
            title=f'Transactions of {day:%d %b %Y} reviewed',
            body=f'All {count} transaction{"s" if count != 1 else ""} of {day:%d %b %Y} are reviewed. '
                 'You can now check and export the day.',
            link_url=f'/service-requests/review?day={day.isoformat()}',
            payload={'day': day.isoformat(), 'event': 'day_reviewed'},
        )
        return True


def tell_accounts_of_reviewed_days():
    """Nightly: the days that finished fully reviewed."""
    told = 0
    days = (
        ServiceRequest.objects.filter(review_day__lt=today(), review_day__isnull=False)
        .exclude(review_day__in=ReviewDay.objects.filter(reviewed_notice_at__isnull=False).values('day'))
        .values_list('review_day', flat=True).distinct()
    )
    for day in sorted(set(days)):
        told += tell_accounts_if_reviewed(day)
    return told


def remind_reviewers():
    """5pm: anything awaiting review is a reminder to the reviewers."""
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
        reviewers(), emailed=main_reviewers(), event='review_reminder', heading='Transactions awaiting review',
        title=f'{count} transaction{"s" if count != 1 else ""} awaiting review',
        body=f'{count} transaction{"s are" if count != 1 else " is"} awaiting your review'
             + (f', the oldest from {oldest:%d %b %Y}.' if oldest < today() else ' today.'),
        link_url=f'/service-requests/review?day={oldest.isoformat()}',
        payload={'count': count, 'event': 'review_reminder'},
    )
    return count
