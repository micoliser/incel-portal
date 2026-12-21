"""Where service request emails go (decided 2026-12-18).

In-app and push notices go to each person told of an event. Emails do not:

- Anyone in a unit with an email group (Internal Control, Tourism Accounts,
  Operations; `EmailGroup` in Django admin) is emailed at the group address,
  once for the whole group, instead of at their own. The submitter is in
  Operations, so they are reached through reservations@.
- Everyone else (the Tourism line manager, the head of Sales, the ED, the MD,
  a request's relationship manager and referrer) is emailed at their own address.
- The person who caused the event is not emailed at their own address, but
  their group still is.
- A group marked `every_request` (Operations) is emailed about every request,
  except when it is someone's turn to decide: that email goes only to them.
"""
from django.conf import settings
from django.db.models import Q

from common.users import display_name
from emails.services.base_email_service import BaseEmailService

from .models import EmailGroup

TEMPLATE = 'emails/service_requests/request_update.html'


def _groups():
    """[(group, set of member user ids)] for the active groups of active units."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    found = []
    for group in EmailGroup.objects.filter(is_active=True, unit__is_active=True).select_related('unit'):
        members = set(
            User.objects.filter(
                Q(staff_profile__unit_id=group.unit_id, staff_profile__is_active=True)
                | Q(managed_units__id=group.unit_id),
            ).values_list('pk', flat=True)
        )
        found.append((group, members))
    return found


def addresses(people, *, actor=None, every_request=False):
    """{address: greeting name} for these people (see the module docstring).
    `every_request` adds the groups emailed about every request."""
    groups = _groups()
    found = {}
    for person in people:
        if person is None or not person.is_active:
            continue
        group = next((group for group, members in groups if person.pk in members), None)
        if group is not None:
            found.setdefault(group.address.lower(), group.name)
            continue
        if actor is not None and person.pk == actor.pk:
            continue
        email = (person.email or '').strip()
        if email:
            found.setdefault(email.lower(), display_name(person))
    if every_request:
        for group, _members in groups:
            if group.every_request:
                found.setdefault(group.address.lower(), group.name)
    return found


def send(found, *, subject, context):
    """One email to each address, greeted by its name."""
    for address, name in found.items():
        BaseEmailService.send_email(
            subject=subject, recipients=[address], template_name=TEMPLATE,
            context={**context, 'recipient_name': name},
        )


def portal_link(path):
    return f'{getattr(settings, "PORTAL_BASE_URL", "")}{path}'
