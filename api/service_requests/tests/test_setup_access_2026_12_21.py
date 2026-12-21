"""The Approval setup page's other settings (2026-12-21): client access, Sales
units, view-only access, shared emails and the roles that see everything."""

from applications.models import AuditLog
from clients.people import relationship_managers
from clients.permissions import can_manage_clients, can_view_cash_clients, can_view_clients
from common.permissions import has_global_access
from organization.models import Unit
from service_requests import access, mailing
from service_requests.models import EmailGroup
from service_requests.tests.test_review import ReviewTestBase

SETUP = '/api/v1/service-requests/setup'


class SettingsTests(ReviewTestBase):
    def setUp(self):
        super().setUp()
        EmailGroup.objects.all().delete()
        Unit.objects.update(credit_client_access='', cash_client_access='', provides_relationship_managers=False)
        self.root = self.person('root', self.trading)
        self.root.is_superuser = True
        self.root.save()
        self.member = self.person('salesperson', self.tourism, self.sales)

    def call(self, method, path, body=None, user=None):
        self.as_user(user or self.root)
        return getattr(self.client, method)(f'{SETUP}{path}', body or {}, format='json')

    def unit(self, unit, **body):
        return self.call('patch', f'/units/{unit.pk}', body)

    def fresh(self, user):
        return type(user).objects.get(pk=user.pk)

    def test_superusers_only(self):
        for user in (self.ed, self.md_user, self.ops_head):
            for method, path in (
                ('patch', f'/units/{self.sales.pk}'), ('patch', f'/departments/{self.tourism.pk}'),
                ('patch', f'/roles/{self.role_md.pk}'), ('post', '/email-groups'),
            ):
                self.assertEqual(self.call(method, path, user=user).status_code, 403, (user, path))

    def test_client_access(self):
        response = self.unit(self.sales, credit_client_access='view')
        self.assertEqual(response.status_code, 200, response.data)
        row = response.data['credit_client_units'][0]
        self.assertEqual((row['id'], row['access']), (str(self.sales.pk), 'view'))
        self.assertIn(self.member.email, [person['email'] for person in row['people']])
        member = self.fresh(self.member)
        # Credit client access covers cash clients too.
        self.assertTrue(can_view_clients(member) and can_view_cash_clients(member))
        self.assertFalse(can_manage_clients(member))
        # Only the supervisor: the members see nothing.
        self.assertEqual(self.unit(self.sales, credit_client_access='supervisor_views').status_code, 200)
        self.assertFalse(can_view_clients(self.fresh(self.member)))
        self.assertTrue(can_view_clients(self.fresh(self.sales_head)))
        self.assertEqual(self.unit(self.sales, credit_client_access='', cash_client_access='view').status_code, 200)
        member = self.fresh(self.member)
        self.assertTrue(can_view_cash_clients(member))
        self.assertFalse(can_view_clients(member))
        self.assertEqual(self.unit(self.sales, credit_client_access='everything').status_code, 400)
        self.assertEqual(self.unit(self.sales).status_code, 400)

    def test_someone_must_be_left_to_manage_clients(self):
        self.unit(self.sales, credit_client_access='manage')
        response = self.unit(self.sales, credit_client_access='view')
        self.assertEqual(response.status_code, 409)
        self.sales.refresh_from_db()
        self.assertEqual(self.sales.credit_client_access, 'manage')
        self.unit(self.operations, credit_client_access='supervisor_manages')
        self.assertEqual(self.unit(self.sales, credit_client_access='view').status_code, 200)

    def test_a_line_manager_views_clients(self):
        self.assertFalse(can_view_clients(self.fresh(self.manager)))
        response = self.call('patch', f'/departments/{self.tourism.pk}', {'manager_views_credit_clients': True})
        self.assertEqual([row['label'] for row in response.data['client_departments']], ['Tourism'])
        self.assertTrue(can_view_clients(self.fresh(self.manager)))

    def test_a_sales_unit(self):
        self.assertFalse(access.is_salesperson(self.fresh(self.member)))
        response = self.unit(self.sales, provides_relationship_managers=True)
        self.assertEqual([row['label'] for row in response.data['sales_units']], ['Sales (Tourism)'])
        self.assertTrue(access.is_salesperson(self.fresh(self.member)))
        self.assertIn(self.member, relationship_managers())
        self.unit(self.sales, provides_relationship_managers=False)
        self.assertNotIn(self.member, relationship_managers())

    def test_a_role_that_sees_everything(self):
        role = self.member.staff_profile.role
        response = self.call('patch', f'/roles/{role.pk}', {'has_global_access': True})
        self.assertIn(role.name, [row['label'] for row in response.data['global_roles']])
        self.assertTrue(has_global_access(self.fresh(self.member)))
        self.call('patch', f'/roles/{role.pk}', {'has_global_access': False})
        self.assertFalse(has_global_access(self.fresh(self.member)))
        # Nothing else about a role changes here.
        self.assertEqual(self.call('patch', f'/roles/{role.pk}', {'name': 'Boss'}).status_code, 400)

    def test_view_only_access(self):
        self.assertFalse(access.can_view_requests(self.outsider))
        response = self.call('post', '/groups', {
            'services': ['ticket'], 'purpose': 'view', 'kind': 'person', 'person_id': self.outsider.id,
        })
        self.assertEqual(response.status_code, 201, response.data)
        created = self.submit(self.ticket()).data
        allowed = self.get(created['id'], self.outsider)['allowed']
        self.assertFalse(allowed['approve'] or allowed['review'] or allowed['cancel'])

    def test_a_shared_address(self):
        body = {'name': 'Sales team', 'address': 'Sales@Example.com', 'unit_id': str(self.sales.pk)}
        response = self.call('post', '/email-groups', body)
        self.assertEqual(response.status_code, 201, response.data)
        group = response.data['email_groups'][0]
        self.assertEqual((group['address'], group['every_request']), ('sales@example.com', False))
        self.assertEqual(mailing.addresses([self.member]), {'sales@example.com': 'Sales team'})
        # One address for a unit, and one unit for an address.
        self.assertIn('unit_id', str(self.call('post', '/email-groups', {**body, 'address': 'other@example.com'}).data))
        self.assertIn('address', str(self.call('post', '/email-groups', {**body, 'unit_id': str(self.operations.pk)}).data))
        self.assertEqual(self.call('post', '/email-groups', {**body, 'address': 'nonsense'}).status_code, 400)

        path = f'/email-groups/{group["id"]}'
        response = self.call('patch', path, {'every_request': True, 'name': 'Sales desk'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(mailing.addresses([], every_request=True), {'sales@example.com': 'Sales desk'})
        # Removed: they are emailed at their own address. Added again: the same record.
        self.assertEqual(self.call('delete', path).data['email_groups'], [])
        self.assertEqual(list(mailing.addresses([self.member])), [self.member.email])
        self.assertEqual(self.call('delete', path).status_code, 409)
        self.assertEqual(self.call('patch', path, {'name': 'X'}).status_code, 409)
        again = self.call('post', '/email-groups', body).data['email_groups'][0]
        self.assertEqual((again['id'], again['every_request']), (group['id'], False))

    def test_every_change_is_audited(self):
        self.unit(self.sales, credit_client_access='view', provides_relationship_managers=False)
        log = AuditLog.objects.get(action='SERVICE_REQUESTS_SETTING_CHANGED')  # only what changed
        self.assertEqual(log.metadata_json['before'], 'No access')
        self.assertEqual(log.metadata_json['after'], 'Everyone in the unit can view')
        self.assertEqual((log.metadata_json['setting'], log.actor_user), ('Credit client access', self.root))

    def test_a_change_in_django_admin_is_audited(self):
        from django.contrib import admin
        from django.test import RequestFactory

        request = RequestFactory().post('/')
        request.user = self.root
        self.sales.provides_relationship_managers = True
        admin.site._registry[Unit].save_model(request, self.sales, None, True)
        log = AuditLog.objects.get(action='SERVICE_REQUESTS_SETTING_CHANGED')
        self.assertEqual((log.metadata_json['setting'], log.metadata_json['after']), ('Is a Sales unit', 'Yes'))
