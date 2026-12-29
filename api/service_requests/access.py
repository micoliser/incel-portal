"""Who takes part in service requests, read from the Audience rows (Django admin).

- submit: may create requests of that service;
- view: may see every request of that service (so does everyone in its other
  purposes; executives with global access see every service);
- notify: told of every request;
- first_approval / final_approval: approve over-limit credit requests, part
  payments and refunds;
- recommend (refunds only): Internal Control checks a refund after its first
  approval and recommends it to the ED, or sends it back. The ED does not see
  a refund until then (`visible_condition`);
- review: reviews each day's transactions (the head of Operations), and sees
  every request of the service;
- view_reviewed: sees only requests that have been reviewed, unless another
  purpose shows it more;
- close_day (`Purpose.ACCOUNTS`): Tourism Accounts. Pays out refund
  transfers, is told when a reviewed transaction changes, and sees every
  request (only reviewed ones until 2026-12-21). (It closed days until closing
  was removed on 2026-12-08; the stored value stayed.)
- export: downloads the transactions as a workbook (export.py), and sees every
  request, as the export of all requests holds them all (2026-12-21).

Salespeople (whoever can be a relationship manager, clients/people.py) also see
the requests of their own clients, every status, without any audience row
(2026-12-21, `own_clients_condition`): those that name them as the relationship
manager, and all requests of the clients they manage now.

A unit's supervisor includes the people set in Django admin as their backups
(`SupervisorBackup`, 2026-12-18: the head of Operations' backup), at any time.

Only active people count, and only through active units, departments and roles. Superusers and executives can view every request
but submit or approve only if an audience names them, so the approvals stay
with the people they belong to. Nobody approves their own request (services.py).
Whoever submitted a request always sees it, even after leaving its audiences.
"""
import contextvars
from contextlib import contextmanager


from django.contrib.auth import get_user_model
from django.db.models import Q

from common.permissions import has_global_access

from .models import Audience, Service

User = get_user_model()


def _audiences(service=None, purposes=None):
    queryset = Audience.objects.filter(is_active=True)
    if service:
        queryset = queryset.filter(service=service)
    if purposes:
        queryset = queryset.filter(purpose__in=purposes)
    return queryset


def _condition(audience):
    """A filter on User matching the people the audience names.

    An inactive unit, department or role names nobody, and only people with an
    active staff profile count, as for credit client rights (clients/permissions.py).
    """
    if audience.kind == Audience.Kind.UNIT_MEMBERS:
        return Q(
            staff_profile__unit_id=audience.unit_id, staff_profile__unit__is_active=True,
            staff_profile__is_active=True,
        )
    if audience.kind == Audience.Kind.UNIT_SUPERVISOR:
        return Q(staff_profile__is_active=True) & (
            Q(managed_units__id=audience.unit_id, managed_units__is_active=True)
            # The supervisor's backups (2026-12-18).
            | Q(
                supervisor_backups__unit_id=audience.unit_id, supervisor_backups__is_active=True,
                supervisor_backups__unit__is_active=True,
            )
        )
    if audience.kind == Audience.Kind.DEPARTMENT_MANAGER:
        return Q(
            managed_departments__id=audience.department_id, managed_departments__is_active=True,
            staff_profile__is_active=True,
        )
    if audience.kind == Audience.Kind.PERSON:
        return Q(pk=audience.person_id, staff_profile__is_active=True)
    return Q(
        staff_profile__role_id=audience.role_id, staff_profile__role__is_active=True, staff_profile__is_active=True,
    )


def people_named(audience):
    """The active people one row names."""
    return User.objects.filter(_condition(audience), is_active=True).distinct()


def main_users(service, purpose):
    """The main people of a stage (2026-12-22): the rows ticked `is_main`, a
    unit's supervisor without their backups. Emailed when it is the stage's turn."""
    condition = Q()
    for audience in _audiences(service, [purpose]).filter(is_main=True):
        if audience.kind == Audience.Kind.UNIT_SUPERVISOR:
            condition |= Q(
                staff_profile__is_active=True, managed_units__id=audience.unit_id, managed_units__is_active=True,
            )
        else:
            condition |= _condition(audience)
    if not condition:
        return User.objects.none()
    return User.objects.filter(condition, is_active=True).distinct()


def users_for(service, *purposes):
    """Active users in any of the purposes for the service."""
    audiences = list(_audiences(service, purposes))
    if not audiences:
        return User.objects.none()
    condition = Q()
    for audience in audiences:
        condition |= _condition(audience)
    return User.objects.filter(condition, is_active=True).distinct()


# Inside `remembered()`: each person's involvement, worked out once (audit 2026-12-09 L-10).
_remembered = contextvars.ContextVar('service_request_involvement', default=None)


@contextmanager
def remembered():
    """Work out each person's involvement once for the block (one detail's
    allowed actions ask a dozen questions). Nothing outlives the block."""
    token = _remembered.set({})
    try:
        yield
    finally:
        _remembered.reset(token)


def involvement(user):
    """Every (service, purpose) whose audiences name this user, worked out in a
    few queries instead of one or two per question (once per `remembered()` block).
    """
    memo = _remembered.get()
    key = getattr(user, 'pk', None)
    if memo is not None and key is not None:
        if key not in memo:
            memo[key] = _involvement(user)
        return memo[key]
    return _involvement(user)


def _involvement(user):
    """Every (service, purpose) whose audiences name this user.

    This is the in-memory twin of `_condition` (which `users_for` uses to find
    recipients): the two must always agree, and a test checks that they do.
    Pass the result to the functions below when asking several questions about
    the same user in one request.
    """
    if not user or not user.is_authenticated or not user.is_active:
        return frozenset()
    from accounts.models import StaffProfile
    from organization.models import Department, Unit

    profile = StaffProfile.objects.filter(user=user).select_related('unit', 'role').first()
    if profile is None or not profile.is_active:
        return frozenset()  # every audience kind requires an active staff profile
    from .models import SupervisorBackup

    supervised = set(Unit.objects.filter(supervisor=user, is_active=True).values_list('id', flat=True))
    # Standing in for a unit's supervisor (2026-12-18).
    supervised |= set(
        SupervisorBackup.objects.filter(person=user, is_active=True, unit__is_active=True).values_list('unit_id', flat=True)
    )
    managed = set(Department.objects.filter(line_manager=user, is_active=True).values_list('id', flat=True))
    unit_id = profile.unit_id if profile.unit_id and profile.unit.is_active else None
    role_id = profile.role_id if profile.role_id and profile.role.is_active else None

    found = set()
    for audience in _audiences():
        if audience.kind == Audience.Kind.UNIT_MEMBERS:
            named = unit_id is not None and audience.unit_id == unit_id
        elif audience.kind == Audience.Kind.UNIT_SUPERVISOR:
            named = audience.unit_id in supervised
        elif audience.kind == Audience.Kind.DEPARTMENT_MANAGER:
            named = audience.department_id in managed
        elif audience.kind == Audience.Kind.PERSON:
            named = audience.person_id == user.pk
        else:
            named = role_id is not None and audience.role_id == role_id
        if named:
            found.add((audience.service, audience.purpose))
    return frozenset(found)


def has_purpose(user, service, *purposes, involved=None):
    involved = involvement(user) if involved is None else involved
    return any((service, purpose) in involved for purpose in purposes)


def can_submit(user, service=None, *, involved=None):
    """For one service, or (no service given) for any of them."""
    involved = involvement(user) if involved is None else involved
    services = [service] if service else Service.values
    return any(has_purpose(user, each, Audience.Purpose.SUBMIT, involved=involved) for each in services)


def can_approve(user, stage=None, service=None, *, involved=None):
    """At one stage or either, for one service or (no service given) any of
    them. A refund's recommendation is not an approval (`can_recommend`)."""
    involved = involvement(user) if involved is None else involved
    if stage == 'recommend':
        return False
    purposes = {
        'first': [Audience.Purpose.FIRST_APPROVAL],
        'final': [Audience.Purpose.FINAL_APPROVAL],
    }.get(stage, [Audience.Purpose.FIRST_APPROVAL, Audience.Purpose.FINAL_APPROVAL])
    services = [service] if service else Service.values
    return any(has_purpose(user, each, *purposes, involved=involved) for each in services)


def can_recommend(user, *, involved=None):
    """Internal Control: recommends refunds to the ED, or sends them back."""
    return has_purpose(user, Service.REFUND, Audience.Purpose.RECOMMEND, involved=involved)


def can_pay_out(user, *, involved=None):
    """Tourism Accounts: marks refund transfers paid out."""
    return has_purpose(user, Service.REFUND, Audience.Purpose.ACCOUNTS, involved=involved)


def can_confirm_payments(user, service=None, *, involved=None):
    """Tourism Accounts: confirms that cash payments arrived (2026-12-21), for
    one service or (no service given) any of them."""
    involved = involvement(user) if involved is None else involved
    services = [service] if service else [each for each in Service.values if each != Service.REFUND]
    return any(has_purpose(user, each, Audience.Purpose.ACCOUNTS, involved=involved) for each in services)


# Purposes that show only reviewed requests; every other purpose shows them all
# (Tourism Accounts and exporters too since 2026-12-21).
REVIEWED_ONLY = (Audience.Purpose.VIEW_REVIEWED,)
FULL_VIEW = tuple(purpose for purpose in Audience.Purpose.values if purpose not in REVIEWED_ONLY)


def viewable_services(user, *, involved=None):
    """The services whose requests this user sees, in full or reviewed only: all
    of them for executives, otherwise those whose audiences (any purpose) name them."""
    if has_global_access(user):
        return list(Service.values)
    involved = involvement(user) if involved is None else involved
    return [service for service in Service.values if has_purpose(user, service, *Audience.Purpose.values, involved=involved)]


def fully_viewable_services(user, *, involved=None):
    """The services whose every request this user sees, reviewed or not."""
    if has_global_access(user):
        return list(Service.values)
    involved = involvement(user) if involved is None else involved
    return [service for service in Service.values if has_purpose(user, service, *FULL_VIEW, involved=involved)]


def reviewable_services(user, *, involved=None):
    involved = involvement(user) if involved is None else involved
    return [service for service in Service.values if has_purpose(user, service, Audience.Purpose.REVIEW, involved=involved)]


def can_review(user, service=None, *, involved=None):
    """For one service, or (no service given) any of them."""
    involved = involvement(user) if involved is None else involved
    services = [service] if service else Service.values
    return any(has_purpose(user, each, Audience.Purpose.REVIEW, involved=involved) for each in services)


def submittable_services(user, *, involved=None):
    involved = involvement(user) if involved is None else involved
    return [service for service in Service.values if has_purpose(user, service, Audience.Purpose.SUBMIT, involved=involved)]


def can_see_review(user, *, involved=None):
    """The daily review page: reviewers, Tourism Accounts, exporters and executives."""
    if has_global_access(user):
        return True
    involved = involvement(user) if involved is None else involved
    purposes = (Audience.Purpose.REVIEW, Audience.Purpose.ACCOUNTS, Audience.Purpose.EXPORT, *REVIEWED_ONLY)
    return any(has_purpose(user, each, *purposes, involved=involved) for each in Service.values)


def reviewed_tab_only(user, *, involved=None):
    """Tourism Accounts: the review page is their Reviewed tab, with the
    reviewed requests only (2026-12-21); everything is on the Requests tab."""
    if has_global_access(user):
        return False
    involved = involvement(user) if involved is None else involved

    def any_service(*purposes):
        return any(has_purpose(user, each, *purposes, involved=involved) for each in Service.values)

    return any_service(Audience.Purpose.ACCOUNTS, *REVIEWED_ONLY) and not any_service(
        Audience.Purpose.REVIEW, Audience.Purpose.SUBMIT,
    )


# Salespeople and their clients (2026-12-21) ----------------------------------

def is_salesperson(user):
    """Whether the user can be a relationship manager, so has clients of their own."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    from clients import people

    return people.relationship_managers().filter(pk=user.pk).exists()


def own_clients_condition(user):
    """The requests of the user's own clients: those that name them as the
    relationship manager, and every request of a client they manage now. When a
    client moves to someone else, the new person sees its history and the old
    one keeps the requests that carry their name."""
    return (
        Q(relationship_manager=user) | Q(client__relationship_manager=user) | Q(cash_client__relationship_manager=user)
        # A refund keeps its credit client but not its cash client.
        | Q(refund__original__cash_client__relationship_manager=user)
    )


def salespeople_of(service_request):
    """Who is told in the portal of what happens on the request as its
    salesperson: its relationship manager and its client's, while they are in Sales."""
    ids = {service_request.relationship_manager_id}
    cash_client = service_request.cash_client
    if service_request.service == Service.REFUND:
        cash_client = service_request.refund.original.cash_client
    for client in (service_request.client, cash_client):
        if client is not None:
            ids.add(client.relationship_manager_id)
    ids.discard(None)
    if not ids:
        return []
    from clients import people

    return list(people.relationship_managers().filter(pk__in=ids))


def visible_condition(user, *, involved=None):
    """A filter on ServiceRequest: every request of the services the user sees in
    full, reviewed requests of those they see reviewed only, anything they
    submitted, and (salespeople) the requests of their own clients. A request
    edited after its review stays visible."""
    involved = involvement(user) if involved is None else involved
    full = fully_viewable_services(user, involved=involved)
    reviewed_only = [service for service in viewable_services(user, involved=involved) if service not in full]
    condition = Q(pk__in=[])
    if Service.REFUND in full and not _sees_refunds_early(user, involved):
        # The ED (and anyone else outside the refund roles) sees a refund once
        # Internal Control has recommended it (stage G).
        from .models import ApprovalDecision

        full = [service for service in full if service != Service.REFUND]
        condition = Q(service=Service.REFUND, pk__in=ApprovalDecision.objects.filter(
            stage='recommend', decision=ApprovalDecision.Decision.APPROVED,
        ).values('request_id'))
    condition |= Q(service__in=full) | Q(submitted_by=user)
    if reviewed_only:
        condition |= Q(service__in=reviewed_only, reviewed_at__isnull=False)
    if is_salesperson(user):
        condition |= own_clients_condition(user)
    return condition


def _sees_refunds_early(user, involved):
    """Who sees refunds before Internal Control recommends them: those who
    submit, first-approve, recommend, review, view, pay out or export them. Not those who only
    give the final approval or are told of them (the ED), nor executives
    outside these audiences."""
    early = [purpose for purpose in FULL_VIEW if purpose not in (
        Audience.Purpose.FINAL_APPROVAL, Audience.Purpose.NOTIFY,
    )]
    return has_purpose(user, Service.REFUND, *early, involved=involved)


def can_view_requests(user, *, involved=None):
    """Whether the requests pages are open to this user: someone in a service's
    audiences, an executive, a salesperson (their clients' requests), or anyone
    who has submitted a request."""
    if viewable_services(user, involved=involved) or is_salesperson(user):
        return True
    if not user or not user.is_authenticated or not user.is_active:
        return False
    from .models import ServiceRequest

    return ServiceRequest.objects.filter(submitted_by=user).exists()
