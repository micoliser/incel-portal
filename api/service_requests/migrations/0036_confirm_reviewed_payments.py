"""Tourism Accounts confirms cash payments from 2026-12-21. Payments on
transactions already reviewed count as confirmed (with no date or name), so
Accounts starts without a backlog; the rest are confirmed after their review.
One edited since its review and not reviewed again is among the rest: its
payment may have changed (audit 2026-12-21 S-1).
Adding a payment is no longer asked for: requests to add one that are still
open are cleared, so the submitter can add it straight away."""

from django.db import migrations
from django.db.models import F


def forwards(apps, _schema_editor):
    ServiceRequest = apps.get_model('service_requests', 'ServiceRequest')
    RequestPayment = apps.get_model('service_requests', 'RequestPayment')
    ServiceRequest.objects.filter(
        payment_type='cash', amount_paid__gt=0, reviewed_at__isnull=False, review_status='reviewed',
        payment_confirmation='',
    ).exclude(service='refund').update(payment_confirmation='confirmed')
    # A payment added since the last review has not been reviewed yet.
    RequestPayment.objects.filter(
        payment_confirmation='', request__reviewed_at__isnull=False, created_at__lte=F('request__reviewed_at'),
    ).update(payment_confirmation='confirmed')
    ServiceRequest.objects.filter(edit_kind='payment').update(edit_status='', edit_kind='', edit_reason='')


class Migration(migrations.Migration):

    dependencies = [('service_requests', '0035_payment_confirmation')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
