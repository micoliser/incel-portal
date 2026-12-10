"""Cash clients (2026-12-09): the credit client's fields without the credit
ones, only the name required, managed by Tourism Accounts and Operations (and
whoever manages credit clients), with the same history and import."""

import json

from applications.models import AuditLog
from clients.models import CashClient, CashClientImport
from clients.tests.test_api import ClientTestBase, xlsx
from organization.models import Unit

BASE = '/api/v1/cash-clients'


class CashClientTestBase(ClientTestBase):
    def setUp(self):
        super().setUp()
        # As migration organization 0010 sets them: Accounts and Operations manage cash clients.
        for unit in (self.accounts, self.operations):
            unit.cash_client_access = Unit.CreditClientAccess.MANAGE
            unit.save()

    def create(self, user=None, **data):
        self.as_user(user or self.ops_member)
        return self.client.post(BASE, {'name': 'Walk-in Ltd', **data}, format='json')


class CashAccessTests(CashClientTestBase):
    def test_accounts_and_operations_manage(self):
        # Every member of Operations and Accounts, the credit client managers and superusers.
        for index, user in enumerate((self.ops_member, self.supervisor, self.accountant, self.superuser)):
            response = self.create(user, name=f'Client {index}')
            self.assertEqual(response.status_code, 201, (user, response.data))
            self.as_user(user)
            me = self.client.get('/api/v1/me').data
            self.assertTrue(me['can_manage_cash_clients'] and me['can_view_cash_clients'], user)

    def test_viewers_read_only_and_outsiders_nothing(self):
        for user in (self.controller, self.tourism_manager, self.ed):
            self.as_user(user)
            self.assertEqual(self.client.get(BASE).status_code, 200, user)
            self.assertEqual(self.create(user).status_code, 403, user)
        for user in (self.sales_member, self.staff_user):
            self.as_user(user)
            self.assertEqual(self.client.get(BASE).status_code, 403, user)
            self.assertFalse(self.client.get('/api/v1/me').data['can_view_cash_clients'], user)

    def test_rights_follow_the_unit_setting(self):
        self.accounts.cash_client_access = Unit.CreditClientAccess.VIEW
        self.accounts.credit_client_access = Unit.CreditClientAccess.NONE
        self.accounts.save()
        self.assertEqual(self.create(self.accountant).status_code, 403)
        self.as_user(self.accountant)
        self.assertEqual(self.client.get(BASE).status_code, 200)

    def test_no_delete_or_put(self):
        created = self.create().data
        self.assertEqual(self.client.delete(f'{BASE}/{created["id"]}').status_code, 405)
        self.assertEqual(self.client.put(f'{BASE}/{created["id"]}', {'name': 'X'}, format='json').status_code, 405)


class CashClientTests(CashClientTestBase):
    def test_only_the_name_is_required(self):
        self.as_user(self.ops_member)
        response = self.client.post(BASE, {}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.data['error']['details']), ['name'])
        created = self.create(tin='12345678', phone='', email='')
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual((created.data['status'], created.data['contact_person']), ('active', ''))
        self.assertNotIn('credit_limit', created.data)
        self.assertEqual(AuditLog.objects.get(action='CASH_CLIENT_CREATED').target_id, created.data['id'])

    def test_the_given_fields_are_checked(self):
        response = self.create(tin='12', phone='abc', email='not-an-email', status='gone')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.data['error']['details']), {'tin', 'phone', 'email', 'status'})

    def test_unique_among_cash_clients_only(self):
        self.make_client(name='Acme Travels', tin='12345678-0001')  # a credit client
        self.assertEqual(self.create(name='Acme Travels', tin='12345678-0001').status_code, 201)
        response = self.create(name='ACME travels')
        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.data['error']['details'])
        response = self.create(name='Other', tin='12345678-0001')
        self.assertIn('tin', response.data['error']['details'])

    def test_edit_records_old_and_new_values(self):
        created = self.create(phone='+234 803 123 4567').data
        self.as_user(self.accountant)
        response = self.client.patch(f'{BASE}/{created["id"]}', {'phone': '08031112222', 'status': 'inactive'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        history = self.client.get(f'{BASE}/{created["id"]}/history').data['results']
        self.assertEqual([entry['source'] for entry in history], ['edited', 'created'])
        self.assertEqual(history[0]['changes']['phone'], ['+234 803 123 4567', '08031112222'])
        self.assertEqual(history[0]['changed_by']['id'], self.accountant.id)

    def test_search_and_status(self):
        self.create(name='Bello Stores', phone='0803 555 0000')
        self.create(name='Chika Travels', status='inactive')
        self.as_user(self.controller)
        names = lambda **params: [row['name'] for row in self.client.get(BASE, params).data['results']]  # noqa: E731
        self.assertEqual(names(search='555 0000'), ['Bello Stores'])
        self.assertEqual(names(status='inactive'), ['Chika Travels'])


class CashImportTests(CashClientTestBase):
    def preview(self, upload, user=None):
        self.as_user(user or self.ops_member)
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

    def test_template_has_only_the_cash_columns(self):
        self.as_user(self.accountant)
        response = self.client.get(f'{BASE}/imports/template')
        self.assertEqual(response.status_code, 200)
        from openpyxl import load_workbook
        import io

        headers = [cell.value for cell in load_workbook(io.BytesIO(response.content)).active[1]]
        self.assertEqual(headers, [
            'Name', 'TIN', 'Contact Person', 'Phone', 'Email', 'Address', 'Status', 'Notes',
            'Relationship Manager', 'Referrer',
        ])

    def test_only_name_is_required_and_blanks_are_fine(self):
        upload = xlsx([['Name', 'Phone', 'Email'], ['Walk-in Ltd', '', ''], ['Bello Stores', '08031234567', 'b@x.com']],
                      contacts=False)
        data = self.preview(upload).data
        self.assertTrue(data['can_import'], data)
        self.assertEqual([notice['code'] for notice in data['notices']], ['default_status'])
        response = self.confirm(upload)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['created_count'], 2)
        self.assertEqual(CashClient.objects.get(name='Bello Stores').email, 'b@x.com')
        self.assertEqual(CashClientImport.objects.get().uploaded_by, self.ops_member)
        self.assertTrue(AuditLog.objects.filter(action='CASH_CLIENTS_IMPORTED').exists())

    def test_missing_name_column_and_credit_columns_are_not_known(self):
        data = self.preview(xlsx([['TIN'], ['12345678']], contacts=False)).data
        self.assertEqual(data['column_errors'], ['Required columns are missing: Name.'])
        data = self.preview(xlsx([['Name', 'Credit Limit'], ['A Co', 100]], contacts=False)).data
        self.assertEqual(data['notices'][0]['code'], 'unrecognised_columns')

    def test_duplicates_match_cash_clients_not_credit_clients(self):
        self.make_client(name='Acme Travels')  # credit
        self.create(name='Bello Stores')
        upload = xlsx([['Name'], ['Acme Travels'], ['bello stores']], contacts=False)
        data = self.preview(upload).data
        self.assertEqual(len(data['duplicates']), 1)
        self.assertEqual(data['duplicates'][0]['existing']['values']['name'], 'Bello Stores')

    def test_viewers_cannot_import(self):
        response = self.preview(xlsx([['Name'], ['A Co']], contacts=False), user=self.controller)
        self.assertEqual(response.status_code, 403)
