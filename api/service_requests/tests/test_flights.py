"""Tickets of several flights, each with its own route and date (2026-12-21)."""

from service_requests import services
from service_requests.export import transaction_columns
from service_requests.models import RequestEvent, ServiceRequest, TicketDetails
from service_requests.tests.test_api import BASE, RequestTestBase, TravelPackageTests
from service_requests.tests.test_export import TODAY, ExportTestBase

TRIP = [
    {'route': 'los-dxb', 'date': '2027-01-10'},
    {'route': 'DXB-LHR', 'date': '2027-01-15'},
    {'route': 'LHR-LOS', 'date': '2027-01-28'},
]
STORED = [{**flight, 'route': flight['route'].upper()} for flight in TRIP]
TEXT = 'LOS-DXB, 10 Jan 2027; DXB-LHR, 15 Jan 2027; LHR-LOS, 28 Jan 2027'


def of_flights(flights, **extra):
    """What the form sends for "Multiple flights": the rows, no route or dates of its own."""
    return {'flights': flights, 'route': ..., 'departure_date': ..., **extra}


class TicketTests(RequestTestBase):
    def errors(self, flights, **extra):
        response = self.submit(self.ticket(**of_flights(flights, **extra)))
        self.assertEqual(response.status_code, 400, response.data)
        return response.data['error']['details']

    def test_the_route_and_dates_come_from_the_flights(self):
        response = self.submit(self.ticket(**of_flights(TRIP)))
        self.assertEqual(response.status_code, 201, response.data)
        ticket = response.data['ticket']
        self.assertEqual(ticket['flights'], STORED)
        self.assertEqual(
            (ticket['route'], ticket['departure_date'], ticket['return_date']),
            ('LOS-DXB-LHR-LOS', '2027-01-10', '2027-01-28'),
        )

    def test_a_gap_in_the_route_and_no_way_back(self):
        flights = [
            {'route': 'LOS-DOH-JFK', 'date': '2027-01-10'}, {'route': 'JFK-LHR', 'date': '2027-01-10'},
            {'route': 'CDG-ACC', 'date': '2027-01-20'},
        ]
        ticket = self.submit(self.ticket(**of_flights(flights))).data['ticket']
        self.assertEqual((ticket['route'], ticket['return_date']), ('LOS-DOH-JFK-LHR, CDG-ACC', None))

    def test_one_way_and_return_forms_are_as_before(self):
        for pnr, extra in (('AAAAA1', {}), ('AAAAA2', {'flights': None, 'return_date': '2026-12-24'})):
            response = self.submit(self.ticket(
                pnr=pnr, route='los-abv-dxb', evidence=self.evidence(key=f'{pnr}.pdf'), **extra,
            ))
            self.assertEqual(response.status_code, 201, response.data)
            self.assertIsNone(response.data['ticket']['flights'])
            self.assertEqual(response.data['ticket']['route'], 'LOS-ABV-DXB')
        details = self.submit(self.ticket(route=..., departure_date=...)).data['error']['details']
        self.assertEqual(details['route'], ['This field is required.'])
        self.assertEqual(details['departure_date'], ['This field is required.'])

    def test_problems_are_on_the_flight(self):
        details = self.errors([{'route': 'LAGOS', 'date': '2027-01-10'}, {'route': 'DXB-LHR'}])
        # Only the flights' own problems, not a missing route or date of the ticket.
        self.assertEqual(set(details), {'flights'})
        self.assertIn('airport codes', details['flights'][0]['route'][0])
        self.assertEqual(details['flights'][1]['date'], ['This field is required.'])
        details = self.errors([TRIP[0], TRIP[2], TRIP[1]])
        self.assertEqual(details['flights'], {'2': {'date': ['This date is before flight 2.']}})

    def test_two_to_ten_flights_that_fit(self):
        self.assertEqual(self.errors(TRIP[:1])['flights'], ['Add at least 2 flights.'])
        self.assertEqual(self.errors([])['flights'], ['Add at least 2 flights.'])
        self.assertEqual(self.errors(TRIP[:1] * 11)['flights'], ['A ticket can have at most 10 flights.'])
        long = [{'route': 'LOS-ABV-KAN-PHC-ENU', 'date': '2027-01-10'}] * 6
        self.assertIn('too long together', self.errors(long)['flights'][0])

    def test_a_change_is_recorded_and_can_go_back_to_one_way(self):
        created = self.submit(self.ticket(**of_flights(TRIP))).data

        def change(**ticket):
            self.as_user(self.ops_head)
            asked = self.client.post(f'{BASE}/{created["id"]}/request-change', {'reason': 'Dates'}, format='json')
            self.assertEqual(asked.status_code, 200, asked.data)
            self.as_user(self.agent)
            response = self.client.post(
                f'{BASE}/{created["id"]}/resubmit', self.ticket(evidence=created['evidence'], **ticket), format='json',
            )
            self.assertEqual(response.status_code, 200, response.data)
            return RequestEvent.objects.filter(
                request_id=created['id'], action='resubmitted',
            ).latest('created_at').changes

        later = [TRIP[0], {**TRIP[1], 'date': '2027-01-16'}, TRIP[2]]
        self.assertEqual(change(**of_flights(later)), [['Flights', TEXT, TEXT.replace('15 Jan', '16 Jan')]])
        self.assertIn(['Flights', TEXT.replace('15 Jan', '16 Jan'), ''], change())
        self.assertIsNone(TicketDetails.objects.get(request_id=created['id']).flights)

    def test_the_email_lists_every_flight(self):
        created = self.submit(self.ticket(**of_flights(TRIP))).data
        rows = dict(services.email_context(ServiceRequest.objects.get(pk=created['id']))['rows'])
        self.assertEqual(rows['Flight 1'], 'LOS-DXB, 10 Jan 2027')
        self.assertEqual(rows['Flight 3'], 'LHR-LOS, 28 Jan 2027')
        self.assertNotIn('Route', rows)
        other = self.submit(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf'))).data
        rows = dict(services.email_context(ServiceRequest.objects.get(pk=other['id']))['rows'])
        self.assertEqual((rows['Route'], rows['Travel date']), ('LOS-ABV', '20 Dec 2026'))


class PackageFlightTests(RequestTestBase):
    flight, hotel, package = TravelPackageTests.flight, TravelPackageTests.hotel, TravelPackageTests.package
    post = TravelPackageTests.post

    def several(self, flights):
        flight = {**self.flight(), 'flights': flights}
        for field in ('route', 'departure_date', 'return_date'):
            flight.pop(field, None)
        return flight

    def test_a_flight_in_a_package(self):
        response = self.post(self.package([self.several(TRIP), self.hotel()]))
        self.assertEqual(response.status_code, 201, response.data)
        details = response.data['components'][0]['details']
        self.assertEqual(details['flights'], STORED)
        self.assertEqual((details['route'], details['return_date']), ('LOS-DXB-LHR-LOS', '2027-01-28'))
        rows = dict(services.email_context(ServiceRequest.objects.get(pk=response.data['id']))['rows'])
        self.assertIn(TEXT, rows['Flight 1'])

    def test_problems_are_on_the_component_and_flight(self):
        details = self.post(self.package([self.several([TRIP[1], TRIP[0]]), self.hotel()])).data['error']['details']
        self.assertEqual(details['components'], {'0': {'flights': {'1': {'date': ['This date is before flight 1.']}}}})


class ExportTests(ExportTestBase):
    def test_the_flights_column(self):
        several = self.reviewed(self.ticket(**of_flights(TRIP)))
        self.reviewed(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf')))
        sheet = self.workbook(self.export(start=str(TODAY)))['Tickets']
        rows = {row['PNR']: row for row in self.records(sheet)}
        self.assertEqual(rows['AB3ZKB']['Flights'], TEXT)
        self.assertEqual(rows['AB3ZKB']['Route'], 'LOS-DXB-LHR-LOS')
        self.assertFalse(rows['XY12345']['Flights'])
        # The Voided sheet has the same column.
        columns = {header: read for header, read, _kind in transaction_columns()}
        self.assertEqual(columns['Flights'](ServiceRequest.objects.get(pk=several['id'])), TEXT)
