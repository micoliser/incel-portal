"""Clients after the production check (2026-12-18): notices and emails when a
client is added, edited or imported; repayments recorded by Tourism Accounts;
a client's figures and transactions; the address required for credit clients;
client and repayment sheets in the export; the all-time export."""
import io
from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.utils import timezone
from openpyxl import load_workbook

from clients.models import CashClient, CreditClient, CreditClientChange, CreditClientRepayment
from notifications.models import Notification
from organization.models import Unit
from service_requests.models import Audience
from service_requests.tests.test_review import ReviewTestBase

CLIENTS = '/api/v1/clients'
CASH = '/api/v1/cash-clients'
EXPORT = '/api/v1/service-requests/export'
NEW_CLIENT = {
    'name': 'Harbour Lines', 'credit_limit': '500000', 'credit_days': 30, 'contact_person': 'Ada Obi',
    'phone': '08031234567', 'email': 'ada@harbour.com', 'address': '2 Wharf Rd, Apapa',
}


@override_settings(EMAIL_ENABLED=True, SEND_EMAILS_CELERY=False)
class ClientStageTestBase(ReviewTestBase):
    def setUp(self):
        super().setUp()
        self.accounts.credit_client_access = Unit.CreditClientAccess.MANAGE
        self.accounts.cash_client_access = Unit.CreditClientAccess.MANAGE
        self.accounts.save()
        # Internal Control recommends refunds; Tourism Accounts pays them out (and records repayments).
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)
        Audience.objects.create(service='refund', purpose='close_day', kind='unit_members', unit=self.accounts)
        Audience.objects.create(service='ticket', purpose='export', kind='unit_members', unit=self.accounts)
        mail.outbox = []

    def told(self, notification_type):
        return set(
            Notification.objects.filter(notification_type=notification_type).values_list('recipient__username', flat=True)
        )

    def emailed(self):
        return {message.to[0] for message in mail.outbox}

    def committed(self, call, *args, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return call(*args, **kwargs)


class ClientNoticeTests(ClientStageTestBase):
    # The accountant made it. Internal Control, the ED, the MD, and since 2026-12-22 the head of
    # Operations, the head of Sales and the Tourism line manager.
    STAKEHOLDERS = {
        'ctl@example.com', 'admin@example.com', 'md@example.com', 'head@example.com', 'saleshead@example.com',
        'tm@example.com',
    }

    def setUp(self):
        super().setUp()
        self.sales.provides_relationship_managers = True
        self.sales.save()

    def test_its_relationship_manager_and_referrer_too(self):
        self.as_user(self.accountant)
        manager = self.person('rm', self.tourism, self.sales)
        created = self.committed(
            self.client.post, CLIENTS, {**NEW_CLIENT, 'relationship_manager_id': manager.id, 'referrer_id': self.agent.id},
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(self.told('client_created'), self.STAKEHOLDERS | {'rm@example.com', 'agent@example.com'})
        self.assertIn('rm@example.com', self.emailed())
        # A new relationship manager: the old one hears of it too.
        other = self.person('rm2', self.tourism, self.sales)
        edited = self.committed(
            self.client.patch, f'{CLIENTS}/{created.data["id"]}', {'relationship_manager_id': other.id}, format='json',
        )
        self.assertEqual(edited.status_code, 200, edited.data)
        self.assertTrue({'rm@example.com', 'rm2@example.com', 'agent@example.com'} <= self.told('client_updated'))

    def test_adding_and_editing_a_credit_client_tells_its_stakeholders(self):
        self.as_user(self.accountant)
        created = self.committed(self.client.post, CLIENTS, NEW_CLIENT)
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(self.told('client_created'), self.STAKEHOLDERS)
        self.assertEqual(self.emailed(), self.STAKEHOLDERS)
        self.assertTrue(mail.outbox[0].subject.startswith('Credit client added: Harbour Lines'))

        mail.outbox = []
        edited = self.committed(
            self.client.patch, f'{CLIENTS}/{created.data["id"]}', {'credit_days': 45}, format='json',
        )
        self.assertEqual(edited.status_code, 200, edited.data)
        notice = Notification.objects.get(notification_type='client_updated', recipient=self.controller)
        self.assertIn('Credit Days: 30 → 45', notice.body)
        self.assertEqual(self.emailed(), self.STAKEHOLDERS)

    def test_an_edit_that_changes_nothing_tells_nobody(self):
        self.as_user(self.accountant)
        created = self.committed(self.client.post, CLIENTS, NEW_CLIENT).data
        self.committed(self.client.patch, f'{CLIENTS}/{created["id"]}', {'credit_days': 30}, format='json')
        self.assertFalse(self.told('client_updated'))

    def test_adding_a_cash_client_tells_them_too(self):
        self.as_user(self.accountant)
        created = self.committed(self.client.post, CASH, {'name': 'Walk-in Ventures'})
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(self.told('client_created'), self.STAKEHOLDERS)
        self.assertTrue(mail.outbox[0].subject.startswith('Cash client added: Walk-in Ventures'))

    def test_an_import_sends_one_summary(self):
        from clients.tests.test_api import xlsx

        self.as_user(self.accountant)
        upload = xlsx([['Name', 'Credit Limit', 'Credit Days'], ['One Ltd', 100, 30], ['Two Ltd', 200, 30]])
        preview = self.client.post(f'{CLIENTS}/imports/preview', {'file': upload}, format='multipart').data
        upload.seek(0)
        response = self.committed(
            self.client.post, f'{CLIENTS}/imports/confirm',
            {'file': upload, 'confirmed': 'true', 'fingerprint': preview['fingerprint']}, format='multipart',
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            set(Notification.objects.filter(notification_type='clients_imported').values_list('recipient__username', flat=True)),
            self.STAKEHOLDERS,
        )
        self.assertIn('2 added', Notification.objects.filter(notification_type='clients_imported').first().body)


class AddressTests(ClientStageTestBase):
    def test_a_credit_client_needs_an_address(self):
        self.as_user(self.accountant)
        response = self.client.post(CLIENTS, {**NEW_CLIENT, 'address': ''})
        self.assertEqual(response.status_code, 400)
        self.assertIn('address', response.data['error']['details'])

    def test_a_client_without_one_adds_it_at_its_next_edit(self):
        old = CreditClient.objects.create(name='Old Co', credit_limit=Decimal('100'), credit_days=1)
        self.as_user(self.accountant)
        response = self.client.patch(f'{CLIENTS}/{old.id}', {'credit_days': 5}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('address', response.data['error']['details'])
        response = self.client.patch(f'{CLIENTS}/{old.id}', {'credit_days': 5, 'address': 'Ikeja'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def test_a_cash_client_does_not(self):
        self.as_user(self.accountant)
        self.assertEqual(self.client.post(CASH, {'name': 'No Address Ltd'}).status_code, 201)


class RepaymentTests(ClientStageTestBase):
    def setUp(self):
        super().setUp()
        self.client_ngn.relationship_manager = self.sales_head
        self.client_ngn.save()  # owes 200,000 of 1,000,000

    def repay(self, user=None, **overrides):
        self.as_user(user or self.accountant)
        data = {
            'amount': '50000', 'paid_on': str(timezone.localdate()), 'note': 'Transfer ref 123',
            'proof': self.evidence(user=user or self.accountant, key='repay.pdf'),
        }
        data.update(overrides)
        return self.committed(self.client.post, f'{CLIENTS}/{self.client_ngn.id}/repayments', data, format='json')

    def test_accounts_records_a_repayment(self):
        check = self.repay(proof=None, check_only=True)
        self.assertEqual(check.data, {'ok': True}, check.data)
        response = self.repay()
        self.assertEqual(response.status_code, 201, response.data)
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('150000.00'))
        self.assertEqual(self.client_ngn.available_balance, Decimal('850000.00'))
        self.assertEqual(response.data['utilization_after'], '150000.00')
        change = self.client_ngn.changes.get(source=CreditClientChange.Source.REPAYMENT)
        self.assertEqual(change.changes, {'credit_utilization': ['200000.00', '150000.00']})
        # Its stakeholders and its relationship manager hear of it.
        self.assertEqual(
            self.told('client_repayment'),
            {'ctl@example.com', 'admin@example.com', 'md@example.com', 'saleshead@example.com', 'head@example.com', 'tm@example.com'},
        )
        self.assertIn('saleshead@example.com', self.emailed())
        text = mail.outbox[0].alternatives[0][0] if mail.outbox[0].alternatives else mail.outbox[0].body
        self.assertLess(text.index('Paid on'), text.index('Credit limit'))
        self.assertLess(text.index('Credit limit'), text.index('Credit utilization now'))
        self.assertIn('1,000,000.00', text)
        listed = self.client.get(f'{CLIENTS}/{self.client_ngn.id}/repayments').data
        self.assertEqual(listed['count'], 1)

    def test_only_accounts_and_never_more_than_owed_or_in_the_future(self):
        self.assertEqual(self.repay(user=self.ed).status_code, 403)
        too_much = self.repay(amount='200000.01')
        self.assertEqual(too_much.status_code, 400)
        self.assertIn('owes NGN 200,000.00', str(too_much.data))
        tomorrow = str(timezone.localdate() + timedelta(days=1))
        self.assertEqual(self.repay(paid_on=tomorrow).status_code, 400)
        self.assertEqual(self.repay(proof=None).status_code, 400)
        self.assertFalse(CreditClientRepayment.objects.exists())

    def test_one_proof_for_one_repayment(self):
        self.assertEqual(self.repay().status_code, 201)
        again = self.repay(amount='1000')
        self.assertEqual(again.status_code, 400)
        self.assertIn('already the proof', str(again.data))

    def test_a_mistake_is_reversed_once(self):
        entry = self.repay().data
        url = f'{CLIENTS}/{self.client_ngn.id}/repayments/{entry["id"]}/reverse'
        self.as_user(self.accountant)
        self.assertEqual(self.client.post(url, {'reason': ''}, format='json').status_code, 400)
        response = self.committed(self.client.post, url, {'reason': 'Recorded twice'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['reversed_at'])
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('200000.00'))
        self.assertTrue(self.client_ngn.changes.filter(source=CreditClientChange.Source.REVERSAL).exists())
        self.assertEqual(self.client.post(url, {'reason': 'Again'}, format='json').status_code, 409)

    def test_the_proof_opens_for_viewers(self):
        entry = self.repay().data
        self.as_user(self.ed)
        response = self.client.get(f'{CLIENTS}/{self.client_ngn.id}/repayments/{entry["id"]}/proof')
        self.assertIn(response.status_code, (200, 503))  # 503 when no file storage is set up


class FiguresTests(ClientStageTestBase):
    def test_a_credit_clients_figures_and_transactions(self):
        created = self.submit(self.credit_ticket(selling_price='100000', cost_price='90000')).data
        self.as_user(self.ed)
        summary = self.client.get(f'{CLIENTS}/{self.client_ngn.id}/summary').data
        self.assertEqual(summary['transactions'], 1)
        self.assertEqual(summary['sold'], '100000.00')
        self.assertEqual(summary['revenue'], '10000.00')
        self.assertEqual(summary['charged'], '100000.00')
        self.assertEqual(summary['repaid'], '0.00')
        listed = self.client.get(f'{CLIENTS}/{self.client_ngn.id}/transactions').data
        self.assertEqual([row['reference'] for row in listed['results']], [created['reference']])

    def test_a_cash_clients_figures(self):
        walk_in = CashClient.objects.create(name='Walk-in Ventures')
        self.submit(self.ticket(
            cash_client_id=str(walk_in.id), client_name=..., amount_paid='100000', part_payment_reason='Rest on Friday',
        ))
        self.as_user(self.ed)
        summary = self.client.get(f'{CASH}/{walk_in.id}/summary').data
        self.assertEqual(summary['pending_approval'], 1)  # a part payment waits for approval
        self.assertEqual(summary['transactions'], 0)


class ExportTests(ClientStageTestBase):
    def workbook(self, response):
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        return load_workbook(io.BytesIO(response.content))

    def test_clients_with_something_in_the_days_and_their_repayments(self):
        created = self.submit(self.credit_ticket(selling_price='100000', cost_price='90000')).data
        self.post(f'{created["id"]}/review', user=self.ops_head)
        CreditClient.objects.filter(pk=self.client_usd.pk).update(
            created_at=timezone.now() - timedelta(days=40), updated_at=timezone.now() - timedelta(days=40),
        )
        CreditClientChange.objects.filter(client=self.client_usd).update(created_at=timezone.now() - timedelta(days=40))
        self.as_user(self.accountant)
        today = str(timezone.localdate())
        sheet = self.workbook(self.client.get(EXPORT, {'start': today}))['Credit clients']
        header = [cell.value for cell in sheet[1]]
        rows = [dict(zip(header, (cell.value for cell in row))) for row in sheet.iter_rows(min_row=2)]
        names = [row['Client name'] for row in rows]
        self.assertIn('Beamco', names)
        self.assertNotIn('Desert Rose', names)  # nothing happened to it today
        beamco = next(row for row in rows if row['Client name'] == 'Beamco')
        self.assertEqual(beamco['Transactions in period'], 1)
        self.assertEqual(beamco['Charged to credit in period'], 100000)
        self.assertEqual(beamco['Available balance now'], 700000)

    def test_the_sheets_and_fields_can_be_chosen(self):
        self.as_user(self.accountant)
        choices = self.client.get(f'{EXPORT}/choices').data
        self.assertTrue({'credit_clients', 'cash_clients', 'repayments'} <= {sheet['key'] for sheet in choices['sheets']})
        response = self.client.post(f'{EXPORT}/custom', {
            'start': str(timezone.localdate()), 'sheets': ['credit_clients'], 'fields': ['client_name', 'credit_limit'],
        }, format='json')
        workbook = self.workbook(response)
        self.assertEqual(workbook.sheetnames, ['Credit clients'])
        self.assertEqual([cell.value for cell in workbook['Credit clients'][1]], ['Client name', 'Credit limit'])

    def test_all_time(self):
        self.as_user(self.accountant)
        response = self.client.get(EXPORT, {'all_time': 'true'})
        self.workbook(response)
        self.assertIn('all-time-to-', response['Content-Disposition'])
        custom = self.client.post(f'{EXPORT}/custom', {
            'all_time': True, 'sheets': ['repayments'], 'fields': [],
        }, format='json')
        self.assertEqual(self.workbook(custom).sheetnames, ['Repayments'])
        # Without it, a range over a year is still refused, and a day is still needed.
        self.assertEqual(self.client.post(f'{EXPORT}/custom', {'sheets': ['repayments'], 'fields': []}, format='json').status_code, 400)
