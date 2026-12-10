from django.conf import settings
from django.db import migrations


def flag_sales(apps, schema_editor):
    """Relationship managers come from Tourism / Sales for now (agreed 2026-12-07).
    Afterwards this is set on the unit in Django admin, not in code."""
    Unit = apps.get_model('organization', 'Unit')
    Department = apps.get_model('organization', 'Department')

    units = Unit.objects.filter(code__iexact='sales', department__code__iexact='TOURISM')
    if not units.exists():
        # It may have moved department: the only unit with the code.
        matches = Unit.objects.filter(code__iexact='sales')
        units = matches if matches.count() == 1 else Unit.objects.none()
    updated = units.update(provides_relationship_managers=True)

    # Say what did not match, so a wrong code shows in the deploy log. Silent on
    # a database with no organization yet, and in test runs.
    if not updated and (Unit.objects.exists() or Department.objects.exists()) and not settings.IS_TESTING:
        print('\n  organization 0008: NOT FOUND, unit TOURISM/sales was not set to provide relationship managers.')
        print('  Tick "Provides relationship managers" on the Sales unit in Django admin.')


class Migration(migrations.Migration):
    dependencies = [
        ('organization', '0007_unit_provides_relationship_managers'),
    ]

    operations = [
        migrations.RunPython(flag_sales, migrations.RunPython.noop),
    ]
