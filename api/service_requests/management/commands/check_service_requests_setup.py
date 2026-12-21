"""Check that every service request service has the people it needs.

Run after `migrate` on a deploy, and again after the audiences are edited on
the portal's Approval setup page or in Django admin:

    python manage.py check_service_requests_setup            # counts
    python manage.py check_service_requests_setup --people   # and their names

Exits with an error when a service has nobody active who can submit, give the
first approval, give the final approval or review the day's transactions, or
(refunds) recommend them as Internal Control or pay them out as Tourism
Accounts: such a service cannot be used, or its requests would wait forever.
Anything that only makes it less useful (nobody notified, nobody in Tourism
Accounts for another service, an audience naming an inactive unit, a unit with
no supervisor, nobody to export the transactions) is a warning.
"""

from django.core.management.base import BaseCommand, CommandError

from common.users import display_name
from organization.models import Department, Unit
from service_requests.access import users_for
from service_requests.models import Audience, Service
from service_requests.setup import is_required, only_reviewer_approves


def describe(audience):
    """The group an audience row names, in words, and what is wrong with it if anything."""
    if audience.kind in (Audience.Kind.UNIT_MEMBERS, Audience.Kind.UNIT_SUPERVISOR):
        unit = audience.unit
        where = f'{unit.department.code}/{unit.code}' if unit.department_id else unit.code
        if audience.kind == Audience.Kind.UNIT_MEMBERS:
            text, problem = f'members of unit {where}', ''
        else:
            text = f'supervisor of unit {where}'
            problem = 'the unit has no supervisor' if not unit.supervisor_id else ''
        if not unit.is_active:
            problem = 'the unit is inactive'
        return text, problem
    if audience.kind == Audience.Kind.DEPARTMENT_MANAGER:
        department = audience.department
        problem = 'the department has no line manager' if not department.line_manager_id else ''
        if not department.is_active:
            problem = 'the department is inactive'
        return f'line manager of department {department.code}', problem
    if audience.kind == Audience.Kind.PERSON:
        person = audience.person
        profile = getattr(person, 'staff_profile', None)
        active = person.is_active and profile is not None and profile.is_active
        return display_name(person), '' if active else 'the person is inactive'
    role = audience.role
    return f'role {role.code}', '' if role.is_active else 'the role is inactive'


class Command(BaseCommand):
    help = 'Check that every service request service has people to submit, approve and be notified.'

    def add_arguments(self, parser):
        parser.add_argument('--people', action='store_true', help='List the people each purpose resolves to.')

    def handle(self, *args, **options):
        errors, warnings = [], []
        audiences = Audience.objects.filter(is_active=True).select_related(
            'unit__department', 'department', 'role', 'person',
        )

        for service in Service.values:
            label = Service(service).label
            self.stdout.write(self.style.MIGRATE_HEADING(f'\n{label}'))
            for purpose in Audience.Purpose.values:
                if purpose == Audience.Purpose.RECOMMEND and service != Service.REFUND:
                    continue  # only refunds are recommended by Internal Control
                rows = [audience for audience in audiences if audience.service == service and audience.purpose == purpose]
                people = list(users_for(service, purpose).order_by('first_name', 'last_name', 'email'))
                purpose_label = Audience.Purpose(purpose).label
                line = f'  {purpose_label}: {len(people)} active {"person" if len(people) == 1 else "people"}'
                required = is_required(service, purpose)
                if not people and required:
                    self.stdout.write(self.style.ERROR(line))
                    errors.append(f'{label}: nobody active for "{purpose_label}".')
                elif not people:
                    self.stdout.write(self.style.WARNING(line))
                    warnings.append(f'{label}: nobody for "{purpose_label}".')
                else:
                    self.stdout.write(line)
                    alone = only_reviewer_approves(service) if purpose == Audience.Purpose.FIRST_APPROVAL else None
                    if alone:
                        errors.append(
                            f'{label}: {display_name(alone)} is the only first approver and also reviews; nobody can '
                            'give the first approval of what they review.'
                        )
                for audience in rows:
                    text, problem = describe(audience)
                    self.stdout.write(f'      from {text}' + (f'  <- {problem}' if problem else ''))
                    if problem:
                        warnings.append(f'{label} / {purpose_label}: {text}: {problem}.')
                if options['people']:
                    for person in people:
                        self.stdout.write(f'        - {display_name(person)}')

        self.stdout.write(self.style.MIGRATE_HEADING('\nCredit clients'))
        managing = Unit.objects.filter(is_active=True, credit_client_access__in=['manage', 'supervisor_manages'])
        for unit in Unit.objects.filter(is_active=True).exclude(credit_client_access='').select_related('department'):
            where = f'{unit.department.code}/{unit.code}' if unit.department_id else unit.code
            self.stdout.write(f'  unit {where}: {unit.get_credit_client_access_display()}')
        for department in Department.objects.filter(is_active=True, manager_views_credit_clients=True):
            self.stdout.write(f'  department {department.code}: line manager views')
        if not managing.exists():
            errors.append('Credit clients: no active unit can manage them, so nobody can add or edit a client.')
        providers = Unit.objects.filter(is_active=True, provides_relationship_managers=True).select_related('department')
        for unit in providers:
            where = f'{unit.department.code}/{unit.code}' if unit.department_id else unit.code
            self.stdout.write(f'  unit {where}: provides relationship managers')
        if not providers.exists():
            warnings.append('Credit clients: no active unit provides relationship managers, so none can be picked.')

        # Cash clients (2026-12-09; migration organization/0010 sets Accounts and Operations).
        self.stdout.write(self.style.MIGRATE_HEADING('\nCash clients'))
        cash_units = Unit.objects.filter(is_active=True).exclude(cash_client_access='').select_related('department')
        for unit in cash_units:
            where = f'{unit.department.code}/{unit.code}' if unit.department_id else unit.code
            self.stdout.write(f'  unit {where}: {unit.get_cash_client_access_display()}')
        self.stdout.write('  and whoever manages or views credit clients')
        if not cash_units.filter(cash_client_access__in=['manage', 'supervisor_manages']).exists():
            warnings.append(
                'Cash clients: no active unit is set to manage them, so only credit client managers can add them '
                '(Tourism Accounts and Operations should: set "Cash client access" on the unit in Django admin).'
            )

        # Group mailboxes (2026-12-18; migration 0031).
        from service_requests.models import EmailGroup

        self.stdout.write(self.style.MIGRATE_HEADING('\nEmail groups'))
        groups = EmailGroup.objects.filter(is_active=True).select_related('unit__department')
        for group in groups:
            unit = group.unit
            where = f'{unit.department.code}/{unit.code}' if unit.department_id else unit.code
            extra = ', and every request' if group.every_request else ''
            inactive = ' (UNIT INACTIVE: nobody is emailed here)' if not unit.is_active else ''
            self.stdout.write(f'  {group.address}: unit {where}{extra}{inactive}')
        if not groups.exists():
            warnings.append(
                'Email groups: none, so every email goes to each person '
                '(add them in Django admin: Service requests > Email groups).'
            )

        # Supervisor backups (2026-12-18; migration 0032): the head of Operations' backup.
        from service_requests.models import SupervisorBackup

        self.stdout.write(self.style.MIGRATE_HEADING('\nSupervisor backups'))
        backups = SupervisorBackup.objects.filter(is_active=True).select_related('unit__department', 'person')
        for backup in backups:
            unit = backup.unit
            where = f'{unit.department.code}/{unit.code}' if unit.department_id else unit.code
            profile = getattr(backup.person, 'staff_profile', None)
            problem = '' if backup.person.is_active and profile and profile.is_active else ' (INACTIVE: not used)'
            self.stdout.write(f'  unit {where}: {display_name(backup.person)}{problem}')
        if not backups.exists():
            self.stdout.write('  none (add one on the portal\'s Approval setup page)')

        if warnings:
            self.stdout.write(self.style.WARNING('\nWarnings:'))
            for warning in warnings:
                self.stdout.write(self.style.WARNING(f'  - {warning}'))
        if errors:
            self.stdout.write(self.style.ERROR('\nProblems:'))
            for error in errors:
                self.stdout.write(self.style.ERROR(f'  - {error}'))
            raise CommandError(
                f'{len(errors)} problem{"s" if len(errors) != 1 else ""}: add the missing audiences in Django admin '
                '(Service requests > Audiences) or fix the organization records, then run this again.'
            )
        self.stdout.write(self.style.SUCCESS('\nEvery service has people to submit, approve and review.'))
