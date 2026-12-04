from django.db import migrations


def forwards(apps, schema_editor):
    """Travel packages involve the same people as tickets (agreed 2026-12-03),
    and every PNR already held by a live ticket goes into the PNR register."""
    Audience = apps.get_model('service_requests', 'Audience')
    TicketDetails = apps.get_model('service_requests', 'TicketDetails')
    PnrClaim = apps.get_model('service_requests', 'PnrClaim')
    for row in Audience.objects.filter(service='ticket'):
        Audience.objects.get_or_create(
            service='travel_package', purpose=row.purpose, kind=row.kind,
            unit_id=row.unit_id, department_id=row.department_id, role_id=row.role_id,
            defaults={'is_active': row.is_active},
        )
    for ticket in TicketDetails.objects.exclude(active_pnr__isnull=True):
        PnrClaim.objects.get_or_create(pnr=ticket.active_pnr, defaults={'request_id': ticket.request_id})


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0005_travel_package'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
