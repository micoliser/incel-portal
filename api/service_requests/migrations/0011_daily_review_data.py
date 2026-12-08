from django.conf import settings
from django.db import migrations
from django.utils import timezone

# The daily review, as agreed at the team review of 2026-12-07 (approved: there
# were no transactions in production yet).
SERVICES = ['ticket', 'visa', 'hotel', 'other_service', 'travel_package']
# (purpose, kind, department code, unit code), for every service.
UNIT_ROWS = [
    ('review', 'unit_supervisor', 'TOURISM', 'operations'),  # the head of Operations
    ('close_day', 'unit_members', 'TRADING', 'tourism-accounts'),
]
ACCOUNTS = ('TRADING', 'tourism-accounts')


def _unit(Unit, unit_code, department_code):
    """As in 0002: by code in that department, else the only unit with the code."""
    unit = Unit.objects.filter(code__iexact=unit_code, department__code__iexact=department_code).first()
    if unit:
        return unit
    matches = list(Unit.objects.filter(code__iexact=unit_code)[:2])
    return matches[0] if len(matches) == 1 else None


def forwards(apps, schema_editor):
    ServiceRequest = apps.get_model('service_requests', 'ServiceRequest')
    Audience = apps.get_model('service_requests', 'Audience')
    Unit = apps.get_model('organization', 'Unit')
    Department = apps.get_model('organization', 'Department')

    # 1. There is no "completed" step any more: completed requests are submitted ones.
    ServiceRequest.objects.filter(status='completed').update(status='submitted')

    # 2. Requests that already went through count as reviewed, each in the day it
    #    was submitted (or, if it needed approval, the day it was approved).
    now = timezone.now()
    for service_request in ServiceRequest.objects.filter(status__in=['submitted', 'approved'], review_day__isnull=True):
        went_through = service_request.created_at
        if service_request.status == 'approved':
            approval = service_request.decisions.filter(decision='approved', stage='final').order_by('-created_at').first()
            went_through = approval.created_at if approval else service_request.updated_at
        service_request.review_status = 'reviewed'
        service_request.review_day = timezone.localdate(went_through)
        service_request.reviewed_at = now
        service_request.save(update_fields=['review_status', 'review_day', 'reviewed_at'])

    # 3. Who reviews and who closes days; Tourism Accounts now sees reviewed requests only.
    skipped = []
    for purpose, kind, department_code, unit_code in UNIT_ROWS:
        unit = _unit(Unit, unit_code, department_code)
        if unit is None:
            skipped.append(f'{purpose}: unit {department_code}/{unit_code}')
            continue
        for service in SERVICES:
            Audience.objects.get_or_create(service=service, purpose=purpose, kind=kind, unit=unit)
    accounts = _unit(Unit, ACCOUNTS[1], ACCOUNTS[0])
    if accounts is not None:
        Audience.objects.filter(purpose='view', unit=accounts).update(purpose='view_reviewed')
    else:
        skipped.append(f'view_reviewed (was view): unit {ACCOUNTS[0]}/{ACCOUNTS[1]}')

    if skipped and (Unit.objects.exists() or Department.objects.exists()) and not settings.IS_TESTING:
        print('\n  service_requests 0011: NOT FOUND, these audiences were not set up:')
        for line in skipped:
            print(f'    - {line}')
        print('  Add them in Django admin, then run: manage.py check_service_requests_setup')


class Migration(migrations.Migration):
    dependencies = [
        ('service_requests', '0010_daily_review'),
        ('organization', '0008_sales_provides_relationship_managers'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
