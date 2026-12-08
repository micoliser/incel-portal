"""Team review 2026-12-07: the new discount formula, and the relationship
manager and referrer on every request (copied from the client on credit,
picked on cash)."""

from applications.models import AuditLog
from service_requests.models import ServiceRequest
from service_requests.tests.test_api import BASE, RequestTestBase


class PeopleOnRequestsTests(RequestTestBase):
    def setUp(self):
        super().setUp()
        self.sales.provides_relationship_managers = True
        self.sales.save()
        self.client_ngn.relationship_manager = self.sales_head
        self.client_ngn.referrer = self.controller
        self.client_ngn.save()

    def test_cash_request_takes_the_picked_people(self):
        response = self.submit(self.ticket(
            relationship_manager_id=str(self.sales_head.id), referrer_id=str(self.agent2.id),
        ))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['relationship_manager']['email'], 'saleshead@example.com')
        self.assertEqual(response.data['referrer']['email'], 'agent2@example.com')
        log = AuditLog.objects.filter(target_id=str(response.data['id'])).latest('created_at')
        self.assertEqual(log.metadata_json['referrer_id'], str(self.agent2.id))

    def test_cash_people_are_optional_and_checked(self):
        response = self.submit(self.ticket())
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data['relationship_manager'])
        details = self.submit(self.ticket(
            pnr='XY12345', relationship_manager_id=str(self.agent2.id), evidence=self.evidence(key='b.pdf'),
        )).data['error']['details']
        self.assertIn('relationship_manager_id', details)

    def test_credit_request_copies_the_clients_people(self):
        # Whatever the form sends, a credit request takes its client's people.
        response = self.submit(self.credit_ticket(
            relationship_manager_id=None, referrer_id=str(self.agent2.id),
        ))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['relationship_manager']['id'], self.sales_head.id)
        self.assertEqual(response.data['referrer']['id'], self.controller.id)
        # A later change to the client does not change the request.
        self.client_ngn.referrer = None
        self.client_ngn.save()
        request = ServiceRequest.objects.get(pk=response.data['id'])
        self.assertEqual(request.referrer, self.controller)

    def test_list_filters(self):
        first = self.submit(self.credit_ticket()).data
        self.submit(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf'))).data
        self.as_user(self.agent)
        listed = self.client.get(BASE, {'relationship_manager_id': str(self.sales_head.id)}).data['results']
        self.assertEqual([row['id'] for row in listed], [str(first['id'])])
        listed = self.client.get(BASE, {'referrer_id': str(self.controller.id)}).data['results']
        self.assertEqual([row['id'] for row in listed], [str(first['id'])])
        self.assertEqual(self.client.get(BASE, {'referrer_id': 'nope'}).status_code, 400)

    def test_submitters_can_list_people(self):
        self.as_user(self.agent)
        response = self.client.get('/api/v1/clients/people', {'kind': 'relationship_manager'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([person['email'] for person in response.data['results']], ['saleshead@example.com'])


class DiscountFormulaTests(RequestTestBase):
    def test_cost_is_published_fare_minus_net_commission(self):
        response = self.submit(self.ticket(
            published_fare='500000', net_commission='40000', commission_given='15000', cost_price=None,
            selling_price='470000', amount_paid='470000',
        ))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['cost_price'], '460000.00')
        self.assertEqual(response.data['ticket']['balance_commission'], '25000.00')
        self.assertEqual(response.data['revenue'], '10000.00')
