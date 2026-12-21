"""Each person's own prices (2026-12-09): passengers, applicants, guests and the
people using another service each have the price fields a whole booking had,
checked by the same rules; the request's prices are their totals."""

from service_requests.models import RequestEvent, ServiceRequest
from service_requests.tests.test_api import BASE, RequestTestBase, TravelPackageTests
from service_requests.tests.test_export import ExportTestBase

TWO = ['OKAFOR/NGOZI MRS', 'OKAFOR/EMEKA MR']


def priced(*people):
    return [dict(person) for person in people]


class TicketTests(RequestTestBase):
    def two(self, prices, **overrides):
        return self.ticket(**{
            'passengers': TWO, 'selling_price': ..., 'cost_price': ..., 'participant_prices': prices,
            'amount_paid': '250000', **overrides,
        })

    def test_totals_are_the_sum_of_each_person(self):
        response = self.submit(self.two(priced(
            {'selling_price': '150000', 'cost_price': '140000'},
            {'selling_price': '100000', 'cost_price': '96000'},
        )))
        self.assertEqual(response.status_code, 201, response.data)
        data = response.data
        self.assertEqual((data['selling_price'], data['cost_price'], data['revenue']), ('250000.00', '236000.00', '14000.00'))
        self.assertEqual(data['title'], '[TICKET] Client: [AFRIWINGS_OKAFOR/NGOZI MRS +1 | Amount: ₦250,000]')
        people = data['participant_prices']
        self.assertEqual([person['name'] for person in people], TWO)
        self.assertEqual((people[1]['selling_price'], people[1]['cost_price'], people[1]['revenue']), ('100000.00', '96000.00', '4000.00'))
        self.assertNotIn('published_fare', people[0])
        # Shown in the list's search too, and in the history of a change.
        self.as_user(self.ops_head)
        self.assertEqual(self.client.get(BASE, {'search': 'EMEKA'}).data['count'], 1)

    def test_each_person_has_the_rules_of_a_booking(self):
        details = self.submit(self.two(priced(
            {'selling_price': '150000'},
            {'selling_price': '90000', 'cost_price': '96000'},
        ))).data['error']['details']['participant_prices']
        self.assertEqual(details['0']['cost_price'], ['Cost price is required.'])
        self.assertIn('Selling price is below the cost price', details['1']['selling_price'][0])
        details = self.submit(self.two(priced({'selling_price': '0', 'cost_price': '1'}, {}))).data['error']['details']
        self.assertEqual(details['participant_prices']['0']['selling_price'], ['Selling price must be more than 0.'])
        self.assertEqual(details['participant_prices']['1']['selling_price'], ['Selling price is required.'])

    def test_one_price_per_person(self):
        details = self.submit(self.two(priced({'selling_price': '1', 'cost_price': '1'}))).data['error']['details']
        self.assertIn('each of the 2 people', details['participant_prices'][0])

    def test_no_profit_is_confirmed_once_naming_the_people(self):
        data = self.two(priced(
            {'selling_price': '150000', 'cost_price': '150000'},
            {'selling_price': '100000', 'cost_price': '96000'},
        ), amount_paid='250000')
        details = self.submit(data).data['error']['details']
        self.assertEqual(details['confirm_zero_revenue'], ['There is no profit on OKAFOR/NGOZI MRS. Confirm to submit anyway.'])
        self.assertEqual(self.submit({**data, 'confirm_zero_revenue': True}).status_code, 201)

    def test_the_discount_per_passenger(self):
        response = self.submit(self.two(priced(
            {'published_fare': '100000', 'net_commission': '10000', 'commission_given': '4000', 'selling_price': '95000'},
            {'published_fare': '80000', 'net_commission': '8000', 'commission_given': '3000', 'selling_price': '76000'},
        ), amount_paid='171000'))
        self.assertEqual(response.status_code, 201, response.data)
        data = response.data
        # Cost = published fare - net commission, per passenger.
        self.assertEqual([p['cost_price'] for p in data['participant_prices']], ['90000.00', '72000.00'])
        self.assertEqual(data['participant_prices'][0]['balance_commission'], '6000.00')
        # The booking's discount is the totals.
        self.assertEqual((data['ticket']['published_fare'], data['ticket']['balance_commission']), ('180000.00', '11000.00'))
        self.assertEqual(data['cost_price'], '162000.00')
        # All three for everyone once one passenger has it.
        details = self.submit(self.two(priced(
            {'published_fare': '100000', 'net_commission': '10000', 'commission_given': '4000', 'selling_price': '95000'},
            {'selling_price': '76000', 'cost_price': '70000'},
        ), pnr='XY12345')).data['error']['details']['participant_prices']
        self.assertEqual(set(details['1']), {'published_fare', 'net_commission', 'commission_given'})
        details = self.submit(self.two(priced(
            {'published_fare': '100', 'net_commission': '200', 'commission_given': '50', 'selling_price': '95'},
            {'published_fare': '100', 'net_commission': '10', 'commission_given': '4', 'selling_price': '95'},
        ), pnr='XY12345')).data['error']['details']['participant_prices']
        self.assertEqual(set(details['0']), {'net_commission'})

    def test_in_another_currency(self):
        response = self.submit(self.two(priced(
            {'selling_price': '100', 'cost_price': '90'},
            {'selling_price': '50', 'cost_price': '45'},
        ), pricing_currency='USD', pricing_rate='1500', amount_paid='150', payment_currency='USD', payment_rate='1500'))
        self.assertEqual(response.status_code, 201, response.data)
        data = response.data
        self.assertEqual((data['foreign_selling_price'], data['selling_price']), ('150.00', '225000.00'))
        self.assertEqual(data['participant_prices'][1]['foreign_selling_price'], '50.00')
        self.assertEqual(data['participant_prices'][1]['selling_price'], '75000.00')
        self.assertEqual(data['payment_status'], 'paid')

    def test_credit_is_charged_the_total(self):
        response = self.submit(self.credit_ticket(
            passengers=TWO, selling_price=..., cost_price=...,
            participant_prices=priced({'selling_price': '60000', 'cost_price': '50000'}, {'selling_price': '40000', 'cost_price': '30000'}),
        ))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['credit']['requested_amount'], '100000.00')

    def test_a_form_priced_as_a_whole_still_works(self):
        response = self.submit(self.ticket(passengers=TWO))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data['participant_prices'])
        details = self.submit(self.ticket(pnr='XY12345', selling_price=...)).data['error']['details']
        self.assertEqual(details['selling_price'], ['Selling price is required.'])

    def test_a_change_records_each_persons_prices(self):
        created = self.submit(self.two(priced(
            {'selling_price': '150000', 'cost_price': '140000'}, {'selling_price': '100000', 'cost_price': '96000'},
        ))).data
        self.post_as(self.ops_head, f'{created["id"]}/request-change', {'reason': 'Fare'})
        changed = self.two(priced(
            {'selling_price': '150000', 'cost_price': '140000'}, {'selling_price': '110000', 'cost_price': '96000'},
        ), amount_paid='260000', evidence=created['evidence'])
        response = self.post_as(self.agent, f'{created["id"]}/resubmit', changed)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['selling_price'], '260000.00')
        changes = RequestEvent.objects.get(request_id=created['id'], action='resubmitted').changes
        self.assertIn(['2. OKAFOR/EMEKA MR', 'selling 100,000.00 · cost 96,000.00', 'selling 110,000.00 · cost 96,000.00'], changes)

    def post_as(self, user, path, data):
        self.as_user(user)
        return self.client.post(f'{BASE}/{path}', data, format='json')


class OtherServiceTests(RequestTestBase):
    def other(self, **overrides):
        data = {
            'payment_type': 'cash', 'client_name': 'AFRIWINGS', 'service_type': 'Travel insurance', 'provider': 'AXA',
            'service_date': '2026-10-01', 'duration': '30 days', 'vendor': 'AXA Mansard',
            'beneficiaries': ['ADA OBI', ' ', 'TUNDE  BELLO'],
            'participant_prices': [{'selling_price': '20000', 'cost_price': '15000'}, {'selling_price': '20000', 'cost_price': '15000'}],
            'amount_paid': '40000', 'evidence': self.evidence(key='o.pdf'),
        }
        data.update(overrides)
        return {key: value for key, value in data.items() if value is not ...}

    def post(self, data):
        self.as_user(self.agent)
        return self.client.post(f'{BASE}/other-services', data, format='json')

    def test_the_people_using_it_each_priced(self):
        response = self.post(self.other())
        self.assertEqual(response.status_code, 201, response.data)
        data = response.data
        self.assertEqual(data['other_service']['beneficiaries'], ['ADA OBI', 'TUNDE BELLO'])
        self.assertEqual(data['title'], '[SERVICE] Client: [AFRIWINGS_ADA OBI +1 | Amount: ₦40,000]')
        self.assertEqual(data['selling_price'], '40000.00')
        self.as_user(self.ops_head)
        self.assertEqual(self.client.get(BASE, {'search': 'tunde'}).data['count'], 1)

    def test_prices_need_the_people(self):
        details = self.post(self.other(beneficiaries=[])).data['error']['details']
        self.assertEqual(details['beneficiaries'], ['Add at least one person.'])


class PackageTests(RequestTestBase):
    flight, hotel, package, post = (
        TravelPackageTests.flight, TravelPackageTests.hotel, TravelPackageTests.package, TravelPackageTests.post,
    )

    def test_each_components_people_priced_and_none_at_a_loss(self):
        flight = self.flight(
            passengers=TWO, selling_price=None, cost_price=None,
            participant_prices=priced({'selling_price': '200000', 'cost_price': '190000'}, {'selling_price': '128000', 'cost_price': '132998'}),
        )
        response = self.post(self.package(components=[flight, self.hotel()], travellers=TWO))
        # Refused though the flight and the package make money (2026-12-21), on that person.
        self.assertEqual(response.status_code, 400, response.data)
        people = response.data['error']['details']['components']['0']['participant_prices']
        self.assertEqual(list(people), ['1'])
        self.assertIn('below the cost price', people['1']['selling_price'][0])
        flight['participant_prices'][1]['cost_price'] = '128000'  # no profit on one person is fine
        response = self.post(self.package(components=[flight, self.hotel()], travellers=TWO))
        self.assertEqual(response.status_code, 201, response.data)
        component = response.data['components'][0]
        self.assertEqual((component['selling_price'], component['cost_price']), ('328000.00', '318000.00'))
        self.assertEqual([p['name'] for p in component['participant_prices']], TWO)
        self.assertEqual(response.data['selling_price'], '503000.00')
        self.assertIsNone(response.data['participant_prices'])

    def test_problems_are_on_the_component_and_person(self):
        flight = self.flight(passengers=TWO, selling_price=None, cost_price=None, participant_prices=priced({'selling_price': '1'}, {}))
        components = self.post(self.package(components=[flight])).data['error']['details']['components']
        people = components['0']['participant_prices']
        self.assertEqual(people['0'], {'cost_price': ['Cost price is required.']})
        self.assertEqual(set(people['1']), {'selling_price', 'cost_price'})

    def test_another_service_in_a_package_lists_its_people(self):
        other = {
            'kind': 'other_service', 'service_type': 'Airport protocol', 'provider': 'FAAN', 'service_date': '2026-09-08',
            'duration': '1 day', 'vendor': 'INCEL', 'beneficiaries': ['LADI ADUWAK'],
            'participant_prices': [{'selling_price': '15000', 'cost_price': '10000'}],
        }
        response = self.post(self.package(components=[self.flight(), other], amount_paid='343000'))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['components'][1]['details']['beneficiaries'], ['LADI ADUWAK'])


class ExportTests(ExportTestBase):
    def test_the_people_sheet(self):
        self.as_user(self.agent)
        created = self.client.post(f'{BASE}/tickets', self.ticket(
            passengers=TWO, selling_price=..., cost_price=..., amount_paid='250000',
            participant_prices=priced({'selling_price': '150000', 'cost_price': '140000'}, {'selling_price': '100000', 'cost_price': '96000'}),
        ), format='json').data
        self.as_user(self.ops_head)
        self.client.post(f'{BASE}/{created["id"]}/review')
        workbook = self.workbook(self.export(start=str(ServiceRequest.objects.get().review_day)))
        self.assertIn('People', workbook.sheetnames)
        rows = self.records(workbook['People'])
        self.assertEqual([row['Person'] for row in rows], TWO)
        self.assertEqual(rows[1]['Revenue (NGN)'], 4000)
        self.assertEqual(rows[0]['Reference'], created['reference'])
