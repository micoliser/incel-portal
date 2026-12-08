"""Team review 2026-12-07: TIN is optional, and a client has an optional
relationship manager (from Sales) and referrer (any member of staff)."""

import io
import json

from openpyxl import load_workbook

from clients.models import CreditClient, CreditClientChange
from clients.tests.test_api import BASE, CONTACT, ClientTestBase, xlsx


class PeopleTestBase(ClientTestBase):
    def setUp(self):
        super().setUp()
        self.sales.provides_relationship_managers = True
        self.sales.save()
        self.as_user(self.supervisor)

    def payload(self, **overrides):
        data = {'name': 'New Co', 'credit_limit': '500', 'credit_days': '15', **CONTACT}
        data.update(overrides)
        return data

    def preview(self, upload):
        return self.client.post(f'{BASE}/imports/preview', {'file': upload}, format='multipart')

    def confirm(self, upload, decisions=None):
        upload.seek(0)
        fingerprint = self.preview(upload).data.get('fingerprint', '')
        upload.seek(0)
        return self.client.post(
            f'{BASE}/imports/confirm',
            {'file': upload, 'confirmed': 'true', 'decisions': json.dumps(decisions or {}), 'fingerprint': fingerprint},
            format='multipart',
        )


class OptionalTinTests(PeopleTestBase):
    def test_tin_can_be_left_out_and_is_unique_only_when_given(self):
        first = self.client.post(BASE, self.payload(name='No TIN One'))
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data['tin'], '')
        second = self.client.post(BASE, self.payload(name='No TIN Two', tin=''))
        self.assertEqual(second.status_code, 201, second.data)
        self.client.post(BASE, self.payload(name='With TIN', tin='12345678'))
        clash = self.client.post(BASE, self.payload(name='Other', tin='1234 5678'))
        self.assertEqual(clash.status_code, 400)
        self.assertIn('tin', str(clash.data))

    def test_a_given_tin_is_still_checked(self):
        response = self.client.post(BASE, self.payload(tin='12AB'))
        self.assertEqual(response.status_code, 400)

    def test_import_without_a_tin_column_or_value(self):
        upload = xlsx([['Name', 'Credit Limit', 'Credit Days'], ['Alpha', 100, 30], ['Beta', 200, 30]])
        data = self.preview(upload).data
        self.assertTrue(data['can_import'], data)
        # Blank TINs never match each other: two different names are two clients.
        self.assertEqual(data['duplicates'], [])
        upload.seek(0)
        self.assertEqual(self.confirm(upload).status_code, 201)
        self.assertEqual(set(CreditClient.objects.filter(tin='').values_list('name', flat=True)), {'Alpha', 'Beta'})

    def test_import_matches_a_client_without_tin_by_name(self):
        self.make_client(name='Alpha', tin='')
        upload = xlsx([['Name', 'TIN', 'Credit Limit', 'Credit Days'], ['alpha', '', 100, 30]])
        data = self.preview(upload).data
        self.assertEqual(len(data['duplicates']), 1)
        self.assertEqual(data['duplicates'][0]['existing']['values']['name'], 'Alpha')


class ClientPeopleTests(PeopleTestBase):
    def test_set_show_and_record_the_people(self):
        response = self.client.post(BASE, self.payload(
            relationship_manager_id=str(self.sales_member.id), referrer_id=str(self.accountant.id),
        ))
        self.assertEqual(response.status_code, 201, response.data)
        client_id = response.data['id']
        detail = self.client.get(f'{BASE}/{client_id}').data
        self.assertEqual(detail['relationship_manager']['email'], 'sales@example.com')
        self.assertEqual(detail['referrer']['email'], 'acc@example.com')

        client = CreditClient.objects.get(pk=client_id)
        response = self.client.patch(
            f'{BASE}/{client_id}', {'referrer_id': None, 'updated_at': client.updated_at.isoformat()}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data['referrer'])
        change = CreditClientChange.objects.filter(client_id=client_id, source='edited').get()
        self.assertEqual(change.changes, {'referrer': ['acc@example.com', '']})

    def test_relationship_manager_must_be_from_sales(self):
        response = self.client.post(BASE, self.payload(relationship_manager_id=str(self.accountant.id)))
        self.assertEqual(response.status_code, 400)
        self.assertIn('relationship_manager_id', str(response.data))
        # The supervisor of Sales counts too.
        self.sales.supervisor = self.accountant
        self.sales.save()
        response = self.client.post(BASE, self.payload(relationship_manager_id=str(self.accountant.id)))
        self.assertEqual(response.status_code, 201, response.data)

    def test_inactive_staff_cannot_be_picked(self):
        self.sales_member.is_active = False
        self.sales_member.save()
        response = self.client.post(BASE, self.payload(referrer_id=str(self.sales_member.id)))
        self.assertEqual(response.status_code, 400)

    def test_people_list(self):
        rms = self.client.get(f'{BASE}/people', {'kind': 'relationship_manager'}).data
        self.assertEqual([person['email'] for person in rms['results']], ['sales@example.com'])
        referrers = self.client.get(f'{BASE}/people', {'kind': 'referrer', 'search': 'acc'}).data
        self.assertEqual([person['email'] for person in referrers['results']], ['acc@example.com'])
        self.assertEqual(self.client.get(f'{BASE}/people').status_code, 400)
        self.assertEqual(self.client.get(f'{BASE}/people', {'kind': 'boss'}).status_code, 400)
        self.as_user(self.trading_manager)  # no client access, no service involvement
        self.assertEqual(self.client.get(f'{BASE}/people', {'kind': 'referrer'}).status_code, 403)


class ImportPeopleTests(PeopleTestBase):
    HEADER = ['Name', 'Credit Limit', 'Credit Days', 'Relationship Manager', 'Referrer']

    def test_people_columns_by_email(self):
        upload = xlsx([self.HEADER, ['Alpha', 100, 30, 'SALES@example.com', 'acc@example.com']])
        data = self.preview(upload).data
        self.assertTrue(data['can_import'], data)
        self.assertEqual(self.confirm(upload).status_code, 201)
        client = CreditClient.objects.get(name='Alpha')
        self.assertEqual(client.relationship_manager, self.sales_member)
        self.assertEqual(client.referrer, self.accountant)

    def test_unknown_or_not_allowed_people_are_row_errors(self):
        upload = xlsx([self.HEADER, ['Alpha', 100, 30, 'acc@example.com', 'nobody@example.com']])
        data = self.preview(upload).data
        self.assertFalse(data['can_import'])
        self.assertEqual({error['field'] for error in data['row_errors']}, {'relationship_manager', 'referrer'})

    def test_template_has_the_new_columns(self):
        response = self.client.get(f'{BASE}/imports/template')
        headers = [cell.value for cell in load_workbook(io.BytesIO(response.content)).worksheets[0][1]]
        self.assertIn('Relationship Manager', headers)
        self.assertIn('Referrer', headers)
