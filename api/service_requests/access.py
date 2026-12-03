"""Who takes part in service requests, read from the Audience rows (Django admin).

- submit: may create requests of that service;
- view: may see every request of that service (so does everyone in its other
  purposes; executives with global access see every service);
- notify: told of every request;
- first_approval / final_approval: approve over-limit credit requests.

Only active people count, and only through active units, departments and roles. Superusers and executives can view every request
but submit or approve only if an audience names them, so the approvals stay
with the people they belong to. Nobody approves their own request (services.py).
Whoever submitted a request always sees it, even after leaving its audiences.
"""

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
        return Q(managed_units__id=audience.unit_id, managed_units__is_active=True, staff_profile__is_active=True)
    if audience.kind == Audience.Kind.DEPARTMENT_MANAGER:
        return Q(
            managed_departments__id=audience.department_id, managed_departments__is_active=True,
            staff_profile__is_active=True,
        )
    return Q(
        staff_profile__role_id=audience.role_id, staff_profile__role__is_active=True, staff_profile__is_active=True,
    )


def users_for(service, *purposes):
    """Active users in any of the purposes for the service."""
    audiences = list(_audiences(service, purposes))
    if not audiences:
        return User.objects.none()
    condition = Q()
    for audience in audiences:
        condition |= _condition(audience)
    return User.objects.filter(condition, is_active=True).distinct()


def involvement(user):
    """Every (service, purpose) whose audiences name this user, worked out in a
    few queries instead of one or two per question.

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
    supervised = set(Unit.objects.filter(supervisor=user, is_active=True).values_list('id', flat=True))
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
    """At one stage or either, for one service or (no service given) any of them."""
    involved = involvement(user) if involved is None else involved
    purposes = {
        'first': [Audience.Purpose.FIRST_APPROVAL],
        'final': [Audience.Purpose.FINAL_APPROVAL],
    }.get(stage, [Audience.Purpose.FIRST_APPROVAL, Audience.Purpose.FINAL_APPROVAL])
    services = [service] if service else Service.values
    return any(has_purpose(user, each, *purposes, involved=involved) for each in services)


def viewable_services(user, *, involved=None):
    """The services whose requests this user sees: all of them for executives,
    otherwise those whose audiences (any purpose) name them."""
    if has_global_access(user):
        return list(Service.values)
    involved = involvement(user) if involved is None else involved
    return [service for service in Service.values if has_purpose(user, service, *Audience.Purpose.values, involved=involved)]


def submittable_services(user, *, involved=None):
    involved = involvement(user) if involved is None else involved
    return [service for service in Service.values if has_purpose(user, service, Audience.Purpose.SUBMIT, involved=involved)]


def visible_condition(user, services=None):
    """A filter on ServiceRequest: the user's services, plus anything they submitted."""
    services = viewable_services(user) if services is None else services
    return Q(service__in=services) | Q(submitted_by=user)


def can_view_requests(user, *, involved=None):
    """Whether the requests pages are open to this user: someone in a service's
    audiences, an executive, or anyone who has submitted a request."""
    if viewable_services(user, involved=involved):
        return True
    if not user or not user.is_authenticated or not user.is_active:
        return False
    from .models import ServiceRequest

    return ServiceRequest.objects.filter(submitted_by=user).exists()
