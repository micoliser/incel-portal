"""Stage 3 of the production feedback of 2026-12-18: the head of Operations
reviews everything that needs approval before the approvals (and that review
counts once approved), approvers can send back for changes, approvals take an
optional comment, the head of Operations has a backup set in Django admin, the
submitter can ask to edit before the review, and a part payment has the day
the client will pay, reminded on that day (the Monday list shows overdue ones)."""

from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.utils import timezone

from accounts.models import StaffProfile
from applications.models import AuditLog
from notifications.models import Notification
from service_requests import access, review
from service_requests.models import (
    ApprovalDecision, Audience, RequestEvent, ServiceRequest, SupervisorBackup,
)
from service_requests.services import remind_payments_due, remind_unpaid_balances
from service_requests.tests.test_review import PAST
from service_requests.tests.test_stage_f import PartPaymentTestBase
from service_requests.tests.test_stage_g import RefundTestBase

TODAY = timezone.localdate()
BASE = '/api/v1/service-requests'


class ReviewBeforeApprovalTests(PartPaymentTestBase):
    def over_limit(self, **overrides):
        return self.credit_ticket(selling_price='900000', cost_price='800000', **overrides)

    def test_only_the_head_of_operations_sends_it_on_or_back(self):
        created = self.submit(self.over_limit()).data
        self.assertEqual((created['status'], created['approval_stage']), ('pending_approval', 'review'))
        sales = self.get(created['id'], self.sales_head)['allowed']
        self.assertFalse(sales['approve'] or sales['reject'] or sales['send_back'])
        head = self.get(created['id'], self.ops_head)['allowed']
        self.assertTrue(head['approve'] and head['send_back'])
        self.assertFalse(head['reject'])  # it is sent on or back, never declined here
        self.assertEqual(self.post(f'{created["id"]}/reject', {'reason': 'No'}, user=self.ops_head).status_code, 409)
        self.as_user(self.ops_head)
        self.assertIn(created['id'], [row['id'] for row in self.client.get(BASE, {'awaiting_me': 'true'}).data['results']])

    def test_sent_on_with_a_comment(self):
        created = self.submit(self.over_limit()).data
        mail.outbox = []
        self.send_for_approval(created['id'], comment='The client always pays.')
        decision = ApprovalDecision.objects.get(request_id=created['id'], stage='review')
        self.assertEqual((decision.decision, decision.reason, decision.decided_by), ('approved', 'The client always pays.', self.ops_head))
        event = RequestEvent.objects.get(request_id=created['id'], action='review_passed')
        self.assertEqual(event.note, 'The client always pays.')
        notice = Notification.objects.filter(
            notification_type='service_request_approval_needed', recipient=self.sales_head,
        ).latest('created_at')
        self.assertIn('The client always pays.', notice.body)
        self.assertIn('agent@example.com', self.told('service_request_approval_needed'))  # the submitter follows it
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_REVIEW_PASSED').exists())

    def test_whoever_reviewed_it_cannot_give_the_first_approval(self):
        created = self.submit(self.over_limit()).data
        waiting = lambda user: created['id'] in [  # noqa: E731
            row['id'] for row in (self.as_user(user), self.client.get(BASE, {'awaiting_me': 'true'}))[1].data['results']
        ]
        self.send_for_approval(created['id'])
        # The head of Operations is a first approver too, but not of what they reviewed.
        allowed = self.get(created['id'], self.ops_head)['allowed']
        self.assertFalse(allowed['approve'] or allowed['reject'] or allowed['send_back'])
        self.assertFalse(waiting(self.ops_head))
        response = self.post(f'{created["id"]}/approve', user=self.ops_head)
        self.assertEqual(response.status_code, 409)
        self.assertIn('someone else must give the first approval', str(response.data))
        self.assertEqual(self.post(f'{created["id"]}/reject', {'reason': 'No'}, user=self.ops_head).status_code, 409)
        self.assertTrue(waiting(self.manager))
        self.assertEqual(self.post(f'{created["id"]}/approve', user=self.manager).data['approval_stage'], 'final')

    def test_reviewed_by_the_backup_the_head_of_operations_can_approve(self):
        backup = self.person('standin', self.tourism, self.sales)
        SupervisorBackup.objects.create(unit=self.operations, person=backup)
        created = self.submit(self.over_limit()).data
        self.assertEqual(self.post(f'{created["id"]}/approve', user=backup).data['approval_stage'], 'first')
        self.assertEqual(self.post(f'{created["id"]}/approve', user=backup).status_code, 409)
        self.assertEqual(self.post(f'{created["id"]}/approve', user=self.ops_head).data['approval_stage'], 'final')

    def test_the_early_review_counts_once_approved(self):
        created = self.submit(self.over_limit()).data
        self.send_for_approval(created['id'])
        self.post(f'{created["id"]}/approve', {'comment': 'Fine by me'}, user=self.manager)
        self.assertEqual(RequestEvent.objects.get(request_id=created['id'], action='first_approved').note, 'Fine by me')
        response = self.post(f'{created["id"]}/approve', {'comment': 'Approved'}, user=self.ed)
        data = response.data
        self.assertEqual((data['status'], data['review_status'], data['review_day']), ('approved', 'reviewed', str(TODAY)))
        self.assertEqual(data['reviewed_by']['id'], self.ops_head.pk)
        # The review is in the history once: the one before the approvals (2026-12-21).
        self.assertFalse(RequestEvent.objects.filter(request_id=created['id'], action='reviewed').exists())
        RequestEvent.objects.create(  # as made until then: kept, not shown
            request_id=created['id'], action='reviewed', actor=self.ops_head, note=review.EARLY_REVIEW_NOTE,
        )
        shown = [row['action'] for row in self.client.get(f'{BASE}/{created["id"]}/history').data['results']]
        self.assertNotIn('reviewed', shown)
        self.assertEqual(shown.count('review_passed'), 1)
        approved = Notification.objects.filter(notification_type='service_request_approved').latest('created_at')
        self.assertIn('Approved', approved.body)
        # Reviewed: it cannot be reviewed again; the submitter can ask to edit it.
        self.assertEqual(self.post(f'{created["id"]}/review', user=self.ops_head).status_code, 409)

    def test_a_review_of_an_earlier_round_does_not_count(self):
        created = self.submit(self.over_limit()).data
        self.send_for_approval(created['id'])
        self.post(f'{created["id"]}/approve', user=self.manager)
        # Approved before 2026-12-18 in effect: its review decision predates this round.
        RequestEvent.objects.create(
            request_id=created['id'], actor=self.agent, action=RequestEvent.Action.SENT_FOR_APPROVAL, note='again',
        )
        response = self.post(f'{created["id"]}/approve', user=self.ed)
        self.assertEqual(response.data['review_status'], 'awaiting')

    def test_nobody_reviews_their_own(self):
        created = self.submit(self.over_limit(), user=self.ops_head).data
        response = self.post(f'{created["id"]}/approve', user=self.ops_head)
        self.assertEqual(response.status_code, 403)


class SendBackTests(PartPaymentTestBase):
    def test_sent_back_by_the_head_of_operations_and_resubmitted(self):
        created = self.submit(self.part_paid()).data
        mail.outbox = []
        response = self.post(f'{created["id"]}/send-back', {'reason': 'Ask for more now.'}, user=self.ops_head)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['status'], response.data['approval_stage'], response.data['closed_reason']),
                         ('sent_back', '', 'Ask for more now.'))
        self.assertIn('agent@example.com', self.told('service_request_sent_back'))
        self.assertEqual({message.to[0] for message in mail.outbox}, {'agent@example.com'})  # the submitter's turn
        detail = self.get(created['id'], self.agent)
        self.assertTrue(detail['allowed']['resubmit'])
        self.assertFalse(self.get(created['id'], self.agent2)['allowed']['resubmit'])
        # Still part paid: it starts again at the head of Operations' review.
        again = self.post(f'{created["id"]}/resubmit', self.part_paid(paid='120000'), user=self.agent)
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual((again.data['status'], again.data['approval_stage']), ('pending_approval', 'review'))
        self.assertEqual(again.data['amount_paid'], '120000.00')
        self.assertEqual(again.data['closed_reason'], '')

    def test_paid_in_full_after_being_sent_back_goes_through(self):
        created = self.submit(self.part_paid()).data
        self.send_for_approval(created['id'])
        self.post(f'{created["id"]}/send-back', {'reason': 'Collect it all.'}, user=self.manager)
        response = self.post(f'{created["id"]}/resubmit', self.ticket(), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['status'], response.data['review_status'], response.data['payment_status']),
                         ('submitted', 'awaiting', 'paid'))
        self.assertIsNone(response.data['pay_by'])

    def test_credit_sent_back_by_the_ed_and_lowered_under_the_limit(self):
        created = self.submit(self.credit_ticket(selling_price='900000', cost_price='800000')).data
        self.send_for_approval(created['id'])
        self.post(f'{created["id"]}/approve', user=self.manager)
        response = self.post(f'{created["id"]}/send-back', {'reason': 'Too much on credit.'}, user=self.ed)
        self.assertEqual(response.data['status'], 'sent_back')
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('200000.00'))  # nothing charged
        response = self.post(
            f'{created["id"]}/resubmit', self.credit_ticket(selling_price='500000', cost_price='450000'), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'submitted')
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('700000.00'))  # charged as it went through

    def test_a_held_change_sent_back_is_dropped(self):
        created = self.submit(self.credit_ticket(selling_price='100000', cost_price='90000')).data
        self.post(f'{created["id"]}/request-change', {'reason': 'Amount'}, user=self.ops_head)
        self.post(f'{created["id"]}/resubmit', self.credit_ticket(selling_price='900000', cost_price='800000'), user=self.agent)
        self.send_for_approval(created['id'])
        response = self.post(f'{created["id"]}/send-back', {'reason': 'Keep it as it was.'}, user=self.sales_head)
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual((data['status'], data['approval_stage'], data['held_change']), ('submitted', '', None))
        self.assertEqual(data['selling_price'], '100000.00')
        self.assertIn('agent@example.com', self.told('service_request_sent_back'))

    def test_a_reason_is_needed_and_only_deciders_send_back(self):
        created = self.submit(self.part_paid()).data
        self.assertEqual(self.post(f'{created["id"]}/send-back', {}, user=self.ops_head).status_code, 400)
        self.assertEqual(self.post(f'{created["id"]}/send-back', {'reason': 'x'}, user=self.sales_head).status_code, 403)
        self.assertEqual(self.post(f'{created["id"]}/send-back', {'reason': 'x'}, user=self.agent).status_code, 403)


class RefundReviewTests(RefundTestBase):
    def test_a_refund_is_reviewed_first_and_sent_back_from_any_stage(self):
        original = self.original()
        refund = self.refund(original['id'])
        self.assertEqual(refund['approval_stage'], 'review')
        self.assertIn('head@example.com', self.told('service_request_review_needed'))
        response = self.post(f'{refund["id"]}/send-back', {'reason': 'Attach the notice.'}, user=self.ops_head)
        self.assertEqual(response.data['status'], 'sent_back')
        response = self.post(
            f'{refund["id"]}/resubmit', self.refund_data(original['id'], key='notice.pdf'), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['approval_stage'], 'review')
        approved = self.approved(refund['id'])
        self.assertEqual(approved['review_status'], 'reviewed')


class BackupTests(PartPaymentTestBase):
    def setUp(self):
        super().setUp()
        self.backup = self.person('backup', self.tourism, self.sales)

    def test_the_backup_does_what_the_head_of_operations_does(self):
        created = self.submit(self.part_paid()).data
        self.as_user(self.backup)
        self.assertIn(self.client.get(f"{BASE}/{created['id']}").status_code, (403, 404))  # not involved yet
        link = SupervisorBackup.objects.create(unit=self.operations, person=self.backup)
        self.assertTrue(access.can_review(self.backup, 'ticket'))
        self.assertIn(self.backup, access.users_for('ticket', Audience.Purpose.REVIEW))
        self.send_for_approval(created['id'], user=self.backup)
        cash = self.submit(self.ticket(pnr='BACKUP', evidence=self.evidence(key='b.pdf'))).data
        self.assertEqual(self.post(f'{cash["id"]}/review', user=self.backup).status_code, 200)
        # Switched off: no longer.
        link.is_active = False
        link.save()
        self.assertFalse(access.can_review(self.backup, 'ticket'))

    def test_the_backup_never_reviews_their_own(self):
        SupervisorBackup.objects.create(unit=self.operations, person=self.agent2)
        created = self.submit(self.part_paid(evidence=self.evidence(self.agent2)), user=self.agent2).data
        self.assertEqual(self.post(f'{created["id"]}/approve', user=self.agent2).status_code, 403)

    def test_the_backup_never_marks_their_own_transaction_reviewed(self):
        # 2026-12-21: after it went through too, the head of Operations reviews it.
        SupervisorBackup.objects.create(unit=self.operations, person=self.agent2)
        own = self.submit(self.ticket(evidence=self.evidence(self.agent2)), user=self.agent2).data
        other = self.submit(self.ticket(pnr='OTHER1', evidence=self.evidence(key='o.pdf'))).data
        self.assertEqual(own['review_status'], 'awaiting')
        allowed = self.get(own['id'], self.agent2)['allowed']
        self.assertFalse(allowed['review'] or allowed['request_change'])
        self.assertEqual(self.post(f'{own["id"]}/review', user=self.agent2).status_code, 403)
        response = self.post(f'{own["id"]}/request-change', {'reason': 'No'}, user=self.agent2)
        self.assertEqual(response.status_code, 403)
        # Review all leaves their own for the head of Operations.
        self.as_user(self.agent2)
        day = self.client.get(f'{BASE}/review-days').data['results'][0]
        self.assertEqual(day['can_review_all'], 1)
        self.assertEqual(self.post(f'review-days/{day["day"]}/review', {'count': 1}, user=self.agent2).data, {'reviewed': 1})
        self.assertEqual(self.get(other['id'])['review_status'], 'reviewed')
        self.assertEqual(self.get(own['id'])['review_status'], 'awaiting')
        self.assertEqual(self.post(f'{own["id"]}/review', user=self.ops_head).status_code, 200)

    def test_the_head_of_operations_decides_the_backups_edit(self):
        # 2026-12-21: not the Tourism manager.
        SupervisorBackup.objects.create(unit=self.operations, person=self.agent2)
        created = self.submit(self.ticket(evidence=self.evidence(self.agent2)), user=self.agent2).data
        self.post(f'{created["id"]}/review', user=self.ops_head)
        mail.outbox = []
        response = self.post(f'{created["id"]}/request-edit', {'reason': 'Wrong fare'}, user=self.agent2)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.told('service_request_edit_requested'), {self.ops_head.email})
        self.assertEqual(self.post(f'{created["id"]}/grant-edit', user=self.manager).status_code, 403)
        self.assertEqual(self.post(f'{created["id"]}/grant-edit', user=self.ops_head).status_code, 200)

    def test_an_inactive_backup_is_ignored(self):
        SupervisorBackup.objects.create(unit=self.operations, person=self.backup)
        StaffProfile.objects.filter(user=self.backup).update(is_active=False)
        self.assertFalse(access.can_review(self.backup, 'ticket'))


class EditBeforeReviewTests(PartPaymentTestBase):
    def test_asked_and_granted_before_the_review(self):
        created = self.submit(self.ticket()).data
        response = self.post(f'{created["id"]}/request-edit', {'reason': 'Wrong passenger'}, user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('before its review', Notification.objects.filter(
            notification_type='service_request_edit_requested',
        ).latest('created_at').body)
        self.assertEqual(self.post(f'{created["id"]}/grant-edit', user=self.ops_head).status_code, 200)
        response = self.post(
            f'{created["id"]}/resubmit', self.ticket(passengers=['AMAKA OBI']), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual((data['review_status'], data['edit_status'], data['edited_after_review']), ('awaiting', '', False))
        self.assertFalse(Notification.objects.filter(notification_type='service_request_edited_after_review').exists())
        self.assertEqual(self.post(f'{created["id"]}/review', user=self.ops_head).status_code, 200)


class PayByTests(PartPaymentTestBase):
    def test_required_and_not_in_the_past(self):
        details = self.submit(self.part_paid(pay_by=None)).data['error']['details']
        self.assertIn('pay_by', details)
        details = self.submit(self.part_paid(pay_by=str(TODAY - timedelta(days=1)))).data['error']['details']
        self.assertIn('pay_by', details)
        later = TODAY + timedelta(days=5)
        created = self.submit(self.part_paid(pay_by=str(later))).data
        self.assertEqual(created['pay_by'], str(later))
        self.assertIn(f'to be paid by {later:%d %b %Y}', RequestEvent.objects.get(
            request_id=created['id'], action='sent_for_approval',
        ).note)
        # Paid in full: no date kept.
        self.assertIsNone(self.submit(self.ticket(pnr='FULL09', evidence=self.evidence(key='f.pdf'))).data['pay_by'])
        self.as_user(self.ops_head)
        listed = self.client.get(BASE, {'payment_status': 'unpaid'}).data['results']
        self.assertEqual(listed[0]['pay_by'], str(later))

    def test_a_later_payment_that_leaves_something_owed_needs_a_new_date(self):
        reviewed = self.reviewed(self.part_paid())
        response = self.post(f'{reviewed["id"]}/payments', self.payment(amount='30000', pay_by=None), user=self.agent)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('pay_by', response.data['error']['details'])
        later = TODAY + timedelta(days=3)
        response = self.post(f'{reviewed["id"]}/payments', self.payment(amount='30000', pay_by=str(later)), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['pay_by'], str(later))

    def test_paying_the_rest_needs_no_date(self):
        reviewed = self.reviewed(self.part_paid())
        response = self.post(f'{reviewed["id"]}/payments', self.payment(pay_by=None), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['payment_status'], 'paid')


class PaymentReminderTests(PartPaymentTestBase):
    def setUp(self):
        super().setUp()
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)

    def test_reminded_on_the_day_once(self):
        due = self.approved(self.part_paid())
        later = self.approved(self.part_paid(pnr='LATER1', evidence=self.evidence(key='l.pdf'),
                                             pay_by=str(TODAY + timedelta(days=2))))
        Notification.objects.all().delete()
        mail.outbox.clear()
        told = remind_payments_due()
        notices = Notification.objects.filter(notification_type='service_request_payment_due')
        self.assertEqual(told, notices.count())
        mine = notices.get(recipient=self.agent)
        self.assertIn(due['reference'], mine.body)
        self.assertNotIn(later['reference'], mine.body)
        self.assertEqual(
            set(notices.values_list('recipient__username', flat=True)),
            {'agent@example.com', 'head@example.com', 'acc@example.com', 'ctl@example.com'},
        )
        self.assertTrue(mail.outbox)
        self.assertEqual(remind_payments_due(), 0)  # once a day

    def test_monday_lists_only_overdue(self):
        overdue = self.approved(self.part_paid())
        today = self.approved(self.part_paid(pnr='TODAY1', evidence=self.evidence(key='t.pdf')))
        ServiceRequest.objects.filter(pk=overdue['id']).update(pay_by=PAST)
        Notification.objects.all().delete()
        remind_unpaid_balances()
        mine = Notification.objects.get(notification_type='service_request_unpaid_balances', recipient=self.agent)
        self.assertIn(overdue['reference'], mine.body)
        self.assertNotIn(today['reference'], mine.body)
        self.assertEqual(mine.title, 'Overdue payments')
        self.as_user(self.ops_head)
        listed = self.client.get(BASE, {'payment_status': 'overdue'}).data['results']
        self.assertEqual([row['id'] for row in listed], [overdue['id']])
        listed = self.client.get(BASE, {'payment_status': 'due_today'}).data['results']
        self.assertEqual([row['id'] for row in listed], [today['id']])
