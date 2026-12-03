from django.db import migrations

NEW_SERVICES = ['visa', 'hotel', 'other_service']


def copy(apps, schema_editor):
    """Visas, hotel bookings and other services involve the same people as
    tickets (agreed 2026-11-30): copy every ticket audience to each of them.
    Afterwards each service is edited on its own in Django admin."""
    Audience = apps.get_model('service_requests', 'Audience')
    for row in Audience.objects.filter(service='ticket'):
        for service in NEW_SERVICES:
            Audience.objects.get_or_create(
                service=service, purpose=row.purpose, kind=row.kind,
                unit_id=row.unit_id, department_id=row.department_id, role_id=row.role_id,
                defaults={'is_active': row.is_active},
            )


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0003_visa_hotel_other_service'),
    ]

    operations = [migrations.RunPython(copy, migrations.RunPython.noop)]
