"""The portal's Approval setup page (2026-12-21): who does what at each stage of
each service, read and changed by superusers without Django admin.

It edits the same `Audience` rows (access.py) and `SupervisorBackup` rows. It
never adds, removes or reorders stages: those are fixed in the code. A group is
removed by switching its row off, so adding it again brings the same row back.
Changes apply at once, to requests already waiting too, as who may act is
worked out from the rows each time. Every change is in the audit log. The
page's other settings (clients, Sales, emails, wider access) are in
setup_access.py.
"""

from django.db import transaction
from rest_framework import serializers

from audit import log_audit
from audit.actions import AuditAction
from common.exceptions import Conflict
from common.serializers import UserSummarySerializer
from common.users import display_name
from organization.models import Department, Role, Unit

from . import access, setup_access
from .models import Audience, Service, SupervisorBackup

Purpose = Audience.Purpose
Kind = Audience.Kind

# (purpose, name, what it does), in the order a request meets them.
STAGES = [
    (Purpose.SUBMIT, 'Submits', 'Makes the requests, and changes and cancels their own.'),
    (Purpose.NOTIFY, 'Told of every request', 'Told when a request is made, approved, rejected, cancelled or voided.'),
    (Purpose.REVIEW, "Head of Operations' review",
     'Reviews a request before its approvals and each day\'s transactions, and decides edits asked for.'),
    (Purpose.FIRST_APPROVAL, 'First approval', 'Any one of these people approves first.'),
    (Purpose.RECOMMEND, "Internal Control's check", 'Checks a refund after the first approval, before the final approval.'),
    (Purpose.FINAL_APPROVAL, 'Final approval', 'Any one of these people approves last.'),
    (Purpose.ACCOUNTS, 'Tourism Accounts', 'Confirms that cash payments arrived, pays out refunds, records repayments, and is told when a day is reviewed.'),
    (Purpose.EXPORT, 'Exports', 'Downloads the transactions as an Excel file.'),
    (Purpose.VIEW, 'Can view every request',
     'Opens and comments on every request, and does nothing else. Everyone named above can view them already.'),
    (Purpose.VIEW_REVIEWED, 'Can view reviewed requests only',
     'Opens and comments on requests once they are reviewed, and does nothing else.'),
]
# Stages where someone acts on a request: their main people are emailed at its turn (2026-12-22).
TURN_STAGES = (Purpose.REVIEW, Purpose.FIRST_APPROVAL, Purpose.RECOMMEND, Purpose.FINAL_APPROVAL)
# Nobody here means requests that cannot be made or would wait forever.
# (Tourism Accounts confirms every cash payment since 2026-12-21.)
REQUIRED = (Purpose.SUBMIT, Purpose.REVIEW, Purpose.FIRST_APPROVAL, Purpose.FINAL_APPROVAL, Purpose.ACCOUNTS)
# Needed by refunds only: Internal Control checks them.
REQUIRED_FOR_REFUNDS = (Purpose.RECOMMEND,)

TARGETS = {
    Kind.UNIT_MEMBERS: 'unit', Kind.UNIT_SUPERVISOR: 'unit', Kind.DEPARTMENT_MANAGER: 'department',
    Kind.ROLE: 'role', Kind.PERSON: 'person',
}


def only_reviewer_approves(service):
    """The first approver, when there is only one and they also review: they
    cannot do both on one request (2026-12-21), so what they review would wait
    forever. None otherwise."""
    approvers = list(access.users_for(service, Purpose.FIRST_APPROVAL)[:2])
    if len(approvers) == 1 and access.users_for(service, Purpose.REVIEW).filter(pk=approvers[0].pk).exists():
        return approvers[0]
    return None


def is_required(service, purpose):
    return purpose in REQUIRED or (service == Service.REFUND and purpose in REQUIRED_FOR_REFUNDS)


def stages_of(service):
    return [stage for stage in STAGES if stage[0] != Purpose.RECOMMEND or service == Service.REFUND]


def stage_name(purpose):
    return next(name for key, name, _help in STAGES if key == purpose)


def group_label(audience):
    """The group a row names, in words."""
    if audience.kind == Kind.PERSON:
        return display_name(audience.person)
    return {
        Kind.UNIT_MEMBERS: lambda: f'Everyone in {audience.unit}',
        Kind.UNIT_SUPERVISOR: lambda: f'The supervisor of {audience.unit}',
        Kind.DEPARTMENT_MANAGER: lambda: f'The line manager of {audience.department.name}',
        Kind.ROLE: lambda: f'Everyone with the role {audience.role.name}',
    }[audience.kind]()


# Reading ---------------------------------------------------------------------

def _rows():
    return Audience.objects.filter(is_active=True).select_related('unit__department', 'department', 'role', 'person')


def _sorted(users):
    return sorted(users, key=lambda user: (display_name(user).lower(), user.pk))


def describe():
    """Every service, its stages, the groups in each and the people they name now."""
    rows = list(_rows())
    # The same group is in most stages of every service: look its people up once.
    people = {}

    def named(audience):
        key = (audience.kind, audience.unit_id, audience.department_id, audience.role_id, audience.person_id)
        if key not in people:
            people[key] = list(access.people_named(audience))
        return people[key]

    services = []
    for service in Service.values:
        stages = []
        for purpose, name, text in stages_of(service):
            here = [row for row in rows if row.service == service and row.purpose == purpose]
            everyone = {user for row in here for user in named(row)}
            stages.append({
                'purpose': purpose,
                'label': name,
                'description': text,
                'required': is_required(service, purpose),
                'can_add': True,
                'can_mark_main': purpose in TURN_STAGES,
                'groups': [
                    {
                        'id': str(row.pk), 'kind': row.kind, 'label': group_label(row), 'is_main': row.is_main,
                        'people': UserSummarySerializer(_sorted(named(row)), many=True).data,
                    }
                    for row in sorted(here, key=lambda row: group_label(row).lower())
                ],
                'people_count': len(everyone),
            })
        services.append({'service': service, 'label': Service(service).label, 'stages': stages})
    backups = SupervisorBackup.objects.filter(is_active=True).select_related('unit__department', 'unit__supervisor', 'person')
    access_settings = setup_access.describe()
    return {
        'services': services,
        'backups': [
            {
                'id': str(backup.pk), 'unit': {'id': backup.unit_id, 'label': str(backup.unit)},
                'supervisor': display_name(backup.unit.supervisor) if backup.unit.supervisor_id else '',
                'person': UserSummarySerializer(backup.person).data,
            }
            for backup in backups
        ],
        'options': {
            'units': [
                {'id': unit.pk, 'label': str(unit), 'supervisor': display_name(unit.supervisor) if unit.supervisor_id else ''}
                for unit in Unit.objects.filter(is_active=True).select_related('department', 'supervisor').order_by('name')
            ],
            'departments': [
                {
                    'id': department.pk, 'label': department.name,
                    'manager': display_name(department.line_manager) if department.line_manager_id else '',
                }
                for department in Department.objects.filter(is_active=True).select_related('line_manager').order_by('name')
            ],
            'roles': [{'id': role.pk, 'label': role.name} for role in Role.objects.filter(is_active=True).order_by('name')],
            # A backup stands in for the head of Operations: the supervisor who reviews.
            'access_levels': access_settings.pop('access_levels'),
            'backup_units': [
                {'id': unit.pk, 'label': str(unit), 'supervisor': display_name(unit.supervisor) if unit.supervisor_id else ''}
                for unit in _backup_units()
            ],
        },
        **access_settings,
    }


def _backup_units():
    """The units whose supervisor reviews requests (Operations)."""
    reviewing = Audience.objects.filter(is_active=True, purpose=Purpose.REVIEW, kind=Kind.UNIT_SUPERVISOR)
    return Unit.objects.filter(is_active=True, pk__in=reviewing.values('unit_id')).select_related('department', 'supervisor')


# Changing --------------------------------------------------------------------

class AddGroupSerializer(serializers.Serializer):
    """A group for a stage, of one service or several at once."""

    services = serializers.MultipleChoiceField(choices=Service.choices, allow_empty=False)
    purpose = serializers.ChoiceField(choices=[stage[0] for stage in STAGES])
    kind = serializers.ChoiceField(choices=Kind.choices)
    unit_id = serializers.PrimaryKeyRelatedField(
        source='unit', queryset=Unit.objects.filter(is_active=True), required=False, allow_null=True,
    )
    department_id = serializers.PrimaryKeyRelatedField(
        source='department', queryset=Department.objects.filter(is_active=True), required=False, allow_null=True,
    )
    role_id = serializers.PrimaryKeyRelatedField(
        source='role', queryset=Role.objects.filter(is_active=True), required=False, allow_null=True,
    )
    person_id = serializers.PrimaryKeyRelatedField(
        source='person', queryset=access.User.objects.filter(is_active=True, staff_profile__is_active=True),
        required=False, allow_null=True,
    )

    def validate(self, attrs):
        target = TARGETS[attrs['kind']]
        if not attrs.get(target):
            raise serializers.ValidationError({f'{target}_id': f'Choose the {target}.'})
        if attrs['purpose'] == Purpose.RECOMMEND and set(attrs['services']) != {Service.REFUND}:
            raise serializers.ValidationError({'services': "Internal Control's check is a stage of refunds only."})
        attrs['target'] = {target: attrs[target]}
        return attrs


class BackupSerializer(serializers.Serializer):
    unit_id = serializers.PrimaryKeyRelatedField(source='unit', queryset=Unit.objects.filter(is_active=True))
    person_id = serializers.PrimaryKeyRelatedField(
        source='person', queryset=access.User.objects.filter(is_active=True, staff_profile__is_active=True),
    )

    def validate(self, attrs):
        if not _backup_units().filter(pk=attrs['unit'].pk).exists():
            raise serializers.ValidationError({'unit_id': "This unit's supervisor does not review requests."})
        if attrs['unit'].supervisor_id == attrs['person'].pk:
            raise serializers.ValidationError({'person_id': 'This person is already the supervisor.'})
        return attrs


def _lock():
    """One setup change at a time, so two people cannot each remove the last
    but one from a stage."""
    list(Audience.objects.select_for_update().order_by('pk').values_list('pk', flat=True))


def _staffed():
    """The required stages someone active is in: {(service, purpose)}."""
    return {
        (service, purpose)
        for service in Service.values
        for purpose, _name, _help in stages_of(service)
        if is_required(service, purpose) and access.users_for(service, purpose).exists()
        and not (purpose == Purpose.FIRST_APPROVAL and only_reviewer_approves(service))
    }


def _check_still_staffed(before):
    """Refuse (and roll back) a removal that leaves a required stage with nobody."""
    emptied = sorted(before - _staffed())
    if emptied:
        service, purpose = emptied[0]
        alone = only_reviewer_approves(service) if purpose == Purpose.FIRST_APPROVAL else None
        if alone:
            raise Conflict(
                f'Only {display_name(alone)} would be left in "{stage_name(purpose)}" for '
                f'{Service(service).label.lower()} requests, and they cannot approve what they review. '
                'Add someone else first.'
            )
        raise Conflict(
            f'Someone must be left in "{stage_name(purpose)}" for {Service(service).label.lower()} requests, '
            'or they would wait forever. Add someone else first.'
        )


def audit_group(action, audience, *, user, request):
    log_audit(
        action=action, request=request, actor_user=user, target_type='service_request_audience', target_id=str(audience.pk),
        metadata={
            'service': Service(audience.service).label, 'stage': stage_name(audience.purpose),
            'group': group_label(audience), 'kind': audience.kind,
        },
    )


def add_group(data, *, user, request=None):
    """Put a group in a stage of each chosen service; a service that has it already is left as it is."""
    added = []
    with transaction.atomic():
        _lock()
        for service in Service.values:
            if service not in data['services']:
                continue
            same = {'service': service, 'purpose': data['purpose'], 'kind': data['kind'], **data['target']}
            rows = Audience.objects.filter(**same)
            if rows.filter(is_active=True).exists():
                continue
            audience = rows.first()
            if audience is None:
                audience = Audience.objects.create(**same)
            else:
                audience.is_active = True
                audience.save(update_fields=['is_active', 'updated_at'])
            added.append(audience)
        if not added:
            raise Conflict('This group is already in this stage.')
        for audience in added:
            audit_group(AuditAction.SERVICE_REQUESTS_STAGE_GROUP_ADDED, audience, user=user, request=request)
    return added


def remove_group(audience, *, user, every_service=False, request=None):
    """Take a group out of a stage (of every service that has it there, if asked)."""
    with transaction.atomic():
        _lock()
        rows = Audience.objects.filter(
            is_active=True, purpose=audience.purpose, kind=audience.kind, unit=audience.unit,
            department=audience.department, role=audience.role, person=audience.person,
        ).select_related('unit__department', 'department', 'role', 'person')
        if not every_service:
            rows = rows.filter(service=audience.service)
        rows = list(rows)
        if not rows:
            raise Conflict('This group is no longer in this stage.')
        before = _staffed()
        for row in rows:
            row.is_active = False
            row.save(update_fields=['is_active', 'updated_at'])
        _check_still_staffed(before)
        for row in rows:
            audit_group(AuditAction.SERVICE_REQUESTS_STAGE_GROUP_REMOVED, row, user=user, request=request)
    return rows


def set_main(audience, is_main, *, user, every_service=False, request=None):
    """Tick a group as a main one of its stage, or untick it (of every service
    that has it there, if asked). Only stages where someone acts."""
    if audience.purpose not in TURN_STAGES:
        raise Conflict('Only the people who review, approve or check requests can be the main ones.')
    with transaction.atomic():
        rows = Audience.objects.filter(
            is_active=True, purpose=audience.purpose, kind=audience.kind, unit=audience.unit,
            department=audience.department, role=audience.role, person=audience.person,
        ).select_related('unit__department', 'department', 'role', 'person')
        if not every_service:
            rows = rows.filter(service=audience.service)
        rows = [row for row in rows.select_for_update(of=('self',)) if row.is_main != is_main]
        for row in rows:
            row.is_main = is_main
            row.save(update_fields=['is_main', 'updated_at'])
            log_audit(
                action=AuditAction.SERVICE_REQUESTS_STAGE_GROUP_MAIN_SET, request=request, actor_user=user,
                target_type='service_request_audience', target_id=str(row.pk),
                metadata={
                    'service': Service(row.service).label, 'stage': stage_name(row.purpose),
                    'group': group_label(row), 'kind': row.kind, 'is_main': is_main,
                },
            )
    return rows


def audit_backup(backup, *, user, request=None):
    log_audit(
        action=AuditAction.SERVICE_REQUESTS_BACKUP_SET, request=request, actor_user=user,
        target_type='supervisor_backup', target_id=str(backup.pk),
        metadata={'unit': str(backup.unit), 'person': backup.person.email, 'is_active': backup.is_active},
    )


def add_backup(data, *, user, request=None):
    with transaction.atomic():
        _lock()
        backup, created = SupervisorBackup.objects.get_or_create(unit=data['unit'], person=data['person'])
        if not created:
            if backup.is_active:
                raise Conflict('This person is already a backup.')
            backup.is_active = True
            backup.save(update_fields=['is_active', 'updated_at'])
        audit_backup(backup, user=user, request=request)
    return backup


def remove_backup(backup, *, user, request=None):
    with transaction.atomic():
        _lock()
        backup = SupervisorBackup.objects.select_for_update(of=('self',)).select_related('unit', 'person').get(pk=backup.pk)
        if not backup.is_active:
            raise Conflict('This person is no longer a backup.')
        before = _staffed()
        backup.is_active = False
        backup.save(update_fields=['is_active', 'updated_at'])
        _check_still_staffed(before)
        audit_backup(backup, user=user, request=request)
    return backup
