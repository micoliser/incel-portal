"""Stage G of the team review of 2026-12-07: refunds. A refund is its own
request linked to a transaction that went through, capped at what the client
paid; a first approver, then Internal Control (recommend or send back), then
the ED; a credit note comes off what the client owes, a transfer is paid out by
Tourism Accounts with proof; it is reviewed like any transaction and exported
on its own sheet."""

from decimal import Decimal

from applications.models import AuditLog
from clients.models import CreditClient
from notifications.models import Notification
from service_requests.models import Audience, RefundDetails, RequestEvent, ServiceRequest
from service_requests.tests.test_export import ExportTestBase
from service_requests.tests.test_review import PAST, ReviewTestBase


class RefundTestBase(ReviewTestBase):
    def setUp(self):
        super().setUp()
        # As in production (and in Tourism Accounts' own audience, which shows it everything).
        Audience.objects.filter(purpose='view', unit=self.accounts).update(purpose='view_reviewed')
        for row in list(Audience.objects.filter(service='ticket')):
            Audience.objects.create(
                service='refund', purpose=row.purpose, kind=row.kind,
                unit=row.unit, department=row.department, role=row.role,
            )
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)

    def original(self, data=None, user=None):
        response = self.submit(data or self.ticket(), user=user)
        self.assertEqual(response.status_code, 201, response.data)
        self.confirm(response.data['id'])  # only confirmed money is refunded (2026-12-21)
        return response.data

    def refund_data(self, original_id, key='support.pdf', **overrides):
        data = {
            'original_id': original_id, 'payee_name': 'AFRIWINGS', 'payment_purpose': 'Flight ticket LOS-ABV',
            'amount': '12000', 'vendor_refund': '15000', 'cancellation_charge': '134300', 'service_charge': '3000',
            'reason': 'Flight cancelled by the client', 'client_approval': True,
            'bank_name': 'GTBank', 'account_number': '0123456789', 'account_name': 'Afriwings Ltd',
            'evidence': self.evidence(key=key),
        }
        # The amount is worked out as vendor refund - service charge (2026-12-21):
        # an amount given alone sets the vendor refund to match.
        if overrides.get('amount') not in (None, ...) and 'vendor_refund' not in overrides:
            charge = Decimal(str(overrides.get('service_charge', data['service_charge'])))
            data['vendor_refund'] = str(Decimal(str(overrides['amount'])) + charge)
        data.setdefault('client_approval_files', [self.evidence(key=f'approval-{key}')])
        data.update(overrides)
        return {key: value for key, value in data.items() if value is not ...}

    def refund(self, original_id, user=None, **overrides):
        response = self.post('refunds', self.refund_data(original_id, **overrides), user=user or self.agent)
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def to_final(self, refund_id):
        self.send_for_approval(refund_id)
        self.assertEqual(self.post(f'{refund_id}/approve', user=self.manager).status_code, 200)
        response = self.post(f'{refund_id}/recommend', {'note': 'Figures checked against the airline.'}, user=self.controller)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def approved(self, refund_id):
        self.to_final(refund_id)
        response = self.post(f'{refund_id}/approve', user=self.ed)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def visible_to(self, user, request_id):
        self.as_user(user)
        return self.client.get(f'{BASE}/{request_id}').status_code == 200


BASE = '/api/v1/service-requests'


class FormTests(RefundTestBase):
    def errors(self, data, user=None):
        response = self.post('refunds', data, user=user or self.agent)
        self.assertEqual(response.status_code, 400, response.data)
        return response.data['error']['details']

    def test_the_form_prefills_and_checks_everything(self):
        original = self.original()
        info = self.client.get(f'{BASE}/{original["id"]}/refund-info').data
        self.assertEqual((info['paid'], info['refundable'], info['currency'], info['refusal']), ('149300.00', '149300.00', '', ''))
        self.assertEqual(info['original']['reference'], original['reference'])
        self.assertEqual(info['original']['pnr'], 'AB3ZKB')
        self.assertTrue(self.get(original['id'], self.agent)['allowed']['refund'])

        details = self.errors(self.refund_data(
            original['id'], amount='150000', client_approval=..., bank_name='', account_number='12345',
            evidence=..., reason='',
        ))
        self.assertIn('more than the client paid, ₦149,300.00', details['amount'][0])
        self.assertEqual(details['client_approval'], ['Say whether the client approved this refund.'])
        self.assertEqual(details['bank_name'], ['Bank name is required for a transfer.'])
        self.assertEqual(details['account_number'], ['Account number must be 10 digits.'])
        self.assertIn('payment evidence', details['evidence'][0])
        self.assertIn('reason', details)
        details = self.errors(self.refund_data(original['id'], amount='0'))
        self.assertIn('must be less than the airline / vendor refund', details['service_charge'][0])
        # Checking only saves nothing.
        response = self.post('refunds', {**self.refund_data(original['id']), 'check_only': True})
        self.assertEqual(response.data, {'ok': True})
        self.assertFalse(ServiceRequest.objects.filter(service='refund').exists())

    def test_what_cannot_be_refunded(self):
        cancelled = self.original()
        self.post(f'{cancelled["id"]}/cancel', {'reason': 'Typo'})
        self.assertIn('only a transaction that went through', self.errors(self.refund_data(cancelled['id']))['original_id'][0])
        nothing = self.original(self.ticket(pnr='NOPAY1', amount_paid='0', evidence=None, part_payment_reason='Later'))
        self.send_for_approval(nothing['id'])
        self.post(f'{nothing["id"]}/approve', user=self.manager)
        self.post(f'{nothing["id"]}/approve', user=self.ed)
        self.assertIn('Nothing has been paid', self.errors(self.refund_data(nothing['id']))['original_id'][0])
        refund = self.refund(self.original(self.ticket(pnr='REFND1', evidence=self.evidence(key='b.pdf')))['id'])
        self.assertIn('cannot itself be refunded', self.errors(self.refund_data(refund['id'], key='c.pdf'))['original_id'][0])
        # Only Operations makes refunds.
        original = self.original(self.ticket(pnr='OTHER1', evidence=self.evidence(key='d.pdf')))
        self.assertEqual(self.post('refunds', self.refund_data(original['id']), user=self.manager).status_code, 403)

    def test_refunds_together_are_capped_at_what_was_paid(self):
        original = self.original()
        self.refund(original['id'], amount='100000')
        details = self.errors(self.refund_data(original['id'], key='second.pdf', amount='50000'))
        self.assertIn('₦100,000.00 is already refunded or being refunded, so at most ₦49,300.00', details['amount'][0])
        second = self.refund(original['id'], key='second.pdf', amount='49300')
        self.assertFalse(self.get(original['id'], self.agent)['allowed']['refund'])
        # A cancelled refund gives its share back.
        self.post(f'{second["id"]}/cancel', {'reason': 'Duplicate'}, user=self.agent)
        self.assertTrue(self.get(original['id'], self.agent)['allowed']['refund'])

    def test_a_refund_in_the_pricing_currency(self):
        usd = {'pricing_currency': 'USD', 'pricing_rate': '1500', 'selling_price': '100', 'cost_price': '90'}
        original = self.original(self.ticket(**usd, payment_currency='USD', payment_rate='1500', amount_paid='100'))
        details = self.errors(self.refund_data(original['id'], amount='101'))
        self.assertIn('USD 100.00', details['amount'][0])
        refund = self.refund(original['id'], amount='40')
        self.assertEqual(
            (refund['pricing_currency'], refund['foreign_selling_price'], refund['selling_price']), ('USD', '40.00', '60000.00'),
        )
        self.assertIn('Amount: ₦60,000', refund['title'])
        self.assertIn(original['reference'], refund['title'])


class FlowTests(RefundTestBase):
    def test_first_approval_internal_control_then_the_ed(self):
        original = self.original()
        refund = self.refund(original['id'])
        self.assertTrue(refund['reference'].startswith('RFD-'))
        self.assertEqual((refund['status'], refund['approval_stage'], refund['review_status']), ('pending_approval', 'review', ''))
        self.assertEqual(refund['refund']['original']['reference'], original['reference'])
        self.assertEqual(refund['refund']['method'], 'transfer')
        self.assertEqual(refund['payment_status'], '')
        self.assertTrue(RequestEvent.objects.filter(request_id=original['id'], action='refund_requested').exists())
        # The head of Operations reviews it first (2026-12-18); the first approvers hear of it;
        # the ED neither hears of it nor sees it yet.
        told = self.told('service_request_review_needed')
        self.assertIn('head@example.com', told)
        self.assertIn('saleshead@example.com', told)
        self.assertNotIn(self.ed.username, told)
        self.assertFalse(self.visible_to(self.ed, refund['id']))
        self.as_user(self.ed)
        self.assertNotIn(refund['id'], [row['id'] for row in self.client.get(BASE).data['results']])
        self.assertTrue(self.visible_to(self.controller, refund['id']))

        # Internal Control cannot approve; the ED cannot approve before it.
        self.assertEqual(self.post(f'{refund["id"]}/recommend', {'note': 'ok'}, user=self.controller).status_code, 409)
        self.send_for_approval(refund['id'])
        self.assertEqual(self.post(f'{refund["id"]}/approve', user=self.manager).status_code, 200)
        detail = self.get(refund['id'], self.controller)
        self.assertEqual(detail['approval_stage'], 'recommend')
        self.assertTrue(detail['allowed']['recommend'] and detail['allowed']['send_back'])
        self.assertFalse(detail['allowed']['approve'])
        # Hidden from the ED until Internal Control recommends it.
        self.assertEqual(self.post(f'{refund["id"]}/approve', user=self.ed).status_code, 404)
        self.assertEqual(self.post(f'{refund["id"]}/approve', user=self.sales_head).status_code, 409)  # moved on (L-6)
        self.assertIn('ctl@example.com', self.told('service_request_refund_to_check'))
        self.as_user(self.controller)
        self.assertIn(refund['id'], [row['id'] for row in self.client.get(BASE, {'awaiting_me': 'true'}).data['results']])

        # Sent back: the submitter changes it and it starts again.
        response = self.post(f'{refund["id"]}/send-back', {'reason': 'Attach the airline refund notice.'}, user=self.controller)
        self.assertEqual(response.data['status'], 'sent_back')
        self.assertIn('agent@example.com', self.told('service_request_refund_sent_back'))
        self.assertTrue(self.get(refund['id'], self.agent)['allowed']['resubmit'])
        # The form being changed leaves the refund's own amount out of what is left.
        self.as_user(self.agent)
        info = self.client.get(f'{BASE}/{original["id"]}/refund-info').data
        self.assertEqual(info['refundable'], '137300.00')
        info = self.client.get(f'{BASE}/{original["id"]}/refund-info', {'editing': refund['id']}).data
        self.assertEqual(info['refundable'], '149300.00')
        response = self.post(f'{refund["id"]}/resubmit', self.refund_data(original['id'], key='notice.pdf', amount='15000'), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        # It starts again at the head of Operations' review (2026-12-18).
        self.assertEqual((response.data['status'], response.data['approval_stage']), ('pending_approval', 'review'))
        changes = RequestEvent.objects.get(request_id=refund['id'], action='resubmitted').changes
        self.assertIn(['Amount to refund', '12,000.00', '15,000.00'], changes)

        # Recommended: now the ED sees it and is asked.
        self.to_final(refund['id'])
        self.assertTrue(self.visible_to(self.ed, refund['id']))
        self.assertIn(self.ed.username, self.told('service_request_approval_needed'))
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(f'{refund["id"]}/approve', user=self.ed)
        # The head of Operations' review before the approvals counts: Accounts is asked to pay at once.
        self.assertEqual((response.data['status'], response.data['review_status']), ('approved', 'reviewed'))
        self.assertEqual(response.data['refund']['payout_status'], 'awaiting')
        self.assertFalse(response.data['allowed']['request_change'])
        self.assertIn('acc@example.com', self.told('service_request_refund_to_pay'))
        original_now = self.get(original['id'], self.agent)
        self.assertEqual(original_now['refund_status'], 'partly_refunded')
        self.assertEqual([row['reference'] for row in original_now['refunds']], [refund['reference']])
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_REFUND_RECOMMENDED').exists())
        # Approved: it can no longer be cancelled, voided or sent back by the reviewer.
        self.assertEqual(self.post(f'{refund["id"]}/cancel', {'reason': 'x'}, user=self.agent).status_code, 409)
        self.assertEqual(self.post(f'{refund["id"]}/request-change', {'reason': 'x'}, user=self.ops_head).status_code, 409)

    def test_accounts_pays_a_transfer_out(self):
        original = self.original()
        refund = self.refund(original['id'], amount='149300')
        self.approved(refund['id'])
        self.assertEqual(self.get(original['id'], self.agent)['refund_status'], 'refunded')
        # Reviewed by the head of Operations before the approvals (2026-12-18): Accounts sees it at once.
        self.assertTrue(self.visible_to(self.accountant, refund['id']))
        self.assertFalse(self.get(refund['id'], self.ops_head)['allowed']['pay_out'])
        detail = self.get(refund['id'], self.accountant)
        self.assertTrue(detail['allowed']['pay_out'])
        self.assertFalse(self.get(refund['id'], self.agent)['allowed']['pay_out'])
        response = self.post(f'{refund["id"]}/pay-out', {'evidence': self.evidence(self.accountant, 'transfer.pdf')}, user=self.agent)
        self.assertEqual(response.status_code, 403)
        response = self.post(f'{refund["id"]}/pay-out', {'evidence': self.evidence(self.accountant, 'transfer.pdf')}, user=self.accountant)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['refund']['payout_status'], 'paid_out')
        self.assertEqual(response.data['refund']['payout_name'], 'proof.pdf')
        self.assertIn('agent@example.com', self.told('service_request_refund_paid_out'))
        self.assertEqual(self.post(f'{refund["id"]}/pay-out', {'evidence': self.evidence(self.accountant, 'again.pdf')}).status_code, 409)

    def test_a_credit_note_comes_off_what_the_client_owes(self):
        original = self.original(self.credit_ticket())
        client = CreditClient.objects.get(pk=self.client_ngn.pk)
        self.assertEqual(client.credit_utilization, Decimal('349300'))
        self.assertIn('method', self.post('refunds', self.refund_data(original['id']), user=self.agent).data['error']['details'])
        refund = self.refund(original['id'], method='credit_note', amount='49300', bank_name='', account_number='', account_name='')
        self.assertEqual(refund['refund']['bank_name'], '')
        approved = self.approved(refund['id'])
        client.refresh_from_db()
        self.assertEqual(client.credit_utilization, Decimal('300000'))
        self.assertTrue(approved['refund']['credit_restored'])
        self.assertEqual(approved['refund']['payout_status'], '')
        self.assertFalse(approved['allowed']['pay_out'])

    def test_a_credit_note_cannot_be_more_than_the_client_owes(self):
        original = self.original(self.credit_ticket())
        CreditClient.objects.filter(pk=self.client_ngn.pk).update(credit_utilization=Decimal('1000'))
        response = self.post('refunds', self.refund_data(original['id'], method='credit_note', amount='5000'), user=self.agent)
        self.assertIn('owes ₦1,000.00, less than this credit note', response.data['error']['details']['amount'][0])
        # It can be transferred instead.
        refund = self.refund(original['id'], method='transfer', amount='5000')
        self.assertEqual(refund['refund']['method'], 'transfer')

    def test_a_transaction_with_a_refund_cannot_be_voided(self):
        original = self.original()
        refund = self.refund(original['id'])
        self.assertFalse(self.get(original['id'], self.agent)['allowed']['void'])
        self.assertEqual(self.post(f'{original["id"]}/void', {'reason': 'x'}).status_code, 409)
        self.assertFalse(self.get(refund['id'], self.agent)['allowed']['void'])
        self.post(f'{refund["id"]}/cancel', {'reason': 'Not needed'})
        # Its payment is confirmed, so still no void (2026-12-21); without that it could be.
        self.assertFalse(self.get(original['id'], self.agent)['allowed']['void'])
        ServiceRequest.objects.filter(pk=original['id']).update(payment_confirmation='')
        self.assertTrue(self.get(original['id'], self.agent)['allowed']['void'])

    def test_rejected_by_the_first_approver_reaches_nobody_else(self):
        original = self.original()
        refund = self.refund(original['id'])
        self.send_for_approval(refund['id'])
        Notification.objects.all().delete()
        response = self.post(f'{refund["id"]}/reject', {'reason': 'No airline notice.'}, user=self.manager)
        self.assertEqual(response.data['status'], 'rejected')
        told = self.told('service_request_rejected')
        self.assertIn('agent@example.com', told)
        self.assertNotIn(self.ed.username, told)
        self.assertNotIn('ctl@example.com', told)
        # Its share of the cap is free again.
        self.refund(original['id'], key='again.pdf', amount='149300')


class RefundExportTests(RefundTestBase, ExportTestBase):
    def setUp(self):
        super().setUp()
        Audience.objects.create(service='refund', purpose='export', kind='unit_members', unit=self.accounts)

    def test_refunds_have_their_own_sheet_and_stay_out_of_the_totals(self):
        original = self.original()
        refund = self.refund(original['id'])
        self.approved(refund['id'])
        for request_id in (original['id'], refund['id']):
            self.move_to(request_id, PAST)
        # The refund is reviewed already: its early review counts (2026-12-18).
        self.assertEqual(self.post(f'{original["id"]}/review', user=self.ops_head).status_code, 200)
        workbook = self.workbook(self.export(start=PAST.isoformat()))
        transactions = self.records(workbook['Tickets'])
        self.assertEqual([row['Reference'] for row in transactions], [original['reference']])
        self.assertEqual(transactions[0]['Refund status'], 'Partly refunded')
        rows = self.records(workbook['Refunds'])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['Reference'], row['Refund of'], row['Refund by']), (refund['reference'], original['reference'], 'Transfer'))
        self.assertEqual((row['Amount to refund (NGN)'], row['Paid by the client']), (12000, 149300))
        self.assertEqual((row['Account number'], row['Client approval obtained']), ('0123456789', 'Yes'))
        self.assertEqual(row["Internal Control's comment"], 'Figures checked against the airline.')
        summary = [list(line) for line in workbook['Summary'].iter_rows(values_only=True)]
        self.assertIn(['Refunds (own sheet, not in totals)', 1, None, None, None], summary)
        self.assertTrue(RefundDetails.objects.filter(request_id=refund['id']).exists())
