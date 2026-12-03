from django.conf import settings
from django.db import migrations

# Ticket requests as agreed on 2026-11-27, by the codes used in production.
# Afterwards they are edited in Django admin (Service requests > Audiences).
# Anything that does not exist (a fresh or test database) is skipped.
UNIT_ROWS = [
    # (purpose, kind, department code, unit code)
    ('submit', 'unit_members', 'TOURISM', 'operations'),
    ('notify', 'unit_members', 'INTERNAL_CONTROL', 'tourism-internal-control'),
    ('notify', 'unit_supervisor', 'TOURISM', 'operations'),
    ('view', 'unit_members', 'TRADING', 'tourism-accounts'),
    ('first_approval', 'unit_supervisor', 'TOURISM', 'sales'),
    ('first_approval', 'unit_supervisor', 'TOURISM', 'operations'),
]
DEPARTMENT_ROWS = [
    ('notify', 'TOURISM'),
    ('first_approval', 'TOURISM'),
]
ROLE_ROWS = [
    ('notify', 'ED'),
    ('final_approval', 'ED'),
]


def _unit(Unit, unit_code, department_code):
    """The unit by its code in that department; failing that, the only unit with the
    code (it may have moved department). None if missing or ambiguous."""
    unit = Unit.objects.filter(code__iexact=unit_code, department__code__iexact=department_code).first()
    if unit:
        return unit
    matches = list(Unit.objects.filter(code__iexact=unit_code)[:2])
    return matches[0] if len(matches) == 1 else None


def create(apps, schema_editor):
    Audience = apps.get_model('service_requests', 'Audience')
    Unit = apps.get_model('organization', 'Unit')
    Department = apps.get_model('organization', 'Department')
    Role = apps.get_model('organization', 'Role')

    skipped = []
    for purpose, kind, department_code, unit_code in UNIT_ROWS:
        unit = _unit(Unit, unit_code, department_code)
        if unit:
            Audience.objects.get_or_create(service='ticket', purpose=purpose, kind=kind, unit=unit)
        else:
            skipped.append(f'{purpose}: unit {department_code}/{unit_code}')
    for purpose, department_code in DEPARTMENT_ROWS:
        department = Department.objects.filter(code__iexact=department_code).first()
        if department:
            Audience.objects.get_or_create(
                service='ticket', purpose=purpose, kind='department_manager', department=department,
            )
        else:
            skipped.append(f'{purpose}: department {department_code}')
    for purpose, role_code in ROLE_ROWS:
        role = Role.objects.filter(code__iexact=role_code).first()
        if role:
            Audience.objects.get_or_create(service='ticket', purpose=purpose, kind='role', role=role)
        else:
            skipped.append(f'{purpose}: role {role_code}')

    # Say what did not match, so a wrong code shows in the deploy log. Silent on
    # a database with no organization yet, and in test runs.
    if skipped and (Unit.objects.exists() or Department.objects.exists()) and not settings.IS_TESTING:
        print('\n  service_requests 0002: NOT FOUND, these audiences were not created:')
        for line in skipped:
            print(f'    - {line}')
        print('  Add them in Django admin, then run: manage.py check_service_requests_setup')


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0001_initial'),
        ('organization', '0006_set_credit_client_access'),
    ]

    operations = [migrations.RunPython(create, migrations.RunPython.noop)]
