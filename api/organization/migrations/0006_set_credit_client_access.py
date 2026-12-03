from django.conf import settings
from django.db import migrations


def grant(apps, schema_editor):
    """Credit client rights as agreed (2026-11-27), by the codes used in production:
    the Tourism / Operations supervisor and every member of Tourism Accounts manage;
    Tourism / Operations and Tourism Internal Control members view; the Tourism
    line manager views. Afterwards they are set on the records (Django admin), not
    in code. Units that do not exist are skipped."""
    Department = apps.get_model('organization', 'Department')
    Unit = apps.get_model('organization', 'Unit')

    updated = {
        'unit TOURISM/operations (supervisor manages)': Unit.objects.filter(
            code__iexact='operations', department__code__iexact='TOURISM',
        ).update(credit_client_access='supervisor_manages'),
        'unit tourism-accounts (manage)': Unit.objects.filter(
            code__iexact='tourism-accounts',
        ).update(credit_client_access='manage'),
        'unit tourism-internal-control (view)': Unit.objects.filter(
            code__iexact='tourism-internal-control',
        ).update(credit_client_access='view'),
        'department TOURISM (manager views)': Department.objects.filter(
            code__iexact='TOURISM',
        ).update(manager_views_credit_clients=True),
    }
    # Say what did not match, so a wrong code shows in the deploy log. Silent on
    # a database with no organization yet, and in test runs.
    missing = [name for name, count in updated.items() if not count]
    if missing and (Unit.objects.exists() or Department.objects.exists()) and not settings.IS_TESTING:
        print('\n  organization 0006: NOT FOUND, credit client rights not set for:')
        for name in missing:
            print(f'    - {name}')
        print('  Set them in Django admin (Units / Departments).')


class Migration(migrations.Migration):
    dependencies = [
        ('organization', '0005_credit_client_access'),
    ]

    operations = [
        migrations.RunPython(grant, migrations.RunPython.noop),
    ]
