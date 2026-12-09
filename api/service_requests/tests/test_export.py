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

    def test_an_exporter_alone_sees_reviewed_requests_only(self):
        Audience.objects.filter(unit=self.tic).exclude(purpose='export').delete()
        waiting = self.post('tickets', self.ticket(), user=self.agent).data
        done = self.reviewed(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf')))
        self.as_user(self.controller)
        ids = {row['id'] for row in self.client.get(BASE).data['results']}
        self.assertEqual(ids, {done['id']})
        self.assertNotIn(waiting['id'], ids)


class RangeTests(ExportTestBase):
    def test_the_range_is_checked(self):
        cases = [
            ({}, 'start'),
            ({'start': 'yesterday'}, 'start'),
            ({'start': str(TODAY), 'end': str(TODAY - timedelta(days=1))}, 'end'),
            ({'start': str(TODAY + timedelta(days=1))}, 'end'),
            ({'start': str(TODAY - timedelta(days=31)), 'end': str(TODAY)}, 'end'),
        ]
        for params, field in cases:
            response = self.export(**params)
            self.assertEqual(response.status_code, 400, params)
            self.assertIn(field, str(response.data), params)
        # 31 days is the most.
        self.assertEqual(self.export(start=str(TODAY - timedelta(days=30)), end=str(TODAY)).status_code, 200)

    def test_the_file_is_named_for_its_days(self):
        response = self.export(start=str(TODAY))
        self.assertEqual(response['Content-Disposition'], f'attachment; filename="service-requests-{TODAY}.xlsx"')
        response = self.export(start=str(PAST), end=str(TODAY))
        self.assertIn(f'service-requests-{PAST}-to-{TODAY}.xlsx', response['Content-Disposition'])
        self.assertEqual(response['Cache-Control'], 'no-store')


class ContentTests(ExportTestBase):
    def test_reviewed_transactions_only_on_three_sheets(self):
        cash = self.reviewed(self.ticket())
        credit = self.reviewed(self.credit_ticket(pnr='CR12345'))
        package = self.reviewed(self.package(), path='travel-packages')
        self.post('tickets', self.ticket(pnr='WAIT123', evidence=self.evidence(key='w.pdf')), user=self.agent)  # not reviewed
        cancelled = self.post('tickets', self.ticket(pnr='GONE123', evidence=self.evidence(key='g.pdf')), user=self.agent).data
        self.post(f'{cancelled["id"]}/cancel', {'reason': 'wrong'}, user=self.agent)

        workbook = self.workbook(self.export(start=str(TODAY)))
        self.assertEqual(workbook.sheetnames, ['Transactions', 'Package components', 'Summary', 'Voided', 'Later payments', 'Refunds'])

        rows = self.records(workbook['Transactions'])
        self.assertEqual([row['Reference'] for row in rows], [cash['reference'], credit['reference'], package['reference']])
        first = rows[0]
        self.assertEqual(first['Day'].date(), TODAY)
        self.assertEqual((first['Payment'], first['Client'], first['PNR']), ('Cash', 'AFRIWINGS', 'AB3ZKB'))
        self.assertEqual(first['Reviewed by'], 'Head')
        self.assertEqual(first['Edited after review'], 'No')
        self.assertEqual(first['Payment evidence file'], 'proof.pdf')
        self.assertEqual((first['Selling price (NGN)'], first['Cost price (NGN)'], first['Revenue (NGN)']), (149300, 146300, 3000))
        self.assertEqual(first['Amount received (NGN, cash)'], 149300)
        self.assertEqual(first['Times sent back for changes'], 0)
        second = rows[1]
        self.assertEqual((second['Payment'], second['Client'], second['Client TIN']), ('Credit', 'Beamco', '12345678'))
        self.assertEqual((second['Amount charged to credit'], second['Charged in']), (149300, 'NGN'))
        # Nothing about how money was paid beyond what the request records.
        headers = [cell.value for cell in workbook['Transactions'][1]]
        self.assertFalse([header for header in headers if 'bank' in header.lower() or 'method' in header.lower()])

        components = self.records(workbook['Package components'])
        self.assertEqual([row['Component'] for row in components], ['Flight 1', 'Hotel 2'])
        self.assertEqual({row['Package reference'] for row in components}, {package['reference']})
        self.assertEqual(components[0]['PNR'], 'MJJGRN')
        self.assertEqual(components[1]['Hotel'], 'Avenue Suites')
        self.assertEqual(components[1]['Revenue (NGN)'], 10000)

        summary = {row[0]: row[1] for row in workbook['Summary'].iter_rows(values_only=True) if row and row[0]}
        self.assertEqual(summary['Transactions in this file'], 3)
        self.assertEqual(summary['Left out: not reviewed yet'], 1)
        self.assertEqual(summary['Exported by'], 'Acc')
        self.assertEqual(summary['Total'], 3)
        self.assertEqual(summary['Beamco'], 'NGN')

    def test_internal_control_gets_the_services_it_exports(self):
        ticket = self.reviewed(self.ticket())
        self.reviewed(self.package(), path='travel-packages')
        rows = self.records(self.workbook(self.export(self.controller, start=str(TODAY)))['Transactions'])
        self.assertEqual([row['Reference'] for row in rows], [ticket['reference']])

    def test_a_request_sent_back_is_counted_once_reviewed(self):
        done = self.submit(self.ticket()).data
        self.post(f'{done["id"]}/request-change', {'reason': 'Wrong fare'}, user=self.ops_head)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Transactions'])
        self.assertEqual(rows, [])
        data = self.ticket()
        self.assertEqual(self.post(f'{done["id"]}/resubmit', data, user=self.agent).status_code, 200)
        self.post(f'{done["id"]}/review', user=self.ops_head)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Transactions'])
        self.assertEqual(rows[0]['Times sent back for changes'], 1)

    def test_an_edit_leaves_the_export_until_reviewed_again(self):
        done = self.reviewed(self.ticket())
        self.post(f'{done["id"]}/request-edit', {'reason': 'Wrong fare'}, user=self.agent)
        self.post(f'{done["id"]}/grant-edit', user=self.ops_head)
        data = self.ticket(selling_price='150000', amount_paid='150000', evidence=done['evidence'])
        self.assertEqual(self.post(f'{done["id"]}/resubmit', data, user=self.agent).status_code, 200)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Transactions'])
        self.assertEqual(rows, [])
        self.post(f'{done["id"]}/review', user=self.ops_head)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Transactions'])
        self.assertEqual(rows[0]['Edited after review'], 'Yes')

    def test_typed_text_never_becomes_a_formula(self):
        self.reviewed(self.ticket(client_name='=HYPERLINK("http://x","y")'))
        sheet = self.workbook(self.export(start=str(TODAY)))['Transactions']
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
