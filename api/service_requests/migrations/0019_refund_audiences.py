from django.conf import settings
from django.db import migrations

# Refunds (stage G) involve the same people as tickets: they are submitted by
# Operations, first-approved by the same three approvers, approved by the ED,
# reviewed by the head of Operations and closed by Tourism Accounts. Tourism
# Internal Control recommends them to the ED. This only adds audience rows;
# afterwards refunds are edited on their own in Django admin.
CONTROL = ('INTERNAL_CONTROL', 'tourism-internal-control')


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

    for row in Audience.objects.filter(service='ticket'):
        Audience.objects.get_or_create(
            service='refund', purpose=row.purpose, kind=row.kind,
            unit_id=row.unit_id, department_id=row.department_id, role_id=row.role_id,
            defaults={'is_active': row.is_active},
        )
    department_code, unit_code = CONTROL
    unit = _unit(Unit, unit_code, department_code)
    if unit is not None:
        Audience.objects.get_or_create(service='refund', purpose='recommend', kind='unit_members', unit=unit)
    elif (Unit.objects.exists() or Department.objects.exists()) and not settings.IS_TESTING:
        print('\n  service_requests 0019: NOT FOUND, this audience was not set up:')
        print(f'    - recommend (refunds): unit {department_code}/{unit_code}')
        print('  Add it in Django admin, then run: manage.py check_service_requests_setup')


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0018_refunds'),
        ('organization', '0008_sales_provides_relationship_managers'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
