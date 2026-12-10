"""Who can be a relationship manager or a referrer.

- Relationship manager: an in-house person who manages the client. For now the
  members and supervisor of units marked "provides relationship managers"
  (Tourism / Sales, organization migration 0008), set in Django admin.
- Referrer: whoever introduced the client. For now any active member of staff.

Both are optional, on credit clients and on cash service requests. A credit
request copies its client's two people when it is submitted.
"""

from django.contrib.auth import get_user_model
from django.db.models import Q

from .validation import FieldError

User = get_user_model()

RELATIONSHIP_MANAGER = 'relationship_manager'
REFERRER = 'referrer'
KINDS = (RELATIONSHIP_MANAGER, REFERRER)


def staff():
    """Active users with an active staff profile: the organization's members."""
    return User.objects.filter(is_active=True, staff_profile__is_active=True)


def relationship_managers():
    return staff().filter(
        Q(staff_profile__unit__provides_relationship_managers=True, staff_profile__unit__is_active=True)
        | Q(managed_units__provides_relationship_managers=True, managed_units__is_active=True)
    ).distinct()


def referrers():
    return staff()


def choices(kind):
    return relationship_managers() if kind == RELATIONSHIP_MANAGER else referrers()


LABELS = {RELATIONSHIP_MANAGER: 'Relationship manager', REFERRER: 'Referrer'}
NOT_ALLOWED = {
    RELATIONSHIP_MANAGER: 'Choose a member of Sales (the units that provide relationship managers).',
    REFERRER: 'Choose an active member of staff.',
}


def _by_email(kind):
    def clean(value):
        """An import cell: the person's email, or blank for nobody."""
        text = '' if value is None else str(value).strip()
        if not text:
            return None
        person = choices(kind).filter(email__iexact=text).first()
        if person is None:
            raise FieldError(f'{LABELS[kind]} "{text}" is not found. {NOT_ALLOWED[kind]}')
        return person
    return clean


clean_relationship_manager_email = _by_email(RELATIONSHIP_MANAGER)
clean_referrer_email = _by_email(REFERRER)
