from django.conf import settings
from django.db import migrations

# Operations asked to export the reviewed transactions too (2026-12-09), for
# every service, as Tourism Accounts and Tourism Internal Control do (0013, 0018).
SERVICES = ['ticket', 'visa', 'hotel', 'other_service', 'travel_package', 'refund']
DEPARTMENT, UNIT = 'TOURISM', 'operations'


def _unit(Unit):
    """As in 0002: by code in that department, else the only unit with the code."""
    unit = Unit.objects.filter(code__iexact=UNIT, department__code__iexact=DEPARTMENT).first()
    if unit:
        return unit
    matches = list(Unit.objects.filter(code__iexact=UNIT)[:2])
    return matches[0] if len(matches) == 1 else None


def forwards(apps, schema_editor):
    Audience = apps.get_model('service_requests', 'Audience')
    Unit = apps.get_model('organization', 'Unit')

    unit = _unit(Unit)
    if unit is None:
        if Unit.objects.exists() and not settings.IS_TESTING:
            print(f'\n  service_requests 0023: unit {DEPARTMENT}/{UNIT} NOT FOUND; Operations cannot export.')
            print('  Add the audiences in Django admin, then run: manage.py check_service_requests_setup')
        return
    for service in SERVICES:
        Audience.objects.get_or_create(service=service, purpose='export', kind='unit_members', unit=unit)


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0022_evidence_files'),
        ('organization', '0008_sales_provides_relationship_managers'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
