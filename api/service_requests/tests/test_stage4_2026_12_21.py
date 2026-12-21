"""Stage 4 of the production feedback of 2026-12-18 (built 2026-12-21): refunds
restructured. The charges come first and are required, the amount to refund
is worked out (airline / vendor refund - service charge), the cancellation
charge goes, the client must have approved it with a document attached, and
the supporting document is now the payment evidence (required for cash only)."""

from service_requests.models import EvidenceFile, ExportPreset, RefundDetails, RequestEvent
from service_requests.tests.test_export_choices import CHOICES, PRESETS, ExportChoiceTestBase
from service_requests.tests.test_stage_g import BASE, RefundTestBase


class Stage4Base(RefundTestBase):
    def errors(self, data):
        response = self.post('refunds', data, user=self.agent)
        self.assertEqual(response.status_code, 400, response.data)
        return response.data['error']['details']


class AmountTests(Stage4Base):
    def test_the_amount_is_worked_out_from_the_charges(self):
        original = self.original()
        refund = self.refund(original['id'], vendor_refund='20000', service_charge='2500', amount=...)
        self.assertEqual(refund['selling_price'], '17500.00')
        self.assertEqual((refund['refund']['vendor_refund'], refund['refund']['service_charge']), ('20000.00', '2500.00'))

    def test_a_service_charge_of_0_is_allowed(self):
        original = self.original()
        refund = self.refund(original['id'], vendor_refund='5000', service_charge='0', amount=...)
        self.assertEqual(refund['selling_price'], '5000.00')

    def test_an_amount_sent_must_match(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], vendor_refund='20000', service_charge='2500', amount='18000'))
        self.assertIn('less the service charge: 17,500.00', details['amount'][0])

    def test_the_charges_are_required(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], vendor_refund=..., service_charge=..., amount=...))
        self.assertEqual(details['vendor_refund'], ['Enter the airline / vendor refund (0 if there is none).'])
        self.assertEqual(details['service_charge'], ['Enter the service charge (0 if there is none).'])

    def test_something_must_be_left_to_refund(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], vendor_refund='3000', service_charge='3000', amount=...))
        self.assertIn('must be less than the airline / vendor refund', details['service_charge'][0])

    def test_still_no_more_than_the_client_paid(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], vendor_refund='160000', service_charge='0', amount=...))
        self.assertIn('more than the client paid, ₦149,300.00', details['amount'][0])

    def test_the_cancellation_charge_is_ignored(self):
        original = self.original()
        refund = self.refund(original['id'], cancellation_charge='5000')
        self.assertIsNone(RefundDetails.objects.get(request_id=refund['id']).cancellation_charge)
        self.assertEqual(refund['selling_price'], '12000.00')


class ClientApprovalTests(Stage4Base):
    def test_no_approval_stops_it(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], client_approval=False))
        self.assertEqual(details['client_approval'], ["A refund needs the client's approval. Get it, then make the refund."])

    def test_the_document_is_required(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], client_approval_files=[]))
        self.assertEqual(details['client_approval_files'], ['Attach the client approval document (an image or a PDF).'])
        details = self.errors(self.refund_data(original['id'], client_approval_files=...))
        self.assertIn('client_approval_files', details)

    def test_the_document_is_kept_and_opens(self):
        original = self.original()
        files = [self.evidence(key='ok1.pdf'), self.evidence(key='ok2.pdf')]
        refund = self.refund(original['id'], client_approval_files=files)
        self.assertEqual([item['file_name'] for item in refund['refund']['client_approval_files']], ['proof.pdf', 'proof.pdf'])
        kept = EvidenceFile.objects.filter(request_id=refund['id'], kind='approval').order_by('position')
        self.assertEqual([item.position for item in kept], [1, 2])
        self.as_user(self.agent)
        link = f'{BASE}/{refund["id"]}/evidence'
        self.assertIn(self.client.get(link, {'approval': 'true', 'file': 2}).status_code, (200, 503))
        self.assertEqual(self.client.get(link, {'approval': 'true', 'file': 3}).status_code, 400)

    def test_a_file_is_not_both_documents(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], client_approval_files=[self.evidence(key='support.pdf')]))
        self.assertEqual(details['client_approval_files'], ['This file is already attached as the payment evidence.'])

    def test_a_document_already_used_elsewhere_is_refused(self):
        original = self.original()
        self.refund(original['id'], amount='1000')
        response = self.post('refunds', self.refund_data(original['id'], key='second.pdf', amount='1000',
                                                         client_approval_files=[self.evidence(key='approval-support.pdf')]),
                             user=self.agent)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('already the evidence', response.data['error']['details']['client_approval_files'][0])


class PaymentEvidenceTests(Stage4Base):
    def test_optional_for_a_credit_client(self):
        original = self.original(self.credit_ticket())
        refund = self.refund(original['id'], method='credit_note', amount='1000', evidence=...,
                             bank_name='', account_number='', account_name='')
        self.assertEqual(refund['evidence_files'], [])

    def test_required_for_a_cash_client(self):
        original = self.original()
        details = self.errors(self.refund_data(original['id'], evidence=...))
        self.assertIn('proof the client paid', details['evidence'][0])

    def test_a_credit_refund_sent_back_can_drop_it_and_change_the_document(self):
        original = self.original(self.credit_ticket())
        refund = self.refund(original['id'], method='credit_note', amount='1000', bank_name='', account_number='', account_name='')
        self.send_for_approval(refund['id'])
        self.post(f'{refund["id"]}/send-back', {'reason': 'Wrong document.'}, user=self.manager)
        response = self.post(f'{refund["id"]}/resubmit', self.refund_data(
            original['id'], method='credit_note', amount='1000', bank_name='', account_number='', account_name='',
            evidence=..., client_approval_files=[self.evidence(key='new-approval.pdf')],
        ), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['evidence_files'], [])
        keys = list(EvidenceFile.objects.filter(request_id=refund['id'], kind='approval').values_list('object_key', flat=True))
        self.assertEqual(len(keys), 1)
        self.assertTrue(keys[0].endswith('new-approval.pdf'))
        changes = RequestEvent.objects.get(request_id=refund['id'], action='resubmitted').changes
        self.assertIn('Payment evidence', [row[0] for row in changes])

    def test_kept_files_may_be_sent_again(self):
        original = self.original()
        refund = self.refund(original['id'])
        self.send_for_approval(refund['id'])
        self.post(f'{refund["id"]}/send-back', {'reason': 'Check the figures.'}, user=self.manager)
        response = self.post(f'{refund["id"]}/resubmit', self.refund_data(original['id'], amount='11000'), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['selling_price'], '11000.00')


class ExportTests(ExportChoiceTestBase):
    def test_a_renamed_field_keeps_old_presets_working(self):
        preset = ExportPreset.objects.create(
            name='Old', sheets=['refunds'], fields=['supporting_document_file'], created_by=self.accountant,
        )
        listed = self.call('get', PRESETS).data['results']
        self.assertEqual([row['fields'] for row in listed if str(row['id']) == str(preset.pk)], [['payment_evidence_file']])
        response = self.custom(sheets=['refunds'], fields=['supporting_document_file', 'client_approval_document_file'])
        self.assertEqual(response.status_code, 200)

    def test_the_new_column_is_offered(self):
        self.as_user(self.accountant)
        keys = {field['key'] for group in self.client.get(CHOICES).data['groups'] for field in group['fields']}
        self.assertIn('client_approval_document_file', keys)
        self.assertIn('payment_evidence_file', keys)
        self.assertNotIn('supporting_document_file', keys)
