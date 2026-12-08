"""Currencies per section (team review of 2026-12-07): the discount, the
pricing and the cash payment, each in Naira or another currency with its rate."""

from decimal import Decimal

from service_requests.models import ServiceRequest
from service_requests.tests.test_api import BASE, RequestTestBase


class CurrencyTestBase(RequestTestBase):
    def errors(self, data):
        response = self.submit(data)
        self.assertEqual(response.status_code, 400, response.data)
        return response.data['error']['details']

    def created(self, data):
        response = self.submit(data)
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def discount(self, **overrides):
        """A ticket with the discount section, typed in USD by default."""
        data = {
            'published_fare': '1000', 'net_commission': '100', 'commission_given': '40',
            'discount_currency': 'USD', 'discount_rate': '1500',
        }
        data.update(overrides)
        return data


class PricingTests(CurrencyTestBase):
    def test_prices_typed_in_the_currency_and_saved_in_naira_too(self):
        data = self.created(self.ticket(
            pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='90', amount_paid='150000',
        ))
        self.assertEqual((data['selling_price'], data['cost_price'], data['revenue']), ('150000.00', '135000.00', '15000.00'))
        self.assertEqual((data['foreign_selling_price'], data['foreign_cost_price'], data['foreign_revenue']), ('100.00', '90.00', '10.00'))
        self.assertEqual(data['pricing_rate'], '1500')
        self.assertIn('Amount: ₦150,000', data['title'])

    def test_currency_and_rate_must_be_right(self):
        self.assertIn('pricing_rate', self.errors(self.ticket(pricing_currency='USD')))
        self.assertIn('pricing_currency', self.errors(self.ticket(pricing_currency='XYZ', pricing_rate='10')))
        self.assertIn('pricing_rate', self.errors(self.ticket(pricing_currency='USD', pricing_rate='0')))

    def test_naira_clears_a_stray_rate(self):
        data = self.created(self.ticket(pricing_currency='', pricing_rate='1500'))
        self.assertEqual((data['pricing_currency'], data['pricing_rate'], data['foreign_selling_price']), ('', None, None))

    def test_revenue_rules_in_the_currency(self):
        details = self.errors(self.ticket(pricing_currency='USD', pricing_rate='1500', selling_price='90', cost_price='100'))
        self.assertIn('USD -10.00', details['selling_price'][0])
        details = self.errors(self.ticket(
            pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='100', amount_paid='150000',
        ))
        self.assertIn('confirm_zero_revenue', details)


class DiscountTests(CurrencyTestBase):
    def test_discount_in_usd_priced_in_naira(self):
        # Cost = (1,000 - 100) USD x 1,500 = 1,350,000 Naira.
        data = self.created(self.ticket(**self.discount(), selling_price='1400000', amount_paid='1400000'))
        ticket = data['ticket']
        self.assertEqual(data['cost_price'], '1350000.00')
        self.assertEqual((ticket['discount_currency'], ticket['discount_rate']), ('USD', '1500'))
        self.assertEqual((ticket['foreign_published_fare'], ticket['foreign_balance_commission']), ('1000.00', '60.00'))
        self.assertEqual((ticket['published_fare'], ticket['balance_commission']), ('1500000.00', '90000.00'))

    def test_discount_and_pricing_in_the_same_currency(self):
        data = self.created(self.ticket(
            **self.discount(), pricing_currency='USD', pricing_rate='1500', selling_price='950', amount_paid='1425000',
        ))
        self.assertEqual((data['foreign_cost_price'], data['cost_price']), ('900.00', '1350000.00'))
        # One currency has one rate on a transaction.
        details = self.errors(self.ticket(**self.discount(), pricing_currency='USD', pricing_rate='1600', selling_price='950'))
        self.assertIn('already has the rate 1,500', details['pricing_rate'][0])

    def test_discount_converted_into_another_pricing_currency(self):
        # 900 USD x 1,500 / 2,000 = 675 GBP.
        data = self.created(self.ticket(
            **self.discount(), pricing_currency='GBP', pricing_rate='2000', selling_price='700', amount_paid='1400000',
        ))
        self.assertEqual((data['foreign_cost_price'], data['cost_price']), ('675.00', '1350000.00'))

    def test_naira_discount_priced_in_usd(self):
        data = self.created(self.ticket(
            **self.discount(published_fare='150000', net_commission='15000', commission_given='0', discount_currency=''),
            pricing_currency='USD', pricing_rate='1500', selling_price='100', amount_paid='150000',
        ))
        self.assertEqual((data['foreign_cost_price'], data['cost_price']), ('90.00', '135000.00'))
        self.assertEqual(data['ticket']['discount_currency'], '')

    def test_discount_rules_in_its_currency(self):
        details = self.errors(self.ticket(**self.discount(net_commission='1100')))
        self.assertIn('net_commission', details)
        self.assertIn('discount_rate', self.errors(self.ticket(**self.discount(discount_rate=None))))


class PaymentTests(CurrencyTestBase):
    # Short of the selling price is a part payment: it needs a reason, and the
    # balance is compared as typed only when paid in the pricing currency.
    def test_paid_in_usd_for_a_naira_price_is_compared_in_naira(self):
        # 99.50 USD x 1,500 = 149,250 Naira, short of 149,300.
        details = self.errors(self.ticket(payment_currency='USD', payment_rate='1500', amount_paid='99.50'))
        self.assertIn('part_payment_reason', details)
        data = self.created(self.ticket(
            payment_currency='USD', payment_rate='1500', amount_paid='99.50', part_payment_reason='Balance next week', pnr='PARTNG1', evidence=self.evidence(key='part-ng.pdf'),
        ))
        self.assertEqual((data['payment_status'], data['balance_due']), ('partially_paid', {'amount': '50.00', 'currency': 'NGN'}))
        data = self.created(self.ticket(payment_currency='USD', payment_rate='1500', amount_paid='100'))
        self.assertEqual((data['amount_paid'], data['foreign_amount_paid'], data['payment_currency']), ('150000.00', '100.00', 'USD'))

    def test_paid_in_the_pricing_currency_is_compared_as_typed(self):
        common = {'pricing_currency': 'USD', 'pricing_rate': '1500', 'selling_price': '100', 'cost_price': '90'}
        details = self.errors(self.ticket(**common, payment_currency='USD', payment_rate='1500', amount_paid='99'))
        self.assertIn('part_payment_reason', details)
        data = self.created(self.ticket(
            **common, payment_currency='USD', payment_rate='1500', amount_paid='99', part_payment_reason='Balance next week', pnr='PARTUS1', evidence=self.evidence(key='part-us.pdf'),
        ))
        self.assertEqual(data['balance_due'], {'amount': '1.00', 'currency': 'USD'})
        details = self.errors(self.ticket(**common, payment_currency='USD', payment_rate='1400', amount_paid='100'))
        self.assertIn('payment_rate', details)
        data = self.created(self.ticket(**common, payment_currency='USD', payment_rate='1500', amount_paid='100'))
        self.assertEqual(data['payment_status'], 'paid')

    def test_paid_in_naira_for_a_usd_price(self):
        common = {'pricing_currency': 'USD', 'pricing_rate': '1500', 'selling_price': '100', 'cost_price': '90'}
        self.assertIn('part_payment_reason', self.errors(self.ticket(**common, amount_paid='149999')))
        data = self.created(self.ticket(**common, amount_paid='150000'))
        self.assertEqual((data['payment_status'], data['balance_due']), ('paid', {'amount': '0.00', 'currency': 'NGN'}))

    def test_credit_has_no_payment(self):
        data = self.created(self.credit_ticket(payment_currency='USD', payment_rate='1500', amount_paid='5'))
        self.assertEqual((data['amount_paid'], data['payment_currency'], data['foreign_amount_paid']), (None, '', None))


class CreditClientTests(CurrencyTestBase):
    def test_usd_client_is_priced_and_charged_in_usd(self):
        details = self.errors(self.credit_ticket(client=self.client_usd, pricing_currency='GBP', pricing_rate='2000'))
        self.assertIn('Desert Rose is billed in USD', details['pricing_currency'][0])
        data = self.created(self.credit_ticket(
            client=self.client_usd, pricing_rate='1500', selling_price='100', cost_price='98',
            **self.discount(published_fare='150000', net_commission='3000', commission_given='0', discount_currency=''),
        ))
        self.assertEqual((data['pricing_currency'], data['foreign_cost_price']), ('USD', '98.00'))
        self.assertEqual(data['credit']['requested_amount'], '100.00')
        self.client_usd.refresh_from_db()
        self.assertEqual(self.client_usd.credit_utilization, Decimal('100.00'))

    def test_naira_client_is_priced_in_naira(self):
        details = self.errors(self.credit_ticket(pricing_currency='USD', pricing_rate='1500'))
        self.assertIn('billed in Naira', details['pricing_currency'][0])


class PackageTests(CurrencyTestBase):
    def flight(self, **overrides):
        data = {
            'kind': 'ticket', 'passengers': ['LADI ADUWAK'], 'airline': 'VALUEJET', 'pnr': 'MJJGRN',
            'departure_date': '2026-09-08', 'route': 'abv-los', 'vendor': 'INCEL/KIU', 'selling_price': '219',
        }
        data.update(overrides)
        return data

    def package(self, components, **overrides):
        data = {
            'payment_type': 'cash', 'client_name': 'LADI ADUWAK', 'travellers': ['LADI ADUWAK'],
            'travel_start': '2026-09-08', 'package_name': 'Abuja weekend', 'primary_vendor': 'INCEL',
            'components': components, 'evidence': self.evidence(key='pkg.pdf'),
        }
        data.update(overrides)
        return data

    def post(self, data):
        self.as_user(self.agent)
        return self.client.post(f'{BASE}/travel-packages', data, format='json')

    def test_flight_discount_in_its_own_currency(self):
        # The flight's discount is in GBP (200 - 20 = 180 GBP x 2,000 = 360,000 Naira = 240 USD at 1,500).
        flight = self.flight(
            published_fare='200', net_commission='20', commission_given='5', discount_currency='GBP', discount_rate='2000',
            selling_price='250',
        )
        response = self.post(self.package([flight], pricing_currency='USD', pricing_rate='1500', amount_paid='375000'))
        self.assertEqual(response.status_code, 201, response.data)
        component = response.data['components'][0]
        self.assertEqual((component['foreign_cost_price'], component['cost_price']), ('240.00', '360000.00'))
        self.assertEqual(component['details']['discount_currency'], 'GBP')
        self.assertEqual(component['details']['discount_rate'], '2000')
        self.assertEqual(component['details']['foreign_published_fare'], '200.00')
        self.assertEqual(component['details']['published_fare'], '400000.00')

    def test_a_flight_discount_in_the_package_currency_takes_its_rate(self):
        flight = self.flight(
            published_fare='200', net_commission='20', commission_given='5', discount_currency='USD', discount_rate='1400',
            selling_price='250',
        )
        response = self.post(self.package([flight], pricing_currency='USD', pricing_rate='1500', amount_paid='375000'))
        self.assertIn('discount_rate', response.data['error']['details']['components']['0'])


class ResubmitTests(CurrencyTestBase):
    def test_changes_list_the_currency_fields(self):
        created = self.created(self.ticket())
        self.as_user(self.ops_head)
        self.client.post(f'{BASE}/{created["id"]}/request-change', {'reason': 'Priced in USD'}, format='json')
        self.as_user(self.agent)
        response = self.client.post(f'{BASE}/{created["id"]}/resubmit', self.ticket(
            pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='97.53', amount_paid='150000',
        ), format='json')
        self.assertEqual(response.status_code, 200, response.data)
        changes = {row[0]: row[1:] for row in ServiceRequest.objects.get(pk=created['id']).events.first().changes}
        self.assertEqual(changes['Pricing currency'], ['', 'USD'])
        self.assertEqual(changes['Selling price (in pricing currency)'], ['', '100.00'])
        self.assertEqual(changes['Selling price'], ['149,300.00', '150,000.00'])
