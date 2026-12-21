"""The .xlsx export of reviewed transactions for Tourism Accounts and Internal
Control (team review of 2026-12-07)."""

import io
from datetime import timedelta

from django.utils import timezone
from openpyxl import load_workbook

from applications.models import AuditLog
from service_requests.models import Audience, ServiceRequest
from service_requests.tests.test_api import BASE
from service_requests.tests.test_review import PAST, ReviewTestBase

EXPORT = f'{BASE}/export'
TODAY = timezone.localdate()


class ExportTestBase(ReviewTestBase):
    def setUp(self):
        super().setUp()
        for service in ('ticket', 'visa', 'hotel', 'other_service', 'travel_package'):
            Audience.objects.create(service=service, purpose='export', kind='unit_members', unit=self.accounts)
        # Internal Control exports tickets only here, to check the services are respected.
        Audience.objects.create(service='ticket', purpose='export', kind='unit_members', unit=self.tic)

    def reviewed(self, data, path='tickets', user=None):
        created = self.post(path, data, user=user or self.agent)
        self.assertEqual(created.status_code, 201, created.data)
        response = self.post(f'{created.data["id"]}/review', user=self.ops_head)
        self.assertEqual(response.status_code, 200, response.data)
        return created.data

    def export(self, user=None, **params):
        self.as_user(user or self.accountant)
        return self.client.get(EXPORT, params)

    def workbook(self, response):
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        return load_workbook(io.BytesIO(response.content))

    @staticmethod
    def records(sheet):
        rows = list(sheet.iter_rows(values_only=True))
        header = rows[0]
        return [dict(zip(header, row)) for row in rows[1:]]


class WhoExportsTests(ExportTestBase):
    def test_only_the_export_audiences_export(self):
        for user in (self.agent, self.ops_head, self.manager, self.ed, self.sales_head, self.outsider):
            self.assertEqual(self.export(user, start=str(TODAY)).status_code, 403, user)
        for user in (self.accountant, self.controller):
            self.assertEqual(self.export(user, start=str(TODAY)).status_code, 200, user)

    def test_me_says_who_exports(self):
        for user, expected in ((self.accountant, True), (self.controller, True), (self.ops_head, False)):
            self.as_user(user)
            me = self.client.get('/api/v1/me').data
            self.assertEqual(me['can_export_requests'], expected, user)
        # An exporter with nothing else still finds the daily review page.
        self.as_user(self.controller)
        self.assertTrue(self.client.get('/api/v1/me').data['can_see_review'])

    def test_an_exporter_alone_sees_every_request_of_its_services(self):
        # 2026-12-21: whoever exports can export every request, so sees them all.
        Audience.objects.filter(unit=self.tic).exclude(purpose='export').delete()
        waiting = self.post('tickets', self.ticket(), user=self.agent).data
        done = self.reviewed(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf')))
        self.as_user(self.controller)
        ids = {row['id'] for row in self.client.get(BASE).data['results']}
        self.assertEqual(ids, {done['id'], waiting['id']})


class RangeTests(ExportTestBase):
    def test_the_range_is_checked(self):
        cases = [
            ({}, 'start'),
            ({'start': 'yesterday'}, 'start'),
            ({'start': str(TODAY), 'end': str(TODAY - timedelta(days=1))}, 'end'),
            ({'start': str(TODAY + timedelta(days=1))}, 'end'),
            ({'start': str(TODAY - timedelta(days=366)), 'end': str(TODAY)}, 'end'),
        ]
        for params, field in cases:
            response = self.export(**params)
            self.assertEqual(response.status_code, 400, params)
            self.assertIn(field, str(response.data), params)
        # A year (366 days) is the most.
        self.assertEqual(self.export(start=str(TODAY - timedelta(days=365)), end=str(TODAY)).status_code, 200)

    def test_the_file_is_named_for_its_days(self):
        response = self.export(start=str(TODAY))
        self.assertEqual(response['Content-Disposition'], f'attachment; filename="service-requests-{TODAY}.xlsx"')
        response = self.export(start=str(PAST), end=str(TODAY))
        self.assertIn(f'service-requests-{PAST}-to-{TODAY}.xlsx', response['Content-Disposition'])
        self.assertEqual(response['Cache-Control'], 'no-store')


class ContentTests(ExportTestBase):
    def test_the_sheets_are_formatted_for_reading(self):
        self.reviewed(self.ticket())
        workbook = self.workbook(self.export(start=str(TODAY)))
        sheet = workbook['Tickets']
        headers = [cell.value for cell in sheet[1]]
        reference, payment = sheet.cell(row=1, column=1), sheet.cell(row=1, column=headers.index('Payment') + 1)
        self.assertTrue(reference.font.b)
        self.assertTrue(reference.alignment.wrap_text)
        # Each group of columns has its own heading colour.
        self.assertNotEqual(reference.fill.fgColor.rgb, payment.fill.fgColor.rgb)
        self.assertEqual(sheet.freeze_panes, 'B2')
        self.assertEqual(sheet.auto_filter.ref, f'A1:{sheet.cell(row=1, column=len(headers)).column_letter}2')
        selling = sheet.cell(row=2, column=headers.index('Selling price (NGN)') + 1)
        self.assertEqual(selling.number_format, '#,##0.00;[Red]-#,##0.00')
        self.assertEqual(sheet.cell(row=2, column=headers.index('Day') + 1).number_format, 'dd mmm yyyy')
        self.assertEqual(sheet.page_setup.orientation, 'landscape')
        self.assertLessEqual(max(dimension.width for dimension in sheet.column_dimensions.values()), 45)
        summary = workbook['Summary']
        total = next(row for row in summary.iter_rows() if row[0].value == 'Total')
        self.assertTrue(total[0].font.b)

    def test_reviewed_transactions_only_on_three_sheets(self):
        cash = self.reviewed(self.ticket())
        credit = self.reviewed(self.credit_ticket(pnr='CR12345'))
        package = self.reviewed(self.package(), path='travel-packages')
        self.post('tickets', self.ticket(pnr='WAIT123', evidence=self.evidence(key='w.pdf')), user=self.agent)  # not reviewed
        cancelled = self.post('tickets', self.ticket(pnr='GONE123', evidence=self.evidence(key='g.pdf')), user=self.agent).data
        self.post(f'{cancelled["id"]}/cancel', {'reason': 'wrong'}, user=self.agent)

        workbook = self.workbook(self.export(start=str(TODAY)))
        self.assertEqual(workbook.sheetnames, [
            'Tickets', 'Visas', 'Hotels', 'Other services', 'Travel packages',
            'People', 'Summary', 'Voided', 'Later payments', 'Refunds', 'Credit clients', 'Cash clients', 'Repayments',
        ])

        # The package's flight is on Tickets too, under the package's reference.
        rows = self.records(workbook['Tickets'])
        self.assertEqual([row['Reference'] for row in rows], [cash['reference'], credit['reference'], package['reference']])
        self.assertEqual([row['Package component'] for row in rows], [None, None, 'Flight 1'])
        first = rows[0]
        self.assertEqual(first['Day'].date(), TODAY)
        self.assertEqual((first['Payment'], first['Client'], first['PNR']), ('Cash', 'AFRIWINGS', 'AB3ZKB'))
        self.assertEqual((first['Reviewed by'], first['Edited after review']), ('Head', 'No'))
        self.assertEqual(first['Payment evidence file'], 'proof.pdf')
        self.assertEqual((first['Selling price (NGN)'], first['Cost price (NGN)'], first['Revenue (NGN)']), (149300, 146300, 3000))
        self.assertEqual(first['Amount received (NGN, cash)'], 149300)
        self.assertEqual(first['Times sent back for changes'], 0)
        self.assertEqual(first['Submitted by'], 'Agent')
        second = rows[1]
        self.assertEqual((second['Payment'], second['Client']), ('Credit', 'Beamco'))
        self.assertEqual((second['Client TIN'], second['Client currency']), ('12345678', 'NGN'))
        self.assertEqual((second['Amount charged to credit'], second['Charged in']), (149300, 'NGN'))
        # A component's row has its own prices; the payment is on the package's row.
        flight = rows[2]
        self.assertEqual((flight['PNR'], flight['Selling price (NGN)'], flight['Amount received (NGN, cash)']), ('MJJGRN', 328000, None))
        # Each sheet has only its own service's columns.
        headers = [cell.value for cell in workbook['Tickets'][1]]
        self.assertNotIn('Hotel', headers)
        self.assertFalse([header for header in headers if 'bank' in header.lower() or 'method' in header.lower()])

        hotels = self.records(workbook['Hotels'])
        self.assertEqual([row['Reference'] for row in hotels], [package['reference']])
        self.assertEqual((hotels[0]['Hotel'], hotels[0]['Revenue (NGN)']), ('Avenue Suites', 10000))
        self.assertNotIn('PNR', [cell.value for cell in workbook['Hotels'][1]])
        packages = self.records(workbook['Travel packages'])
        self.assertEqual([row['Reference'] for row in packages], [package['reference']])
        self.assertEqual((packages[0]['Package components'], packages[0]['Selling price (NGN)']), (2, 503000))
        self.assertEqual(self.records(workbook['Visas']), [])

        summary = {row[0]: row[1] for row in workbook['Summary'].iter_rows(values_only=True) if row and row[0]}
        self.assertEqual(summary['Transactions in this file'], 3)
        self.assertEqual(summary['Left out: not reviewed yet'], 1)
        self.assertEqual(summary['Exported by'], 'Acc')
        self.assertEqual(summary['Total'], 3)
        self.assertEqual(summary['Beamco'], 'NGN')

    def test_internal_control_gets_the_services_it_exports(self):
        ticket = self.reviewed(self.ticket())
        self.reviewed(self.package(), path='travel-packages')
        rows = self.records(self.workbook(self.export(self.controller, start=str(TODAY)))['Tickets'])
        self.assertEqual([row['Reference'] for row in rows], [ticket['reference']])

    def test_a_request_sent_back_is_counted_once_reviewed(self):
        done = self.submit(self.ticket()).data
        self.post(f'{done["id"]}/request-change', {'reason': 'Wrong fare'}, user=self.ops_head)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Tickets'])
        self.assertEqual(rows, [])
        data = self.ticket()
        self.assertEqual(self.post(f'{done["id"]}/resubmit', data, user=self.agent).status_code, 200)
        self.post(f'{done["id"]}/review', user=self.ops_head)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Tickets'])
        self.assertEqual(rows[0]['Times sent back for changes'], 1)

    def test_an_edit_leaves_the_export_until_reviewed_again(self):
        done = self.reviewed(self.ticket())
        self.post(f'{done["id"]}/request-edit', {'reason': 'Wrong fare'}, user=self.agent)
        self.post(f'{done["id"]}/grant-edit', user=self.ops_head)
        data = self.ticket(selling_price='150000', amount_paid='150000', evidence=done['evidence'])
        self.assertEqual(self.post(f'{done["id"]}/resubmit', data, user=self.agent).status_code, 200)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Tickets'])
        self.assertEqual(rows, [])
        self.post(f'{done["id"]}/review', user=self.ops_head)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Tickets'])
        self.assertEqual(rows[0]['Selling price (NGN)'], 150000)

    def test_typed_text_never_becomes_a_formula(self):
        self.reviewed(self.ticket(client_name='=HYPERLINK("http://x","y")'))
        sheet = self.workbook(self.export(start=str(TODAY)))['Tickets']
        headers = [cell.value for cell in sheet[1]]
        cell = sheet.cell(row=2, column=headers.index('Client') + 1)
        self.assertEqual(cell.data_type, 's')
        self.assertTrue(cell.value.startswith('=HYPERLINK'))

    def test_every_export_is_audit_logged(self):
        self.reviewed(self.ticket())
        self.export(start=str(PAST), end=str(TODAY))
        entry = AuditLog.objects.get(action='SERVICE_REQUESTS_EXPORTED')
        self.assertEqual(entry.actor_user, self.accountant)
        self.assertEqual(
            (entry.metadata_json['start'], entry.metadata_json['end'], entry.metadata_json['count']),
            (str(PAST), str(TODAY), '1'),  # metadata is stored as text
        )
        self.assertEqual(ServiceRequest.objects.count(), 1)
