"""Up to five proof files per upload (2026-12-09): a request's payment evidence,
a later payment's proof, a refund's payment evidence and its payout proof.
The first file stays in the owner's own columns (and `evidence`); a form that
sends only `evidence` works as before."""

from service_requests.models import EvidenceFile, ServiceRequest
from service_requests.tests.test_api import BASE
from service_requests.tests.test_export import TODAY, ExportTestBase
from service_requests.tests.test_stage_f import PartPaymentTestBase
from service_requests.tests.test_stage_g import RefundTestBase


def named(evidence, name):
    return {**evidence, 'file_name': name}


class RequestEvidenceTests(ExportTestBase):
    def files(self, *keys, user=None):
        return [named(self.evidence(user, key), key) for key in keys]

    def test_several_files_are_kept_in_order(self):
        response = self.submit(self.ticket(evidence=..., evidence_files=self.files('a.pdf', 'b.pdf', 'c.pdf')))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual([item['file_name'] for item in response.data['evidence_files']], ['a.pdf', 'b.pdf', 'c.pdf'])
        # The first is still the request's evidence, for forms that know one file.
        self.assertEqual(response.data['evidence']['file_name'], 'a.pdf')
        self.assertEqual(list(EvidenceFile.objects.values_list('position', flat=True)), [2, 3])

    def test_a_form_with_one_evidence_works_as_before(self):
        response = self.submit(self.ticket())
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(response.data['evidence_files']), 1)

    def test_at_most_five_files_each_checked_and_named(self):
        response = self.submit(self.ticket(evidence=..., evidence_files=self.files(*'abcdef')))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error']['details']['evidence'], ['Attach at most 5 files.'])
        big = self.files('a.pdf', 'big.pdf')
        big[1]['size'] = 6 * 1024 * 1024
        response = self.submit(self.ticket(evidence=..., evidence_files=big))
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.data['error']['details']['evidence'][0].startswith('big.pdf: '))
        twice = self.files('a.pdf', 'a.pdf')
        response = self.submit(self.ticket(evidence=..., evidence_files=twice))
        self.assertEqual(response.data['error']['details']['evidence'], ['The same file is attached twice.'])

    def test_a_file_belongs_to_one_live_request(self):
        self.assertEqual(self.submit(self.ticket(evidence=..., evidence_files=self.files('a.pdf', 'b.pdf'))).status_code, 201)
        response = self.submit(self.ticket(pnr='QQ7RRT', evidence=..., evidence_files=self.files('c.pdf', 'b.pdf')))
        self.assertEqual(response.status_code, 400)
        self.assertIn('b.pdf: This file is already the evidence', str(response.data))

    def test_a_copy_of_a_cancelled_request_reuses_its_files(self):
        first = self.submit(self.ticket(evidence=..., evidence_files=self.files('a.pdf', 'b.pdf'))).data
        self.client.post(f'{BASE}/{first["id"]}/cancel', {'reason': 'x'}, format='json')
        response = self.submit(self.ticket(evidence=..., evidence_files=self.files('a.pdf', 'b.pdf'), created_from=first['id']))
        self.assertEqual(response.status_code, 201, response.data)

    def test_a_change_can_reorder_drop_and_add_files(self):
        created = self.submit(self.ticket(evidence=..., evidence_files=self.files('a.pdf', 'b.pdf'))).data
        self.post(f'{created["id"]}/request-change', {'reason': 'Add the second transfer'}, user=self.ops_head)
        response = self.post(
            f'{created["id"]}/resubmit', self.ticket(evidence=..., evidence_files=self.files('b.pdf', 'c.pdf')), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item['file_name'] for item in response.data['evidence_files']], ['b.pdf', 'c.pdf'])
        request = ServiceRequest.objects.get(pk=created['id'])
        self.assertEqual(request.evidence_name, 'b.pdf')
        changes = request.events.get(action='resubmitted').changes
        self.assertIn(['Payment evidence', 'a.pdf, b.pdf', 'b.pdf, c.pdf'], changes)
        # A form that sends only `evidence` leaves the other files as they are.
        self.post(f'{created["id"]}/request-change', {'reason': 'Again'}, user=self.ops_head)
        response = self.post(
            f'{created["id"]}/resubmit', self.ticket(evidence=named(self.evidence(key='b.pdf'), 'b.pdf')), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['evidence_files']), 2)

    def test_credit_keeps_no_files(self):
        response = self.submit(self.credit_ticket(evidence_files=self.files('a.pdf', 'b.pdf')))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['evidence_files'], [])
        self.assertFalse(EvidenceFile.objects.exists())

    def test_each_file_opens_by_number(self):
        created = self.submit(self.ticket(evidence=..., evidence_files=self.files('a.pdf', 'b.pdf'))).data
        link = f'{BASE}/{created["id"]}/evidence'
        self.assertIn(self.client.get(link, {'file': 2}).status_code, (200, 503))
        self.assertEqual(self.client.get(link, {'file': 3}).status_code, 400)
        self.assertEqual(self.client.get(link, {'file': 'x'}).status_code, 400)


    def test_the_export_names_every_file(self):
        self.reviewed(self.ticket(evidence=..., evidence_files=self.files('a.pdf', 'b.pdf')))
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Tickets'])
        self.assertEqual(rows[0]['Payment evidence file'], 'a.pdf, b.pdf')


class PaymentProofTests(PartPaymentTestBase):
    def test_a_later_payment_with_two_files(self):
        reviewed = self.reviewed(self.part_paid())
        self.granted(reviewed['id'])
        files = [named(self.evidence(key='p1.pdf'), 'p1.pdf'), named(self.evidence(key='p2.pdf'), 'p2.pdf')]
        response = self.post(f'{reviewed["id"]}/payments', {'amount': '49300', 'evidence_files': files}, user=self.agent)
        self.assertIn(response.status_code, (200, 201), response.data)
        payment = response.data['payments'][0]
        self.assertEqual([item['file_name'] for item in payment['evidence_files']], ['p1.pdf', 'p2.pdf'])
        self.as_user(self.ops_head)
        link = f'{BASE}/{reviewed["id"]}/evidence'
        self.assertIn(self.client.get(link, {'payment': payment['id'], 'file': 2}).status_code, (200, 503))
        # A file kept for a payment cannot be a new request's evidence.
        response = self.submit(self.ticket(pnr='QQ7RRT', evidence=..., evidence_files=[named(self.evidence(key='p2.pdf'), 'p2.pdf')]))
        self.assertEqual(response.status_code, 400)

    def test_a_payment_needs_a_file(self):
        reviewed = self.reviewed(self.part_paid())
        self.granted(reviewed['id'])
        response = self.post(f'{reviewed["id"]}/payments', {'amount': '49300'}, user=self.agent)
        self.assertEqual(response.data['error']['details']['evidence'], ['Attach the payment evidence (an image or a PDF).'])


class RefundFileTests(RefundTestBase):
    def test_supporting_documents_and_payout_proof(self):
        original = self.original()
        supporting = [named(self.evidence(key='s1.pdf'), 's1.pdf'), named(self.evidence(key='s2.pdf'), 's2.pdf')]
        refund = self.refund(original['id'], amount='149300', evidence=..., evidence_files=supporting)
        self.assertEqual([item['file_name'] for item in refund['evidence_files']], ['s1.pdf', 's2.pdf'])
        # The head of Operations' review before the approvals counts (2026-12-18): payable once approved.
        self.assertEqual(self.approved(refund['id'])['review_status'], 'reviewed')
        proof = [
            named(self.evidence(self.accountant, 't1.pdf'), 't1.pdf'),
            named(self.evidence(self.accountant, 't2.pdf'), 't2.pdf'),
        ]
        response = self.post(f'{refund["id"]}/pay-out', {'evidence_files': proof}, user=self.accountant)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item['file_name'] for item in response.data['refund']['payout_files']], ['t1.pdf', 't2.pdf'])
        self.assertEqual(response.data['refund']['payout_name'], 't1.pdf')
        link = f'{BASE}/{refund["id"]}/evidence'
        self.assertIn(self.client.get(link, {'payout': 'true', 'file': 2}).status_code, (200, 503))

    def test_a_cash_refund_needs_payment_evidence(self):
        original = self.original()
        response = self.post('refunds', self.refund_data(original['id'], evidence=...), user=self.agent)
        self.assertEqual(response.data['error']['details']['evidence'], ['Attach the payment evidence: proof the client paid (an image or a PDF).'])
