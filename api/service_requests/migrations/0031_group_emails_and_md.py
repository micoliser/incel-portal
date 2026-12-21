from django.conf import settings
from django.db import migrations

# Decided 2026-12-18 (production check of service requests):
# - Emails to Internal Control, Tourism Accounts and Operations go to their
#   shared mailboxes instead of to each person; reservations@ is also emailed
#   about every request. Edited afterwards in Django admin (Email groups).
# - The MD backs up the ED: every audience the ED role is in (told of every
#   request, final approval) is given to the MD role as well.
GROUPS = [
    # (name, address, department code, unit code, every request)
    ('Internal Control', 'internalcontrol@inceltourism.com', 'INTERNAL_CONTROL', 'tourism-internal-control', False),
    ('Finance', 'finance@inceltourism.com', 'TRADING', 'tourism-accounts', False),
    ('Reservations', 'reservations@inceltourism.com', 'TOURISM', 'operations', True),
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
    EmailGroup = apps.get_model('service_requests', 'EmailGroup')
    Unit = apps.get_model('organization', 'Unit')
    Role = apps.get_model('organization', 'Role')
    loud = Unit.objects.exists() and not settings.IS_TESTING

    for name, address, department, code, every_request in GROUPS:
        unit = _unit(Unit, department, code)
        if unit is None:
            if loud:
                print(f'\n  service_requests 0031: unit {department}/{code} NOT FOUND; {address} not set up.')
                print('  Add it in Django admin (Service requests > Email groups).')
            continue
        EmailGroup.objects.get_or_create(
            address=address, defaults={'name': name, 'unit': unit, 'every_request': every_request},
        )

    ed = Role.objects.filter(code__iexact='ED').first()
    md = Role.objects.filter(code__iexact='MD').first()
    if ed is None or md is None:
        if loud:
            print('\n  service_requests 0031: role ED or MD NOT FOUND; the MD was not made the ED\'s backup.')
            print('  Add the MD role to the ED\'s audiences in Django admin.')
        return
    for audience in Audience.objects.filter(kind='role', role=ed):
        Audience.objects.get_or_create(
            service=audience.service, purpose=audience.purpose, kind='role', role=md,
            defaults={'is_active': audience.is_active},
        )


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0030_email_groups'),
        ('organization', '0012_sales_head_views_clients'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
