"""Choosing the export's sheets and fields, and named presets of a choice (2026-12-09)."""

from applications.models import AuditLog
from service_requests.models import ExportPreset
from service_requests.tests.test_export import EXPORT, TODAY, ExportTestBase

CHOICES = f'{EXPORT}/choices'
CUSTOM = f'{EXPORT}/custom'
PRESETS = f'{EXPORT}/presets'


class ExportChoiceTestBase(ExportTestBase):
    def custom(self, user=None, **body):
        self.as_user(user or self.accountant)
        return self.client.post(CUSTOM, {'start': str(TODAY), **body}, format='json')

    def call(self, method, path, user=None, body=None):
        self.as_user(user or self.accountant)
        return getattr(self.client, method)(path, body, format='json')


class ChoicesTests(ExportChoiceTestBase):
    def test_only_exporters_see_the_choices(self):
        for user in (self.agent, self.ops_head, self.outsider):
            self.as_user(user)
            self.assertEqual(self.client.get(CHOICES).status_code, 403, user)
            self.assertEqual(self.client.post(CUSTOM, {}, format='json').status_code, 403, user)
            self.assertEqual(self.client.get(PRESETS).status_code, 403, user)

    def test_every_sheet_and_field_once(self):
        self.as_user(self.accountant)
        data = self.client.get(CHOICES).data
        self.assertEqual([sheet['key'] for sheet in data['sheets']], [
            'tickets', 'visas', 'hotels', 'other_services', 'travel_packages',
            'people', 'summary', 'voided', 'later_payments', 'refunds', 'credit_clients', 'cash_clients', 'repayments',
        ])
        fields = [field for group in data['groups'] for field in group['fields']]
        keys = [field['key'] for field in fields]
        self.assertEqual(len(keys), len(set(keys)))
        by_key = {field['key']: field for field in fields}
        self.assertTrue(by_key['reference']['always'])
        self.assertEqual(by_key['pnr']['label'], 'PNR')
        self.assertIn('voided', by_key['client']['sheets'])
        self.assertIn('Approvals and history', [group['label'] for group in data['groups']])

    def test_only_the_services_it_exports(self):
        self.as_user(self.controller)  # tickets only
        sheets = [sheet['key'] for sheet in self.client.get(CHOICES).data['sheets']]
        self.assertEqual(sheets, [
            'tickets', 'people', 'summary', 'voided', 'later_payments', 'refunds', 'credit_clients', 'cash_clients',
            'repayments',
        ])
        response = self.custom(self.controller, sheets=['hotels'], fields=[])
        self.assertEqual(response.status_code, 400)
        self.assertIn('sheets', response.data['error']['details'])


class CustomExportTests(ExportChoiceTestBase):
    def test_only_the_chosen_sheets_and_fields(self):
        ticket = self.reviewed(self.ticket())
        response = self.custom(sheets=['tickets', 'summary'], fields=['pnr', 'selling_price_ngn', 'client'])
        workbook = self.workbook(response)
        self.assertEqual(workbook.sheetnames, ['Tickets', 'Summary'])
        sheet = workbook['Tickets']
        # Reference is always kept, then the fields in the sheet's own order.
        self.assertEqual([cell.value for cell in sheet[1]], ['Reference', 'Client', 'PNR', 'Selling price (NGN)'])
        self.assertEqual(self.records(sheet)[0]['Reference'], ticket['reference'])
        self.assertEqual(self.records(sheet)[0]['Selling price (NGN)'], 149300)

    def test_a_field_is_kept_or_left_out_on_every_sheet(self):
        self.reviewed(self.ticket())
        workbook = self.workbook(self.custom(sheets=['tickets', 'later_payments', 'refunds'], fields=['client']))
        for title in ('Tickets', 'Later payments', 'Refunds'):
            self.assertEqual([cell.value for cell in workbook[title][1]], ['Reference', 'Client'], title)

    def test_kept_columns_keep_their_group_colour(self):
        self.reviewed(self.ticket())
        full = self.workbook(self.export(start=str(TODAY)))['Tickets']
        colour = {cell.value: cell.fill.start_color.rgb for cell in full[1]}
        sheet = self.workbook(self.custom(sheets=['tickets'], fields=['pnr', 'charged_in']))['Tickets']
        for cell in sheet[1]:
            self.assertEqual(cell.fill.start_color.rgb, colour[cell.value], cell.value)

    def test_bad_choices_are_refused(self):
        self.assertEqual(self.custom(sheets=[], fields=['pnr']).status_code, 400)
        response = self.custom(sheets=['tickets'], fields=['nope'])
        self.assertEqual(response.status_code, 400)
        self.assertIn('fields', response.data['error']['details'])
        response = self.custom(sheets=['tickets'], fields=[], start=str(TODAY), end=str(TODAY.replace(year=TODAY.year + 1)))
        self.assertEqual(response.status_code, 400)

    def test_the_choice_is_audit_logged(self):
        self.custom(sheets=['tickets'], fields=['pnr'])
        entry = AuditLog.objects.get(action='SERVICE_REQUESTS_EXPORTED')
        self.assertEqual(entry.actor_user, self.accountant)
        self.assertIn('tickets', str(entry.metadata_json['sheets']))
        self.assertIn('pnr', str(entry.metadata_json['fields']))


class PresetTests(ExportChoiceTestBase):
    def test_saved_for_everyone_who_exports(self):
        created = self.call('post', PRESETS, body={'name': ' Accounts  check ', 'sheets': ['tickets'], 'fields': ['pnr']})
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual((created.data['name'], created.data['can_change']), ('Accounts check', True))
        listed = self.call('get', PRESETS, user=self.controller).data['results']
        self.assertEqual([(row['name'], row['can_change']) for row in listed], [('Accounts check', False)])
        self.assertEqual(listed[0]['created_by']['id'], self.accountant.id)

    def test_names_are_unique_whatever_the_case(self):
        self.call('post', PRESETS, body={'name': 'Daily', 'sheets': ['tickets'], 'fields': []})
        response = self.call('post', PRESETS, body={'name': 'daily', 'sheets': ['tickets'], 'fields': []})
        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.data['error']['details'])

    def test_choices_are_checked(self):
        response = self.call('post', PRESETS, body={'name': 'Bad', 'sheets': ['tickets'], 'fields': ['nope']})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ExportPreset.objects.exists())

    def test_only_whoever_saved_it_changes_it(self):
        preset = self.call('post', PRESETS, body={'name': 'Mine', 'sheets': ['tickets'], 'fields': ['pnr']}).data
        path = f'{PRESETS}/{preset["id"]}'
        self.assertEqual(self.call('patch', path, user=self.controller, body={'name': 'Theirs'}).status_code, 403)
        self.assertEqual(self.call('delete', path, user=self.controller).status_code, 403)
        renamed = self.call('patch', path, body={'name': 'Renamed'})
        self.assertEqual(renamed.status_code, 200, renamed.data)
        self.assertEqual((renamed.data['name'], renamed.data['fields']), ('Renamed', ['pnr']))
        changed = self.call('patch', path, body={'sheets': ['tickets', 'summary'], 'fields': ['client']})
        self.assertEqual((changed.data['sheets'], changed.data['fields']), (['tickets', 'summary'], ['client']))
        self.assertEqual(self.call('delete', path).status_code, 204)
        self.assertFalse(ExportPreset.objects.exists())
        self.assertEqual(self.call('delete', path).status_code, 404)
