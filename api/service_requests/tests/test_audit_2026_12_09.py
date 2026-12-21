"""Fixes from the independent audit of 2026-12-09 (H-1, M-1 to M-3, L-2, L-5 to
L-7, L-9, L-10; H-2 is in test_stage_e and test_stage_f, L-3 in test_audit_fixes)."""

import threading
import uuid
from unittest import mock, skipUnless
from unittest.mock import MagicMock

from botocore.exceptions import ClientError
from django.db import connection, connections
from django.test import override_settings
from rest_framework.test import APIClient

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from service_requests import export, services
from applications.models import AuditLog
from clients.models import CreditClient
from service_requests.models import ApprovalDecision, RefundDetails, RequestEvent, RequestPayment, ServiceRequest, TicketDetails
from service_requests.serializers import ExportPresetSerializer
from service_requests.tests.test_api import BASE
from service_requests.tests.test_export_choices import PRESETS
from service_requests.tests.test_stage_f import PartPaymentTestBase
from service_requests.tests.test_export import TODAY, ExportTestBase
from service_requests.tests.test_review import PAST
from service_requests.tests.test_stage_g import RefundTestBase


class RefundedTransactionTests(RefundTestBase):
    def reviewed(self, data=None):
        created = self.original(data)
        self.move_to(created['id'], PAST)
        response = self.post(f'{created["id"]}/review', user=self.ops_head)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_h1_a_transaction_with_a_refund_cannot_be_cancelled(self):
        original = self.original()
        self.assertTrue(self.get(original['id'], self.agent)['allowed']['cancel'])
        self.refund(original['id'], amount='100000')
        self.assertFalse(self.get(original['id'], self.agent)['allowed']['cancel'])
        response = self.post(f'{original["id"]}/cancel', {'reason': 'Typo'}, user=self.agent)
        self.assertEqual(response.status_code, 409)
        self.assertIn('Cancel the refund', response.data['error']['message'])

    def test_h1_a_refund_of_a_closed_transaction_is_not_approved(self):
        original = self.original()
        refund = self.refund(original['id'], amount='100000')
        self.to_final(refund['id'])
        # However it got there (an earlier bug, or by hand), a closed original is not refunded.
        ServiceRequest.objects.filter(pk=original['id']).update(status=ServiceRequest.Status.CANCELLED)
        response = self.post(f'{refund["id"]}/approve', user=self.ed)
        self.assertEqual(response.status_code, 409)
        self.assertIn('cannot be refunded', response.data['error']['message'])

    def test_m1_an_edit_cannot_leave_less_paid_than_was_refunded(self):
        original = self.reviewed()
        self.approved(self.refund(original['id'], amount='149300')['id'])
        self.post(f'{original["id"]}/request-edit', {'reason': 'Fare changed'}, user=self.agent)
        self.post(f'{original["id"]}/grant-edit', user=self.ops_head)
        lower = self.ticket(selling_price='50000', cost_price='45000', amount_paid='50000', evidence=original['evidence'])
        response = self.post(f'{original["id"]}/resubmit', lower, user=self.agent)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('already been refunded', response.data['error']['details']['selling_price'][0])
        self.assertEqual(ServiceRequest.objects.get(pk=original['id']).selling_price, 149300)
        # A change that still covers the refund is fine.
        same = self.ticket(selling_price='149300', cost_price='140000', amount_paid='149300', evidence=original['evidence'])
        self.assertEqual(self.post(f'{original["id"]}/resubmit', same, user=self.agent).status_code, 200)


class ControlCharacterTests(ExportTestBase):
    def test_m2_control_characters_are_left_out(self):
        response = self.submit(self.ticket(client_name='ACME\x01 TRAVEL', passengers=['ADA\x0b OBI']))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['client_name'], 'ACME TRAVEL')
        # One already saved (before this fix) no longer breaks the export.
        ServiceRequest.objects.filter(pk=response.data['id']).update(client_name='OLD\x02 NAME', title='OLD\x02 NAME')
        TicketDetails.objects.filter(request_id=response.data['id']).update(vendor='VENDOR\x1f')
        self.post(f'{response.data["id"]}/review', user=self.ops_head)
        export = self.export(start=str(TODAY))
        self.assertEqual(export.status_code, 200)
        rows = self.records(self.workbook(export)['Tickets'])
        self.assertEqual(rows[0]['Client'], 'OLD NAME')


class OwnEditRequestTests(RefundTestBase):
    """The head of Operations also submits: their own edit or payment request
    goes to the Tourism manager (the line manager of their department)."""

    def test_m3_the_reviewer_does_not_grant_their_own_edit(self):
        created = self.original(self.ticket(evidence=self.evidence(self.ops_head)), user=self.ops_head)
        self.move_to(created['id'], PAST)
        self.post(f'{created["id"]}/review', user=self.ops_head)
        response = self.post(f'{created["id"]}/request-edit', {'reason': 'Wrong fare'}, user=self.ops_head)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.told('service_request_edit_requested'), {self.manager.email})
        self.assertFalse(response.data['allowed']['decide_edit'])
        refused = self.post(f'{created["id"]}/grant-edit', user=self.ops_head)
        self.assertEqual(refused.status_code, 403)
        self.assertIn('yourself', refused.data['error']['message'])
        self.assertTrue(self.get(created['id'], self.manager)['allowed']['decide_edit'])
        granted = self.post(f'{created["id"]}/grant-edit', user=self.manager)
        self.assertEqual(granted.status_code, 200, granted.data)
        self.assertEqual(granted.data['edit_status'], 'granted')

    def test_m3_others_edits_still_go_to_the_head_of_operations(self):
        created = self.original()
        self.move_to(created['id'], PAST)
        self.post(f'{created["id"]}/review', user=self.ops_head)
        self.post(f'{created["id"]}/request-edit', {'reason': 'Wrong fare'}, user=self.agent)
        self.assertEqual(self.post(f'{created["id"]}/grant-edit', user=self.manager).status_code, 403)
        self.assertEqual(self.post(f'{created["id"]}/grant-edit', user=self.ops_head).status_code, 200)


class FileRaceTests(RefundTestBase):
    """L-2: a file is checked again, under a lock, inside the transaction that saves it."""

    def test_l2_a_file_taken_since_the_check_is_refused(self):
        taken = self.original()
        with self.assertRaises(ValidationError):
            with transaction.atomic():
                services.recheck_files([{'object_key': taken['evidence']['object_key']}], user=self.agent2)
        # Its own request may keep it (a change).
        with transaction.atomic():
            services.recheck_files(
                [{'object_key': taken['evidence']['object_key']}], user=self.agent,
                own=ServiceRequest.objects.get(pk=taken['id']),
            )

    def test_l2_one_payout_proof_per_file(self):
        original = self.original()
        first = self.refund(original['id'], amount='1000')
        second = self.refund(original['id'], key='second.pdf', amount='1000')
        RefundDetails.objects.filter(request_id=first['id']).update(payout_key='payouts/proof.pdf')
        with self.assertRaises(IntegrityError), transaction.atomic():
            RefundDetails.objects.filter(request_id=second['id']).update(payout_key='payouts/proof.pdf')


class LatestApprovalTests(ExportTestBase):
    """L-5: approved again after a held change, the export shows the latest approvals."""

    def test_l5_the_latest_approval_is_exported(self):
        created = self.submit(self.credit_ticket(selling_price='900000', cost_price='850000')).data  # over the limit
        self.send_for_approval(created['id'])
        self.post(f'{created["id"]}/approve', user=self.manager)
        self.post(f'{created["id"]}/approve', user=self.ed)
        self.post(f'{created["id"]}/request-edit', {'reason': 'Fare went up'}, user=self.agent)
        self.post(f'{created["id"]}/grant-edit', user=self.ops_head)
        held = self.post(
            f'{created["id"]}/resubmit', self.credit_ticket(selling_price='950000', cost_price='900000'), user=self.agent,
        )
        self.assertEqual(held.status_code, 200, held.data)
        self.assertEqual(held.data['approval_stage'], 'review', held.data)
        self.send_for_approval(created['id'])
        self.assertEqual(self.post(f'{created["id"]}/approve', user=self.sales_head).status_code, 200)
        self.assertEqual(self.post(f'{created["id"]}/approve', user=self.ed).status_code, 200)
        self.post(f'{created["id"]}/review', user=self.ops_head)
        rows = self.records(self.workbook(self.export(start=str(TODAY)))['Tickets'])
        self.assertEqual(rows[0]['First approval by'], export._name(self.sales_head))



class DecidedAlreadyTests(PartPaymentTestBase):
    """L-6: a decision on a request that moved on is a conflict (409); who you are is 403."""

    def test_l6_a_decision_made_already_is_a_conflict(self):
        created = self.submit(self.part_paid()).data
        url = created['id']
        self.send_for_approval(url)
        self.assertEqual(self.post(f'{url}/send-back', {'reason': 'x'}, user=self.agent).status_code, 403)  # their own
        self.assertEqual(self.post(f'{url}/approve', user=self.manager).status_code, 200)
        self.assertEqual(self.post(f'{url}/approve', user=self.manager).status_code, 409)  # a double click
        self.assertEqual(self.post(f'{url}/reject', {'reason': 'No'}, user=self.sales_head).status_code, 409)  # beaten to it
        self.assertEqual(self.post(f'{url}/approve', user=self.agent).status_code, 403)  # their own
        self.assertEqual(self.post(f'{url}/approve', user=self.ed).status_code, 200)
        self.assertEqual(self.post(f'{url}/approve', user=self.ed).status_code, 409)


class RetryTests(PartPaymentTestBase):
    """L-7: a retry after a lost response gets back what was saved."""

    def test_l7_a_retried_payment_is_not_added_twice(self):
        reviewed = self.reviewed(self.part_paid())
        self.granted(reviewed['id'])
        token = str(uuid.uuid4())
        first = self.post(f'{reviewed["id"]}/payments', {**self.payment(), 'client_token': token}, user=self.agent)
        self.assertEqual(first.status_code, 200, first.data)
        again = self.post(f'{reviewed["id"]}/payments', {**self.payment(), 'client_token': token}, user=self.agent)
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(RequestPayment.objects.filter(request_id=reviewed['id']).count(), 1)
        checked = self.post(
            f'{reviewed["id"]}/payments', {**self.payment(), 'client_token': token, 'check_only': True}, user=self.agent,
        )
        self.assertEqual(checked.data, {'ok': True})
        # Without the token it is still refused: nothing was granted.
        self.assertEqual(self.post(f'{reviewed["id"]}/payments', self.payment(key='c.pdf'), user=self.agent).status_code, 409)

    def test_l7_a_retried_change_returns_what_was_saved(self):
        created = self.submit(self.ticket()).data
        self.move_to(created['id'], PAST)
        self.post(f'{created["id"]}/request-change', {'reason': 'Name'}, user=self.ops_head)
        token = str(uuid.uuid4())
        changed = self.ticket(client_name='AFRIWINGS LTD', evidence=created['evidence'], client_token=token)
        self.assertEqual(self.post(f'{created["id"]}/resubmit', changed, user=self.agent).status_code, 200)
        again = self.post(f'{created["id"]}/resubmit', changed, user=self.agent)
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(again.data['client_name'], 'AFRIWINGS LTD')
        self.assertEqual(RequestEvent.objects.filter(request_id=created['id'], action='resubmitted').count(), 1)
        # Asked for changes again, the same form may make a new change.
        self.post(f'{created["id"]}/request-change', {'reason': 'Name again'}, user=self.ops_head)
        changed['client_name'] = 'AFRIWINGS PLC'
        response = self.post(f'{created["id"]}/resubmit', changed, user=self.agent)
        self.assertEqual((response.status_code, response.data['client_name']), (200, 'AFRIWINGS PLC'))


class InactiveClientChangeTests(PartPaymentTestBase):
    def test_l9_a_change_keeps_its_own_inactive_client(self):
        created = self.submit(self.credit_ticket()).data
        self.move_to(created['id'], PAST)
        self.post(f'{created["id"]}/request-change', {'reason': 'Route'}, user=self.ops_head)
        self.client_ngn.status = CreditClient.Status.INACTIVE
        self.client_ngn.save()
        response = self.post(f'{created["id"]}/resubmit', self.credit_ticket(route='los-kan'), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        # A new request on it is still refused.
        self.assertIn('client_id', self.submit(self.credit_ticket(pnr='ZZ9ZZZ')).data['error']['details'])


class PresetTests(ExportTestBase):
    """L-10: presets are audit-logged, and a name saved at the same moment is a field error."""

    def call(self, method, path, body=None):
        self.as_user(self.accountant)
        return getattr(self.client, method)(path, body, format='json')

    def test_l10_presets_are_logged(self):
        created = self.call('post', PRESETS, {'name': 'Daily', 'sheets': ['tickets'], 'fields': []}).data
        self.call('patch', f'{PRESETS}/{created["id"]}', {'name': 'Daily check'})
        self.assertEqual(self.call('delete', f'{PRESETS}/{created["id"]}').status_code, 204)
        actions = list(
            AuditLog.objects.filter(action__startswith='SERVICE_REQUESTS_EXPORT_PRESET_').order_by('created_at')
            .values_list('action', flat=True)
        )
        self.assertEqual(actions, [
            'SERVICE_REQUESTS_EXPORT_PRESET_SAVED', 'SERVICE_REQUESTS_EXPORT_PRESET_CHANGED',
            'SERVICE_REQUESTS_EXPORT_PRESET_DELETED',
        ])

    def test_l10_a_name_taken_at_the_same_moment_is_a_field_error(self):
        self.call('post', PRESETS, {'name': 'Daily', 'sheets': ['tickets'], 'fields': []})
        # As if the other save landed between the check and this one.
        with mock.patch.object(ExportPresetSerializer, 'validate_name', lambda self, value: value):
            response = self.call('post', PRESETS, {'name': 'daily', 'sheets': ['tickets'], 'fields': []})
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('already exists', response.data['error']['details']['name'][0])


class LastRateTests(PartPaymentTestBase):
    """I-2: the forms compare a typed rate with the last rate used for that currency."""

    def test_i2_the_last_rate_of_each_currency(self):
        self.as_user(self.agent)
        self.assertEqual(self.client.get(f'{BASE}/last-rates').data, {'rates': {}})
        self.submit(self.ticket(pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='90',
                                amount_paid='100', payment_currency='USD', payment_rate='1500'))
        newer = self.submit(self.ticket(pnr='NEWER1', evidence=self.evidence(key='n.pdf'), pricing_currency='USD',
                                        pricing_rate='1520', selling_price='100', cost_price='90', amount_paid='100',
                                        payment_currency='USD', payment_rate='1520'))
        self.assertEqual(newer.status_code, 201, newer.data)
        self.as_user(self.agent)
        rates = self.client.get(f'{BASE}/last-rates').data['rates']
        self.assertEqual(rates['USD']['rate'], '1520')
        # A cancelled transaction's rate does not count (it may have been the typo).
        self.post(f'{newer.data["id"]}/cancel', {'reason': 'Wrong rate'}, user=self.agent)
        self.as_user(self.agent)
        self.assertEqual(self.client.get(f'{BASE}/last-rates').data['rates']['USD']['rate'], '1500')
        # Only those who submit.
        self.as_user(self.ed)
        self.assertEqual(self.client.get(f'{BASE}/last-rates').status_code, 403)


@override_settings(VERIFY_UPLOADS=True)
class UploadCheckTests(PartPaymentTestBase):
    """I-4: evidence is checked against storage, and a reused file keeps what was recorded."""

    def storage(self, **head):
        client = MagicMock()
        if head:
            client.head_object.return_value = head
        else:
            client.head_object.side_effect = ClientError({'Error': {'Code': '404'}}, 'HeadObject')
        return mock.patch('common.storage.s3_client', return_value=client), client

    def test_i4_evidence_is_checked_against_storage(self):
        storage, _client = self.storage(ContentLength=640, ContentType='application/pdf')
        with storage:
            created = self.submit(self.ticket())
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(ServiceRequest.objects.get(pk=created.data['id']).evidence_size, 640)
        for index, head in enumerate((
            {'ContentLength': 50 * 1024 * 1024, 'ContentType': 'application/pdf'},
            {'ContentLength': 100, 'ContentType': 'text/html'},
            {},
        )):
            storage, _client = self.storage(**head)
            with storage, mock.patch('common.storage.delete_object'):
                response = self.submit(self.ticket(pnr=f'BAD{index:03d}', evidence=self.evidence(key=f'bad{index}.pdf')))
            self.assertEqual(response.status_code, 400, head)
            self.assertIn('evidence', response.data['error']['details'])

    def test_i4_a_reused_file_keeps_what_was_recorded(self):
        storage, _client = self.storage(ContentLength=640, ContentType='application/pdf')
        with storage:
            created = self.submit(self.ticket()).data
        self.post(f'{created["id"]}/cancel', {'reason': 'Wrong day'}, user=self.agent)
        storage, client = self.storage(ContentLength=999, ContentType='image/png')
        with storage:
            again = self.submit(self.ticket(evidence={**self.evidence(), 'size': 5}))
        self.assertEqual(again.status_code, 201, again.data)
        client.head_object.assert_not_called()  # checked when it was first saved
        saved = ServiceRequest.objects.get(pk=again.data['id'])
        self.assertEqual((saved.evidence_size, saved.evidence_type), (640, 'application/pdf'))


@skipUnless(connection.vendor == 'postgresql', 'Needs row locks (CI runs on PostgreSQL).')
class ConcurrencyTests(PartPaymentTestBase):
    """I-4: two people acting at the same moment. Each request runs on its own
    connection and commits, so this runs like a TransactionTestCase."""

    serialized_rollback = True

    @classmethod
    def _databases_support_transactions(cls):
        return False  # no wrapping transaction: the threads must see committed rows

    def at_once(self, *calls):
        barrier = threading.Barrier(len(calls))
        results = [None] * len(calls)

        def run(index, user, path, body):
            try:
                client = APIClient()
                client.force_authenticate(user=user)
                barrier.wait()
                results[index] = client.post(f'{BASE}/{path}', body or {}, format='json').status_code
            finally:
                connections.close_all()

        threads = [threading.Thread(target=run, args=(index, *call)) for index, call in enumerate(calls)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return sorted(results)

    def test_i4_two_first_approvals_at_once(self):
        created = self.submit(self.part_paid()).data
        self.send_for_approval(created['id'])
        results = self.at_once(
            (self.manager, f'{created["id"]}/approve', None),
            (self.sales_head, f'{created["id"]}/approve', None),
        )
        self.assertEqual(results, [200, 409])
        self.assertEqual(ApprovalDecision.objects.filter(request_id=created['id'], stage='first').count(), 1)

    def test_i4_the_same_file_on_two_requests_at_once(self):
        results = self.at_once(
            (self.agent, 'tickets', self.ticket(pnr='RACE01')),
            (self.agent, 'tickets', self.ticket(pnr='RACE02')),
        )
        self.assertEqual(results, [201, 400])
        self.assertEqual(ServiceRequest.objects.filter(evidence_key=self.evidence()['object_key']).count(), 1)
