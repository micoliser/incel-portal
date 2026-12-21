"""Stage E of the team review of 2026-12-07: editing a reviewed transaction.
The submitter asks with a reason, the head of Operations grants or declines,
a grant allows one round of changes, then it is reviewed again, and Tourism
Accounts and everyone told when it went through hear of it."""

from decimal import Decimal

from applications.models import AuditLog
from notifications.models import Notification
from service_requests.models import RequestEvent, ReviewDay, TicketDetails
from service_requests.tests.test_api import BASE
from service_requests.tests.test_export import ExportTestBase
from service_requests.tests.test_review import PAST, ReviewTestBase


class EditTestBase(ReviewTestBase):
    def reviewed(self, data, day=PAST):
        created = self.submit(data).data
        self.move_to(created['id'], day)
        response = self.post(f'{created["id"]}/review', user=self.ops_head)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def ask(self, request_id, reason='The client changed the passenger name'):
        return self.post(f'{request_id}/request-edit', {'reason': reason}, user=self.agent)

    def grant(self, request_id, user=None):
        return self.post(f'{request_id}/grant-edit', user=user or self.ops_head)


class AskingTests(EditTestBase):
    def test_only_the_submitter_asks_once_it_is_reviewed(self):
        created = self.submit(self.ticket()).data
        # Before its review too (2026-12-18): the head of Operations grants it.
        self.assertTrue(created['allowed']['request_edit'])
        self.post(f'{created["id"]}/request-change', {'reason': 'Fix the route'}, user=self.ops_head)
        self.assertEqual(self.ask(created['id']).status_code, 409)  # changes asked for: make them instead
        reviewed = self.reviewed(self.ticket(pnr='EDIT01', evidence=self.evidence(key='e1.pdf')))
        self.assertTrue(self.get(reviewed['id'], self.agent)['allowed']['request_edit'])
        self.assertFalse(self.get(reviewed['id'], self.agent2)['allowed']['request_edit'])
        self.assertEqual(self.post(f'{reviewed["id"]}/request-edit', {'reason': 'x'}, user=self.agent2).status_code, 403)
        self.assertEqual(self.post(f'{reviewed["id"]}/request-edit', {'reason': ''}, user=self.agent).status_code, 400)

        response = self.ask(reviewed['id'])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['edit_status'], response.data['edit_reason']), ('requested', 'The client changed the passenger name'))
        self.assertFalse(response.data['allowed']['request_edit'])
        self.assertEqual(self.ask(reviewed['id']).status_code, 409)  # already asked
        self.assertEqual(self.told('service_request_edit_requested'), {'head@example.com'})
        self.assertTrue(RequestEvent.objects.filter(request_id=reviewed['id'], action='edit_requested').exists())
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_EDIT_REQUESTED').exists())
        # The head of Operations finds it with the filter.
        self.as_user(self.ops_head)
        listed = self.client.get('/api/v1/service-requests', {'edit_status': 'requested'}).data['results']
        self.assertEqual([row['id'] for row in listed], [reviewed['id']])


class DecidingTests(EditTestBase):
    def test_only_the_reviewer_decides_and_a_decline_needs_a_reason(self):
        reviewed = self.reviewed(self.ticket())
        self.assertEqual(self.grant(reviewed['id']).status_code, 409)  # nothing asked yet
        self.ask(reviewed['id'])
        self.assertTrue(self.get(reviewed['id'], self.ops_head)['allowed']['decide_edit'])
        self.assertFalse(self.get(reviewed['id'], self.agent)['allowed']['decide_edit'])
        for user in (self.agent, self.ed, self.accountant):
            self.assertEqual(self.grant(reviewed['id'], user).status_code, 403, user)
        self.assertEqual(self.post(f'{reviewed["id"]}/decline-edit', {}, user=self.ops_head).status_code, 400)

        response = self.post(f'{reviewed["id"]}/decline-edit', {'reason': 'Make a refund instead'}, user=self.ops_head)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['edit_status'], response.data['edit_reason']), ('', ''))
        self.assertEqual(self.told('service_request_edit_decided'), {'agent@example.com'})
        self.assertIn('Make a refund instead', Notification.objects.get(notification_type='service_request_edit_decided').body)
        self.assertEqual(RequestEvent.objects.get(request_id=reviewed['id'], action='edit_declined').note, 'Make a refund instead')
        # Declined: they may ask again.
        self.assertTrue(self.get(reviewed['id'], self.agent)['allowed']['request_edit'])

    def test_a_grant_allows_the_edit(self):
        reviewed = self.reviewed(self.ticket())
        self.ask(reviewed['id'])
        response = self.grant(reviewed['id'])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['edit_status'], response.data['review_status']), ('granted', 'reviewed'))
        self.assertEqual(self.told('service_request_edit_decided'), {'agent@example.com'})
        detail = self.get(reviewed['id'], self.agent)
        self.assertTrue(detail['allowed']['resubmit'])
        self.assertFalse(detail['allowed']['cancel'])  # still reviewed: an edit is not a cancel


class EditingTests(EditTestBase):
    def test_an_edit_goes_back_for_review(self):
        reviewed = self.reviewed(self.ticket())
        ReviewDay.objects.filter(day=PAST).update(reviewed_notice_at='2026-01-01T00:00:00Z')
        self.ask(reviewed['id'])
        self.grant(reviewed['id'])
        changed = self.ticket(selling_price='150000', amount_paid='150000', evidence=reviewed['evidence'])
        response = self.post(f'{reviewed["id"]}/resubmit', changed, user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['review_status'], response.data['edit_status']), ('awaiting', ''))
        self.assertTrue(response.data['edited_after_review'])
        event = RequestEvent.objects.get(request_id=reviewed['id'], action='edited')
        self.assertIn(['Selling price', '149,300.00', '150,000.00'], event.changes)
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_EDITED').exists())
        self.assertTrue({'head@example.com', 'acc@example.com'} <= self.told('service_request_edited'))
        # Accounts will be told again once the day is fully reviewed.
        self.assertIsNone(ReviewDay.objects.get(day=PAST).reviewed_notice_at)
        # One round: it cannot be changed again without asking.
        self.assertEqual(self.post(f'{reviewed["id"]}/resubmit', changed, user=self.agent).status_code, 409)
        self.assertEqual(self.post(f'{reviewed["id"]}/review', user=self.ops_head).status_code, 200)

    def test_an_edit_tells_everyone_told_when_it_went_through(self):
        reviewed = self.reviewed(self.credit_ticket(selling_price='100000', cost_price='90000'))
        other = self.reviewed(self.ticket(pnr='OTHER1', evidence=self.evidence(key='o.pdf')))
        self.ask(reviewed['id'])
        # Granted: that transaction alone opens; the rest of the day stays reviewed.
        self.grant(reviewed['id'])
        self.assertEqual(self.post(f'{other["id"]}/request-change', {'reason': 'x'}, user=self.ops_head).status_code, 409)

        response = self.post(
            f'{reviewed["id"]}/resubmit', self.credit_ticket(selling_price='120000', cost_price='90000'), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['edited_after_review'])
        self.assertEqual(response.data['review_status'], 'awaiting')
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('320000.00'))  # 100,000 back, 120,000 charged
        self.assertIn('after its review', Notification.objects.get(recipient__email='acc@example.com', notification_type='service_request_edited').body)
        # Accounts and everyone told when it went through hear it changed.
        told = self.told('service_request_edited')
        self.assertTrue({'acc@example.com', 'ctl@example.com', 'tm@example.com', 'head@example.com'} <= told)
        self.assertNotIn('agent@example.com', told)  # the one who edited it

        # The reviewer reviews it again; cancelling stays closed off.
        detail = self.get(reviewed['id'], self.ops_head)
        self.assertTrue(detail['allowed']['review'])
        self.assertFalse(self.get(reviewed['id'], self.agent)['allowed']['cancel'])
        self.assertEqual(self.post(f'{reviewed["id"]}/cancel', {'reason': 'x'}, user=self.agent).status_code, 409)
        self.assertEqual(self.post(f'{reviewed["id"]}/review', user=self.ops_head).status_code, 200)
        # Reviewed again: locked once more.
        self.assertFalse(self.get(reviewed['id'], self.ops_head)['allowed']['request_change'])
        self.assertTrue(self.get(reviewed['id'], self.agent)['allowed']['request_edit'])

    def test_an_edit_over_the_limit_needs_the_approvals_again(self):
        # Held for the approvals: the transaction stands as reviewed, charge included (audit 2026-12-09 H-2).
        reviewed = self.reviewed(self.credit_ticket(selling_price='100000', cost_price='90000'))
        self.ask(reviewed['id'])
        self.grant(reviewed['id'])
        response = self.post(
            f'{reviewed["id"]}/resubmit', self.credit_ticket(selling_price='900000', cost_price='800000'), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual((data['status'], data['review_status'], data['approval_stage']), ('submitted', 'reviewed', 'review'))
        self.assertEqual(data['selling_price'], '100000.00')
        self.assertIn('Selling price', [label for label, _old, _new in data['held_change']['changes']])
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('300000.00'))  # the old charge stays
        self.assertFalse(data['allowed']['resubmit'])  # one change at a time
        self.send_for_approval(reviewed['id'])
        self.as_user(self.manager)
        queue = self.client.get(BASE, {'awaiting_me': 'true'}).data['results']
        self.assertIn(reviewed['id'], [str(row['id']) for row in queue])
        self.post(f'{reviewed["id"]}/approve', user=self.manager)
        response = self.post(f'{reviewed["id"]}/approve', user=self.ed)
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        # The head of Operations' review of the change counts as its review again (2026-12-18).
        self.assertEqual((data['review_status'], data['review_day'], data['approval_stage']), ('reviewed', str(PAST), ''))
        self.assertEqual((data['selling_price'], data['held_change'], data['edit_status']), ('900000.00', None, ''))
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('1100000.00'))  # approved over the limit

    def test_rejecting_a_held_edit_keeps_the_transaction(self):
        reviewed = self.reviewed(self.credit_ticket(selling_price='100000', cost_price='90000'))
        self.ask(reviewed['id'])
        self.grant(reviewed['id'])
        self.post(f'{reviewed["id"]}/resubmit', self.credit_ticket(selling_price='900000', cost_price='800000'), user=self.agent)
        self.send_for_approval(reviewed['id'])
        response = self.post(f'{reviewed["id"]}/reject', {'reason': 'Too much'}, user=self.manager)
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual((data['status'], data['review_status'], data['approval_stage']), ('submitted', 'reviewed', ''))
        self.assertEqual((data['selling_price'], data['held_change'], data['edit_status']), ('100000.00', None, 'granted'))
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('300000.00'))
        self.assertIsNotNone(TicketDetails.objects.get(request_id=reviewed['id']).active_pnr)  # its PNR is kept
        self.assertTrue(self.get(reviewed['id'], self.agent)['allowed']['resubmit'])  # a different change can still be made


class ExportTests(ExportTestBase):
    def test_edited_after_review_column(self):
        kept, edited = (self.submit(self.ticket(pnr=pnr, evidence=self.evidence(key=f'{pnr}.pdf'))).data for pnr in ('KEPT01', 'EDIT02'))
        for created in (kept, edited):
            self.move_to(created['id'], PAST)
            self.post(f'{created["id"]}/review', user=self.ops_head)
        self.post(f'{edited["id"]}/request-edit', {'reason': 'Wrong fare'}, user=self.agent)
        self.post(f'{edited["id"]}/grant-edit', user=self.ops_head)
        response = self.post(
            f'{edited["id"]}/resubmit',
            self.ticket(pnr='EDIT02', selling_price='150000', amount_paid='150000', evidence=edited['evidence']),
            user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.post(f'{edited["id"]}/review', user=self.ops_head)
        rows = {row['Reference']: row for row in self.records(self.workbook(self.export(start=str(PAST)))['Tickets'])}
        self.assertEqual(rows[edited['reference']]['Selling price (NGN)'], 150000)
        self.assertEqual(rows[kept['reference']]['Edited after review'], 'No')
        self.assertEqual(rows[edited['reference']]['Edited after review'], 'Yes')
