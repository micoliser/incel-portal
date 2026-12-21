"""The Sales-to-Operations workflow (2026-12-10): Tourism Accounts and the head
of Sales are told of every submission and can see the requests; the head of
Sales views clients but otherwise only approves; Sales members get nothing."""
from clients.permissions import client_rights
from organization.models import Unit
from service_requests.models import Audience
from service_requests.tests.test_api import BASE
from service_requests.tests.test_review import ReviewTestBase


class WorkflowTests(ReviewTestBase):
    def setUp(self):
        super().setUp()
        # As migrations service_requests/0029 and organization/0012 set them up.
        for service in ('ticket', 'visa', 'hotel', 'other_service', 'travel_package', 'refund'):
            Audience.objects.create(service=service, purpose='notify', kind='unit_members', unit=self.accounts)
            Audience.objects.create(service=service, purpose='notify', kind='unit_supervisor', unit=self.sales)
        self.sales.credit_client_access = Unit.CreditClientAccess.SUPERVISOR_VIEWS
        self.sales.save()
        self.sales_member = self.person('salesrep', self.tourism, self.sales)

    def test_accounts_and_the_head_of_sales_are_told_of_a_submission(self):
        created = self.submit(self.ticket())
        self.assertEqual(created.status_code, 201, created.data)
        told = self.told('service_request_submitted')
        self.assertTrue({'acc@example.com', 'saleshead@example.com'} <= told, told)
        self.assertNotIn('salesrep@example.com', told)
        # Both see it before it is reviewed.
        for user in (self.accountant, self.sales_head):
            detail = self.get(created.data['id'], user)
            self.assertEqual(detail['id'], created.data['id'], user)

    def test_the_head_of_sales_only_views_and_approves(self):
        created = self.submit(self.ticket()).data
        allowed = self.get(created['id'], self.sales_head)['allowed']
        self.assertEqual([action for action, can in allowed.items() if can], [])  # nothing to approve on this one
        self.assertEqual(self.submit(self.ticket(pnr='SALES1'), user=self.sales_head).status_code, 403)
        self.assertEqual(self.post(f'{created["id"]}/review', user=self.sales_head).status_code, 403)
        self.as_user(self.sales_head)
        self.assertEqual(self.client.get(f'{BASE}/export', {'start': created['review_day'] or '2026-12-10'}).status_code, 403)
        # A request over the limit: the first approval is theirs to give.
        over = self.submit(self.credit_ticket(pnr='OVER01', selling_price='900000', cost_price='800000')).data
        self.assertFalse(self.get(over['id'], self.sales_head)['allowed']['approve'])  # the head of Operations first
        self.send_for_approval(over['id'])
        self.assertTrue(self.get(over['id'], self.sales_head)['allowed']['approve'])

    def test_the_head_of_sales_views_clients_and_sales_members_do_not(self):
        self.assertEqual(
            client_rights(self.sales_head), {'view': True, 'manage': False, 'view_cash': True, 'manage_cash': False},
        )
        self.assertEqual(
            client_rights(self.sales_member), {'view': False, 'manage': False, 'view_cash': False, 'manage_cash': False},
        )
        self.as_user(self.sales_head)
        self.assertEqual(self.client.get('/api/v1/clients').status_code, 200)
        self.assertEqual(self.client.post('/api/v1/clients', {'name': 'X'}, format='json').status_code, 403)
