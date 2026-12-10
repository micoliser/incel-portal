from django.conf import settings
from django.db import migrations

# Told of every submission (2026-12-10, the Sales-to-Operations workflow):
# Tourism Accounts (every member) and the head of Sales (the TOURISM/sales
# supervisor), for every service. Being told of a service also lets them see
# all of its requests; neither gets any other action (the head of Sales already
# gives first approvals).
SERVICES = ['ticket', 'visa', 'hotel', 'other_service', 'travel_package', 'refund']
ROWS = [
    # (kind, department code, unit code)
    ('unit_members', 'TRADING', 'tourism-accounts'),
    ('unit_supervisor', 'TOURISM', 'sales'),
]


def _unit(Unit, department, code):
    """As in 0002: by code in that department, else the only unit with the code."""
    unit = Unit.objects.filter(code__iexact=code, department__code__iexact=department).first()
    if unit:
        return unit
    matches = list(Unit.objects.filter(code__iexact=code)[:2])
    return matches[0] if len(matches) == 1 else None


def forwards(apps, schema_editor):
    Audience = apps.get_model('service_requests', 'Audience')
    Unit = apps.get_model('organization', 'Unit')
    for kind, department, code in ROWS:
        unit = _unit(Unit, department, code)
        if unit is None:
            if Unit.objects.exists() and not settings.IS_TESTING:
                print(f'\n  service_requests 0029: unit {department}/{code} NOT FOUND; not told of submissions.')
                print('  Add the "notify" audiences in Django admin, then run: manage.py check_service_requests_setup')
            continue
        for service in SERVICES:
            Audience.objects.get_or_create(service=service, purpose='notify', kind=kind, unit=unit)


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0028_retry_tokens'),
        ('organization', '0012_sales_head_views_clients'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
