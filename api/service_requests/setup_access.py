"""The rest of the Approval setup page (2026-12-21): the settings that used to be
in Django admin only. Who sees and manages clients, which units are Sales, the
shared email addresses and the roles that see everything.

These are the same records Django admin edits (`Unit`, `Department`, `Role`,
`EmailGroup`), so the two always agree. Changes apply at once. Every change,
from here or from Django admin, is in the audit log (`audit_changes`).
"""

from collections import defaultdict

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import serializers

from audit import log_audit
from audit.actions import AuditAction
from common.exceptions import Conflict
from common.serializers import UserSummarySerializer
from common.users import display_name
from organization.models import Department, Role, Unit

from .models import EmailGroup

User = get_user_model()
Access = Unit.CreditClientAccess

# What each level means, in the order offered.
ACCESS_LEVELS = [
    (Access.VIEW, 'Everyone in the unit can view'),
    (Access.SUPERVISOR_VIEWS, 'Only the supervisor can view'),
    (Access.SUPERVISOR_MANAGES, 'Everyone can view, the supervisor can add and edit'),
    (Access.MANAGE, 'Everyone in the unit can add and edit'),
]
ACCESS_TEXT = {'': 'No access', **{str(value): text for value, text in ACCESS_LEVELS}}

# The settings of each record: {model: {field: its name in the audit log}}.
SETTINGS = {
    Unit: {
        'credit_client_access': 'Credit client access',
        'cash_client_access': 'Cash client access',
        'provides_relationship_managers': 'Is a Sales unit',
    },
    Department: {'manager_views_credit_clients': 'Line manager views clients'},
    Role: {'has_global_access': 'Sees everything in the portal'},
    EmailGroup: {
        'name': 'Email name', 'address': 'Shared email address', 'unit': 'Unit emailed at the shared address',
        'every_request': 'Emailed about every request', 'is_active': 'Shared email address in use',
    },
}


# Reading ---------------------------------------------------------------------

def _summaries(users):
    found = {user.pk: user for user in users if user is not None and user.is_active}
    ordered = sorted(found.values(), key=lambda user: (display_name(user).lower(), user.pk))
    return UserSummarySerializer(ordered, many=True).data


def describe():
    from clients.people import staff

    everyone = list(staff().select_related('staff_profile__role'))
    by_unit, by_role = defaultdict(list), defaultdict(list)
    for user in everyone:
        by_unit[user.staff_profile.unit_id].append(user)
        by_role[user.staff_profile.role_id].append(user)
    units = list(Unit.objects.filter(is_active=True).select_related('department', 'supervisor').order_by('name'))

    def client_access(field):
        rows = []
        for unit in units:
            level = getattr(unit, field)
            if not level:
                continue
            people = [unit.supervisor]
            if level != Access.SUPERVISOR_VIEWS:
                people += by_unit[unit.pk]
            rows.append({
                'id': str(unit.pk), 'label': str(unit), 'access': level, 'access_label': ACCESS_TEXT[level],
                'supervisor': display_name(unit.supervisor) if unit.supervisor_id else '', 'people': _summaries(people),
            })
        return rows

    groups = EmailGroup.objects.filter(is_active=True).select_related('unit__department', 'unit__supervisor')
    return {
        'credit_client_units': client_access('credit_client_access'),
        'cash_client_units': client_access('cash_client_access'),
        'client_departments': [
            {'id': str(department.pk), 'label': department.name, 'people': _summaries([department.line_manager])}
            for department in Department.objects.filter(
                is_active=True, manager_views_credit_clients=True,
            ).select_related('line_manager').order_by('name')
        ],
        'sales_units': [
            {'id': str(unit.pk), 'label': str(unit), 'people': _summaries([unit.supervisor, *by_unit[unit.pk]])}
            for unit in units if unit.provides_relationship_managers
        ],
        'email_groups': [
            {
                'id': str(group.pk), 'name': group.name, 'address': group.address,
                'unit': {'id': str(group.unit_id), 'label': str(group.unit)}, 'every_request': group.every_request,
                'unit_active': group.unit.is_active,
                'people': _summaries([group.unit.supervisor, *by_unit[group.unit_id]]),
            }
            for group in groups
        ],
        'global_roles': [
            {'id': str(role.pk), 'label': role.name, 'people': _summaries(by_role[role.pk])}
            for role in Role.objects.filter(is_active=True, has_global_access=True).order_by('name')
        ],
        # Read only: superusers are made in Django admin.
        'superusers': _summaries(User.objects.filter(is_superuser=True)),
        'access_levels': [{'value': str(value), 'label': text} for value, text in ACCESS_LEVELS],
    }


# Changing --------------------------------------------------------------------

class UnitSerializer(serializers.ModelSerializer):
    credit_client_access = serializers.ChoiceField(choices=Access.choices, allow_blank=True)
    cash_client_access = serializers.ChoiceField(choices=Access.choices, allow_blank=True)

    class Meta:
        model = Unit
        fields = list(SETTINGS[Unit])


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = list(SETTINGS[Department])


class RoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = list(SETTINGS[Role])


class EmailGroupSerializer(serializers.ModelSerializer):
    # Checked below, whatever the case, and with a removed address allowed back.
    address = serializers.EmailField()
    unit_id = serializers.PrimaryKeyRelatedField(source='unit', queryset=Unit.objects.filter(is_active=True))
    every_request = serializers.BooleanField(required=False)

    class Meta:
        model = EmailGroup
        fields = ['name', 'address', 'unit_id', 'every_request']

    def validate_address(self, value):
        return value.strip().lower()


def values(obj):
    """The record's settings, in words, for the audit log."""
    found = {}
    for field in SETTINGS[type(obj)]:
        value = getattr(obj, field)
        if field in ('credit_client_access', 'cash_client_access'):
            value = ACCESS_TEXT[value]
        elif isinstance(value, bool):
            value = 'Yes' if value else 'No'
        found[field] = str(value)
    return found


def audit_changes(obj, before, *, user, request=None):
    """One entry for each setting that changed. `before`: `values()` before, or {} for a new record."""
    target = obj.address if isinstance(obj, EmailGroup) else str(obj)
    for field, value in values(obj).items():
        if before.get(field) == value:
            continue
        log_audit(
            action=AuditAction.SERVICE_REQUESTS_SETTING_CHANGED, request=request, actor_user=user,
            target_type=type(obj)._meta.model_name, target_id=str(obj.pk),
            metadata={
                'setting': SETTINGS[type(obj)][field], 'target': target, 'before': before.get(field, ''), 'after': value,
            },
        )


def _lock_units():
    """One change of the units at a time, so two people cannot each take away
    one of the last two that manage credit clients."""
    list(Unit.objects.select_for_update().order_by('pk').values_list('pk', flat=True))


def _somebody_manages_clients():
    from clients.people import staff

    return (
        staff().filter(staff_profile__unit__is_active=True, staff_profile__unit__credit_client_access=Access.MANAGE).exists()
        or Unit.objects.filter(
            is_active=True, credit_client_access=Access.SUPERVISOR_MANAGES, supervisor__is_active=True,
        ).exists()
    )


def change(obj, data, *, user, request=None):
    """Save the settings sent for a unit, department or role."""
    with transaction.atomic():
        if isinstance(obj, Unit):
            _lock_units()
        obj = type(obj).objects.select_for_update().get(pk=obj.pk)
        before, managed = values(obj), _somebody_manages_clients()
        for field, value in data.items():
            setattr(obj, field, value)
        obj.save(update_fields=[*data, 'updated_at'])
        if managed and not _somebody_manages_clients():
            raise Conflict(
                'Someone must be left who can add and edit credit clients. Give another unit that access first.'
            )
        audit_changes(obj, before, user=user, request=request)
    return obj


def _check_email_group(data, group=None):
    others = EmailGroup.objects.filter(is_active=True).exclude(pk=group.pk if group else None)
    if 'address' in data and others.filter(address__iexact=data['address']).exists():
        raise serializers.ValidationError({'address': 'This address is already used for another unit.'})
    if 'unit' in data and others.filter(unit=data['unit']).exists():
        # Only one of them would get the unit's emails.
        raise serializers.ValidationError({'unit_id': 'This unit already has a shared address. Change that one instead.'})


def save_email_group(data, *, group=None, user, request=None):
    """Add a shared address, or change one. A removed address added again is the same record."""
    with transaction.atomic():
        list(EmailGroup.objects.select_for_update().order_by('pk').values_list('pk', flat=True))
        if group is not None:
            group = EmailGroup.objects.select_related('unit__department').get(pk=group.pk)
            if not group.is_active:
                raise Conflict('This shared address was removed.')
        _check_email_group(data, group)
        removed = EmailGroup.objects.filter(is_active=False, address__iexact=data.get('address', ''))
        if group is None:
            group = removed.select_related('unit__department').first()
            before = values(group) if group else {}
            group = group or EmailGroup()
            group.every_request = False
            group.is_active = True
        else:
            if removed.exists():
                raise serializers.ValidationError({
                    'address': 'This address was used before. Remove this one, then add that address again.',
                })
            before = values(group)
        for field, value in data.items():
            setattr(group, field, value)
        group.save()
        audit_changes(group, before, user=user, request=request)
    return group


def remove_email_group(group, *, user, request=None):
    with transaction.atomic():
        group = EmailGroup.objects.select_for_update(of=('self',)).select_related('unit__department').get(pk=group.pk)
        if not group.is_active:
            raise Conflict('This shared address was already removed.')
        before = values(group)
        group.is_active = False
        group.save(update_fields=['is_active', 'updated_at'])
        audit_changes(group, before, user=user, request=request)
    return group


class AuditedSettingsAdmin:
    """For Django admin: the same settings changed there are in the audit log too."""

    def save_model(self, request, obj, form, change):
        old = type(obj).objects.filter(pk=obj.pk).first() if change else None
        # A new unit, department or role starts from the defaults.
        before = values(old) if old else ({} if isinstance(obj, EmailGroup) else values(type(obj)()))
        super().save_model(request, obj, form, change)
        audit_changes(obj, before, user=request.user, request=request)
