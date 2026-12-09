from django.conf import settings
from django.db import migrations

# Agreed 2026-12-09: Tourism Accounts and Operations add and edit cash clients.
# Only these two units' new cash_client_access is set; nothing else changes.
UNITS = [('TRADING', 'tourism-accounts'), ('TOURISM', 'operations')]


def _unit(Unit, unit_code, department_code):
    """As in service_requests 0013: by code in that department, else the only unit with the code."""
    unit = Unit.objects.filter(code__iexact=unit_code, department__code__iexact=department_code).first()
    if unit:
        return unit
    matches = list(Unit.objects.filter(code__iexact=unit_code)[:2])
    return matches[0] if len(matches) == 1 else None


def forwards(apps, schema_editor):
    Unit = apps.get_model('organization', 'Unit')
    for department_code, unit_code in UNITS:
        unit = _unit(Unit, unit_code, department_code)
        if unit is None:
            if Unit.objects.exists() and not settings.IS_TESTING:
                print(f'\n  organization 0010: unit {department_code}/{unit_code} NOT FOUND; '
                      'set its cash client access in Django admin (Units).')
            continue
        Unit.objects.filter(pk=unit.pk).update(cash_client_access='manage')


class Migration(migrations.Migration):
    dependencies = [('organization', '0009_cash_client_access')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
