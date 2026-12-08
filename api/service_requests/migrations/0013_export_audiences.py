from django.conf import settings
from django.db import migrations

# The export, as agreed at the team review of 2026-12-07: Tourism Accounts and
# Tourism Internal Control export the reviewed transactions, for every service.
SERVICES = ['ticket', 'visa', 'hotel', 'other_service', 'travel_package']
UNITS = [
    ('TRADING', 'tourism-accounts'),
    ('INTERNAL_CONTROL', 'tourism-internal-control'),
]


def _unit(Unit, unit_code, department_code):
    """As in 0002: by code in that department, else the only unit with the code."""
    unit = Unit.objects.filter(code__iexact=unit_code, department__code__iexact=department_code).first()
    if unit:
        return unit
    matches = list(Unit.objects.filter(code__iexact=unit_code)[:2])
    return matches[0] if len(matches) == 1 else None


def forwards(apps, schema_editor):
    Audience = apps.get_model('service_requests', 'Audience')
    Unit = apps.get_model('organization', 'Unit')
    Department = apps.get_model('organization', 'Department')

    skipped = []
    for department_code, unit_code in UNITS:
        unit = _unit(Unit, unit_code, department_code)
        if unit is None:
            skipped.append(f'export: unit {department_code}/{unit_code}')
            continue
        for service in SERVICES:
            Audience.objects.get_or_create(service=service, purpose='export', kind='unit_members', unit=unit)

    if skipped and (Unit.objects.exists() or Department.objects.exists()) and not settings.IS_TESTING:
        print('\n  service_requests 0013: NOT FOUND, these audiences were not set up:')
        for line in skipped:
            print(f'    - {line}')
        print('  Add them in Django admin, then run: manage.py check_service_requests_setup')


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0012_export_purpose'),
        ('organization', '0008_sales_provides_relationship_managers'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
