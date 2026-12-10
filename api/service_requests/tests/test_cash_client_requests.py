"""A cash request for a client on the cash client list (2026-12-09)."""

from clients.models import CashClient
from service_requests.models import ServiceRequest
from service_requests.tests.test_export import TODAY, ExportTestBase


class CashClientRequestTests(ExportTestBase):
    def setUp(self):
        super().setUp()
        self.walk_in = CashClient.objects.create(
            name='Bello Stores', tin='87654321', relationship_manager=self.sales_head,
        )

    def test_a_picked_client_gives_its_name(self):
        response = self.submit(self.ticket(client_name='', cash_client_id=str(self.walk_in.id)))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['client_name'], 'Bello Stores')
        self.assertEqual(response.data['cash_client']['name'], 'Bello Stores')
        self.assertEqual(ServiceRequest.objects.get().cash_client, self.walk_in)

    def test_a_typed_name_needs_no_client(self):
        response = self.submit(self.ticket(client_name='Somebody New'))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data['cash_client'])

    def test_inactive_unknown_and_affiliate_are_refused(self):
        self.walk_in.status = CashClient.Status.INACTIVE
        self.walk_in.save()
        response = self.submit(self.ticket(cash_client_id=str(self.walk_in.id)))
        self.assertEqual(response.status_code, 400)
        self.assertIn('inactive', str(response.data['error']['details']['cash_client_id']))
        response = self.submit(self.ticket(cash_client_id='00000000-0000-0000-0000-000000000000'))
        self.assertIn('cash_client_id', response.data['error']['details'])
        response = self.submit(self.ticket(party_type='affiliate', cash_client_id=str(self.walk_in.id)))
        self.assertIn('cash_client_id', response.data['error']['details'])

    def test_ignored_on_credit(self):
        credit = self.submit(self.credit_ticket(cash_client_id=str(self.walk_in.id)))
        self.assertEqual(credit.status_code, 201, credit.data)
        self.assertIsNone(credit.data['cash_client'])

    def test_submitters_can_search_the_list(self):
        self.as_user(self.agent)
        response = self.client.get('/api/v1/cash-clients', {'search': 'bello'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['name'] for row in response.data['results']], ['Bello Stores'])
        self.assertEqual(self.client.post('/api/v1/cash-clients', {'name': 'X'}, format='json').status_code, 403)

    def test_the_export_says_whether_it_is_on_file(self):
        self.reviewed(self.ticket(client_name='', cash_client_id=str(self.walk_in.id)))
        self.reviewed(self.ticket(pnr='TYPED12', client_name='Somebody New', evidence=self.evidence(key='t.pdf')))
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Tickets'])
        found = {row['Client']: row for row in rows}
        self.assertEqual((found['Bello Stores']['Cash client on file'], found['Bello Stores']['Client TIN']), ('Yes', '87654321'))
        self.assertEqual(found['Somebody New']['Cash client on file'], 'No')

    def test_a_change_can_swap_it_for_a_typed_name(self):
        created = self.submit(self.ticket(cash_client_id=str(self.walk_in.id))).data
        self.post(f'{created["id"]}/request-change', {'reason': 'Wrong client'}, user=self.ops_head)
        data = self.ticket(client_name='Typed Instead', cash_client_id=None, evidence=created['evidence'])
        response = self.post(f'{created["id"]}/resubmit', data, user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        request = ServiceRequest.objects.get()
        self.assertEqual((request.client_name, request.cash_client), ('Typed Instead', None))
