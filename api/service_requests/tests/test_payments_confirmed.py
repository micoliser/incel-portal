"""Tourism Accounts confirms that cash payments arrived, and later payments are
added without asking (user request of 2026-12-21)."""

import importlib
from decimal import Decimal

from django.apps import apps
from django.core import mail
from django.test import override_settings

from applications.models import AuditLog
from notifications.models import Notification
from service_requests import payments
from service_requests.models import Audience, RequestEvent, RequestPayment, ServiceRequest
from service_requests.tests.test_api import BASE
from service_requests.tests.test_export import TODAY, ExportTestBase
from service_requests.tests.test_stage_f import PartPaymentTestBase
from service_requests.tests.test_stage_g import RefundTestBase


class ConfirmTestBase(PartPaymentTestBase):
    def paid_and_reviewed(self, **overrides):
        created = self.submit(self.ticket(**overrides)).data
        self.assertEqual(self.post(f'{created["id"]}/review', user=self.ops_head).status_code, 200)
        return self.get(created['id'], self.accountant)

    def confirming(self, item, amount=None, payment=None, user=None):
        body = {'amount': amount or item['amount_paid'], **({'payment': payment} if payment else {})}
        return self.post(f'{item["id"]}/confirm-payment', body, user=user or self.accountant)

    def refusing(self, item, amount=None, payment=None, user=None, reason='Not on the bank statement'):
        body = {'amount': amount or item['amount_paid'], 'reason': reason, **({'payment': payment} if payment else {})}
        return self.post(f'{item["id"]}/payment-not-received', body, user=user or self.accountant)

    def waiting_ids(self, user=None):
        self.as_user(user or self.accountant)
        listed = [row['id'] for row in self.client.get(BASE, {'to_confirm': 'true'}).data['results']]
        self.assertEqual(self.client.get(f'{BASE}/awaiting-count').data['payments'], len(listed))
        return listed


class ConfirmingTests(ConfirmTestBase):
    def test_after_the_review_accounts_confirms(self):
        created = self.submit(self.ticket()).data
        self.assertEqual(created['payment_confirmation']['status'], 'waiting')
        # Not before the head of Operations' review.
        self.assertFalse(self.get(created['id'], self.accountant)['allowed']['confirm_payment'])
        self.assertEqual(self.waiting_ids(), [])
        early = self.confirming(created)
        self.assertEqual(early.status_code, 409)
        self.assertIn('reviews this transaction before', early.data['error']['message'])
        self.assertEqual(self.told('service_request_payment_requested'), set())

        self.post(f'{created["id"]}/review', user=self.ops_head)
        self.assertEqual(self.told('service_request_payment_requested'), {'acc@example.com'})
        self.assertEqual(self.waiting_ids(), [created['id']])
        self.assertTrue(self.get(created['id'], self.accountant)['allowed']['confirm_payment'])
        # Only Tourism Accounts.
        for user in (self.agent, self.ops_head, self.manager, self.ed):
            self.assertEqual(self.confirming(created, user=user).status_code, 403, user)
            self.assertFalse(self.get(created['id'], user)['allowed']['confirm_payment'], user)
        # The amount must be the one they saw.
        self.assertEqual(self.confirming(created, amount='1.00').status_code, 409)
        self.assertEqual(self.post(f'{created["id"]}/confirm-payment', {}, user=self.accountant).status_code, 400)

        response = self.confirming(created)
        self.assertEqual(response.status_code, 200, response.data)
        check = response.data['payment_confirmation']
        self.assertEqual((check['status'], check['by']['id']), ('confirmed', self.accountant.id))
        self.assertIsNotNone(check['at'])
        self.assertEqual((response.data['payment_status'], response.data['review_status']), ('paid', 'reviewed'))
        self.assertEqual(self.waiting_ids(), [])
        self.assertEqual(self.told('service_request_payment_decided'), {'agent@example.com'})
        self.assertEqual(
            RequestEvent.objects.get(request_id=created['id'], action='payment_confirmed').note, '₦149,300.00. Paid in full.',
        )
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_PAYMENT_CONFIRMED').exists())
        self.assertEqual(self.confirming(created).status_code, 409)  # once

    def test_nobody_confirms_their_own(self):
        Audience.objects.create(service='ticket', purpose='close_day', kind='person', person=self.agent)
        item = self.paid_and_reviewed()
        self.assertEqual(self.confirming(item, user=self.agent).status_code, 403)
        self.assertEqual(self.waiting_ids(self.agent), [])

    def test_nothing_to_confirm_on_credit_or_when_nothing_was_paid(self):
        credit = self.submit(self.credit_ticket()).data
        self.post(f'{credit["id"]}/review', user=self.ops_head)
        unpaid = self.approved(self.part_paid(paid='0', evidence=None, pnr='NOPAY1'))
        for item in (credit, unpaid):
            detail = self.get(item['id'], self.accountant)
            self.assertIsNone(detail['payment_confirmation'])
            self.assertFalse(detail['allowed']['confirm_payment'])
        self.assertEqual(self.waiting_ids(), [])
        self.assertEqual(self.told('service_request_payment_requested'), set())
        self.assertTrue(self.get(unpaid['id'], self.agent)['allowed']['add_payment'])  # straight away

    def test_a_part_payment_reviewed_before_its_approvals(self):
        # Already reviewed when the ED approves it: Accounts is told then.
        with self.captureOnCommitCallbacks(execute=True):
            approved = self.approved(self.part_paid())
        self.assertEqual(self.told('service_request_payment_requested'), {'acc@example.com'})
        self.assertEqual(self.waiting_ids(), [approved['id']])

    @override_settings(EMAIL_ENABLED=True, SEND_EMAILS_CELERY=False)
    def test_a_day_reviewed_at_once_is_one_notice(self):
        for index in range(3):
            self.submit(self.ticket(pnr=f'DAYPN{index}', evidence=self.evidence(key=f'{index}.pdf')))
        Notification.objects.all().delete()
        mail.outbox = []
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(f'review-days/{TODAY}/review', {'count': 3}, user=self.ops_head)
        self.assertEqual(response.status_code, 200, response.data)
        notice = Notification.objects.get(notification_type='service_request_payment_requested')
        self.assertEqual((notice.recipient, notice.link_url), (self.accountant, '/service-requests/payments'))
        self.assertIn('3 cash transactions', notice.body)
        self.assertEqual(len([item for item in mail.outbox if 'Payments to confirm' in item.subject]), 1)

    def test_me(self):
        for user, expected in ((self.accountant, True), (self.agent, False), (self.ops_head, False)):
            self.as_user(user)
            self.assertEqual(self.client.get('/api/v1/me').data['can_confirm_payments'], expected, user)


class RoundsTests(ConfirmTestBase):
    def test_payments_go_round_until_it_is_paid(self):
        item = self.reviewed(self.part_paid())
        ServiceRequest.objects.filter(pk=item['id']).update(payment_confirmation='')
        # The first payment is confirmed before another is added.
        refused = self.post(f'{item["id"]}/payments', self.payment(amount='30000'), user=self.agent)
        self.assertEqual(refused.status_code, 409)
        self.assertIn('must confirm the last payment', refused.data['error']['message'])
        self.assertEqual(self.confirming(item).status_code, 200)

        for key, amount, status in (('a.pdf', '30000.00', 'partially_paid'), ('b.pdf', '19300.00', 'paid')):
            added = self.post(f'{item["id"]}/payments', self.payment(key=key, amount=amount), user=self.agent)
            self.assertEqual(added.status_code, 200, added.data)
            self.assertEqual((added.data['payment_status'], added.data['review_status']), (status, 'awaiting'))
            payment = added.data['payments'][-1]
            self.assertEqual(payment['confirmation']['status'], 'waiting')
            self.assertEqual(self.confirming(item, amount, payment['id']).status_code, 409)  # its review first
            self.assertEqual(self.waiting_ids(), [])
            self.post(f'{item["id"]}/review', user=self.ops_head)
            self.assertEqual(self.waiting_ids(), [item['id']])
            self.assertFalse(self.get(item['id'], self.agent)['allowed']['add_payment'])
            done = self.confirming(item, amount, payment['id'])
            self.assertEqual(done.status_code, 200, done.data)
            self.assertEqual(done.data['payments'][-1]['confirmation']['status'], 'confirmed')
            self.assertEqual(self.get(item['id'], self.agent)['allowed']['add_payment'], status != 'paid')

    def test_not_received_is_owed_again(self):
        item = self.reviewed(self.part_paid())
        added = self.post(f'{item["id"]}/payments', self.payment(), user=self.agent).data
        self.assertEqual(added['payment_status'], 'paid')
        self.post(f'{item["id"]}/review', user=self.ops_head)
        payment = added['payments'][0]
        self.assertEqual(self.refusing(item, '49300', payment['id'], reason=' ').status_code, 400)
        response = self.refusing(item, '49300', payment['id'])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['payment_status'], 'partially_paid')
        self.assertEqual(response.data['balance_due'], {'amount': '49300.00', 'currency': 'NGN'})
        check = response.data['payments'][0]['confirmation']
        self.assertEqual((check['status'], check['reason']), ('not_received', 'Not on the bank statement'))
        self.assertEqual(self.told('service_request_payment_decided'), {'agent@example.com', 'head@example.com'})
        self.assertIn('Still owed: ₦49,300.00', Notification.objects.filter(
            notification_type='service_request_payment_decided',
        ).first().body)
        self.assertEqual(payments.unpaid().count(), 1)
        # Added again with a new proof, and round again.
        again = self.post(f'{item["id"]}/payments', self.payment(key='again.pdf'), user=self.agent)
        self.assertEqual((again.status_code, again.data['payment_status']), (200, 'paid'))

    def test_the_first_payment_not_received(self):
        item = self.paid_and_reviewed()
        response = self.refusing(item)
        self.assertEqual((response.data['payment_status'], response.data['balance_due']['amount']), ('not_paid', '149300.00'))
        self.assertEqual(response.data['payment_confirmation']['status'], 'not_received')
        self.assertTrue(self.get(item['id'], self.agent)['allowed']['add_payment'])

    def test_an_edit_of_the_payment_is_confirmed_again(self):
        item = self.paid_and_reviewed()
        self.confirming(item)

        def edit(**overrides):
            self.post(f'{item["id"]}/request-edit', {'reason': 'x'}, user=self.agent)
            self.post(f'{item["id"]}/grant-edit', user=self.ops_head)
            response = self.post(f'{item["id"]}/resubmit', self.ticket(evidence=item['evidence'], **overrides), user=self.agent)
            self.assertEqual(response.status_code, 200, response.data)
            self.post(f'{item["id"]}/review', user=self.ops_head)
            return self.get(item['id'], self.accountant)['payment_confirmation']['status']

        self.assertEqual(edit(client_name='AFRIWINGS LTD'), 'confirmed')
        self.assertEqual(edit(amount_paid='150000'), 'waiting')


class RefundsTests(RefundTestBase):
    def test_only_confirmed_money_is_refunded(self):
        created = self.submit(self.ticket()).data
        self.assertFalse(self.get(created['id'], self.agent)['allowed']['refund'])
        response = self.post('refunds', self.refund_data(created['id']), user=self.agent)
        self.assertIn('has not confirmed the payment', response.data['error']['details']['original_id'][0])
        self.confirm(created['id'])
        self.assertTrue(self.get(created['id'], self.agent)['allowed']['refund'])
        self.refund(created['id'])


class ConfirmationExportTests(ConfirmTestBase, ExportTestBase):
    def test_columns_and_totals(self):
        good = self.paid_and_reviewed()
        self.confirming(good)
        bad = self.paid_and_reviewed(pnr='BADPN1', evidence=self.evidence(key='bad.pdf'))
        self.refusing(bad)
        added = self.post(f'{bad["id"]}/payments', self.payment(key='l.pdf', amount='1000'), user=self.agent).data
        self.post(f'{bad["id"]}/review', user=self.ops_head)
        self.refusing(bad, '1000', added['payments'][0]['id'], reason='Bounced')
        book = self.workbook(self.export(start=str(TODAY)))
        rows = {row['Reference']: row for row in self.records(book['Tickets'])}
        self.assertEqual(rows[good['reference']]['Payment at submission received'], 'Confirmed')
        self.assertTrue(rows[good['reference']]['Payment checked by'])
        row = rows[bad['reference']]
        self.assertEqual((row['Payment at submission received'], row['Amount received (NGN, cash)']), ('Not received', 0))
        self.assertEqual((row['Later payments (NGN)'] or 0, row['Balance due']), (0, 149300))
        [later] = self.records(book['Later payments'])
        self.assertEqual((later['Received'], later['Why it was not received']), ('Not received', 'Bounced'))


class MigrationTests(ConfirmTestBase):
    def test_what_was_reviewed_counts_as_confirmed(self):
        migration = importlib.import_module('service_requests.migrations.0036_confirm_reviewed_payments')
        old = self.paid_and_reviewed()
        new = self.submit(self.ticket(pnr='NEWPN1', evidence=self.evidence(key='n.pdf'))).data
        part = self.reviewed(self.part_paid(pnr='PARTP1', evidence=self.evidence(key='p.pdf')))
        self.post(f'{part["id"]}/payments', self.payment(amount='10000', key='1.pdf'), user=self.agent)
        self.post(f'{part["id"]}/review', user=self.ops_head)
        self.confirm(part['id'])
        self.post(f'{part["id"]}/payments', self.payment(amount='20000', key='2.pdf'), user=self.agent)
        ServiceRequest.objects.update(payment_confirmation='')
        RequestPayment.objects.update(payment_confirmation='')
        ServiceRequest.objects.filter(pk=old['id']).update(edit_kind='payment', edit_status='requested')
        migration.forwards(apps, None)
        rows = {str(row.pk): row for row in ServiceRequest.objects.all()}
        self.assertEqual(rows[old['id']].payment_confirmation, 'confirmed')
        self.assertEqual((rows[old['id']].edit_kind, rows[old['id']].edit_status), ('', ''))
        self.assertEqual(rows[new['id']].payment_confirmation, '')
        # Awaiting review again (a payment was added): Accounts confirms it by hand (audit 2026-12-21 S-1).
        self.assertEqual(rows[part['id']].payment_confirmation, '')
        self.assertEqual(
            dict(RequestPayment.objects.values_list('amount', 'payment_confirmation')),
            {Decimal('10000.00'): 'confirmed', Decimal('20000.00'): ''},
        )
