"""Stage F of the team review of 2026-12-07: part payments. Cash received below
the selling price (nothing included) needs a reason and both approvals; later
payments are asked for, granted by the head of Operations, added with proof,
and reviewed again; unpaid balances are listed every Monday."""

from decimal import Decimal

from django.core import mail
from django.utils import timezone

from applications.models import AuditLog
from notifications.models import Notification
from service_requests import payments
from service_requests.models import Audience, RequestEvent, RequestPayment, ReviewDay, ServiceRequest
from service_requests.services import remind_unpaid_balances
from service_requests.tests.test_export import ExportTestBase
from service_requests.tests.test_review import PAST, ReviewTestBase


class PartPaymentTestBase(ReviewTestBase):
    def part_paid(self, paid='100000', reason='Balance on arrival', **overrides):
        return self.ticket(amount_paid=paid, part_payment_reason=reason, **overrides)

    def approved(self, data):
        created = self.submit(data).data
        self.assertEqual(created['status'], 'pending_approval', created)
        self.send_for_approval(created['id'])
        self.post(f'{created["id"]}/approve', user=self.manager)
        response = self.post(f'{created["id"]}/approve', user=self.ed)
        self.assertEqual(response.data['status'], 'approved', response.data)
        return response.data

    def reviewed(self, data, day=PAST):
        approved = self.approved(data)
        self.move_to(approved['id'], day)
        # The head of Operations' review before the approvals counts as its review (2026-12-18).
        self.assertEqual(approved['review_status'], 'reviewed', approved)
        return self.get(approved['id'], user=self.ops_head)

    def payment(self, key='later.pdf', **overrides):
        data = {'amount': '49300', 'evidence': self.evidence(key=key), 'pay_by': str(timezone.localdate())}
        data.update(overrides)
        return data

    def granted(self, request_id):
        self.assertEqual(self.post(f'{request_id}/request-payment', {}, user=self.agent).status_code, 200)
        self.assertEqual(self.post(f'{request_id}/grant-edit', user=self.ops_head).status_code, 200)


class SubmittingTests(PartPaymentTestBase):
    def test_a_part_payment_needs_a_reason_and_both_approvals(self):
        details = self.submit(self.ticket(amount_paid='100000')).data['error']['details']
        self.assertIn('part_payment_reason', details)
        created = self.submit(self.part_paid()).data
        self.assertEqual((created['status'], created['approval_stage']), ('pending_approval', 'review'))
        self.assertEqual(created['payment_status'], 'partially_paid')
        self.assertEqual(created['balance_due'], {'amount': '49300.00', 'currency': 'NGN'})
        self.assertEqual(created['part_payment_reason'], 'Balance on arrival')
        self.assertIn('Part paid (₦49,300.00 still owed, to be paid by', RequestEvent.objects.get(request_id=created['id'], action='sent_for_approval').note)
        notice = Notification.objects.filter(notification_type='service_request_review_needed').first()
        self.assertIn('part paid', notice.body)
        self.assertIn('saleshead@example.com', self.told('service_request_review_needed'))
        # The head of Operations sends it for approval, then a first approver and the ED approve:
        # it goes through already reviewed (2026-12-18).
        self.send_for_approval(created['id'])
        self.post(f'{created["id"]}/approve', user=self.manager)
        response = self.post(f'{created["id"]}/approve', user=self.ed)
        self.assertEqual((response.data['status'], response.data['review_status']), ('approved', 'reviewed'))

    def test_nothing_paid_needs_no_evidence(self):
        created = self.submit(self.part_paid(paid='0', evidence=None, payment_currency='USD', payment_rate='1500')).data
        self.assertEqual((created['payment_status'], created['amount_paid'], created['payment_currency']), ('not_paid', '0.00', ''))
        self.assertIsNone(created['evidence'])
        self.assertEqual(created['balance_due'], {'amount': '149300.00', 'currency': 'NGN'})
        self.assertIn('amount_paid', self.submit(self.ticket(amount_paid='-1')).data['error']['details'])

    def test_paid_in_full_needs_no_reason_and_goes_straight_through(self):
        created = self.submit(self.ticket(part_payment_reason='ignored')).data
        self.assertEqual((created['status'], created['payment_status'], created['part_payment_reason']), ('submitted', 'paid', ''))
        self.assertEqual(created['balance_due'], {'amount': '0.00', 'currency': 'NGN'})
        self.assertIsNone(created['excess_received'])

    def test_a_balance_in_the_pricing_currency(self):
        created = self.submit(self.part_paid(
            pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='90',
            payment_currency='USD', payment_rate='1500', paid='60',
        )).data
        self.assertEqual(created['balance_due'], {'amount': '40.00', 'currency': 'USD'})

    def test_the_submitter_and_everyone_hear_of_the_final_approval(self):
        # Guards the notice audiences: approval and rejection tell the submitter too.
        self.approved(self.part_paid())
        told = self.told('service_request_approved')
        self.assertTrue({'agent@example.com', 'ctl@example.com', 'saleshead@example.com', 'tm@example.com'} <= told)

    def test_credit_has_no_payment_status(self):
        created = self.submit(self.credit_ticket()).data
        self.assertEqual((created['payment_status'], created['balance_due']), ('', None))

    def test_a_change_that_leaves_more_owed_needs_the_approvals_again(self):
        created = self.approved(self.part_paid())
        # Reviewed already (the early review counts): the submitter asks to edit.
        self.post(f'{created["id"]}/request-edit', {'reason': 'Check the amount'}, user=self.agent)
        self.post(f'{created["id"]}/grant-edit', user=self.ops_head)
        same = self.post(f'{created["id"]}/resubmit', self.part_paid(paid='120000'), user=self.agent)
        self.assertEqual((same.data['status'], same.data['review_status']), ('approved', 'awaiting'))  # less owed: no approval
        self.post(f'{created["id"]}/request-change', {'reason': 'Again'}, user=self.ops_head)
        more = self.post(f'{created["id"]}/resubmit', self.part_paid(paid='50000'), user=self.agent)
        # Held: the transaction stays as it was until the change is approved (audit 2026-12-09 H-2),
        # starting at the head of Operations' review (2026-12-18).
        self.assertEqual((more.data['status'], more.data['approval_stage']), ('approved', 'review'))
        self.assertEqual(more.data['amount_paid'], '120000.00')
        self.assertIsNotNone(more.data['held_change'])
        self.assertIn('More is now owed', RequestEvent.objects.filter(request_id=created['id'], action='sent_for_approval').first().note)


class LaterPaymentTests(PartPaymentTestBase):
    def test_asking_granting_and_adding_a_payment(self):
        reviewed = self.reviewed(self.part_paid())
        self.assertTrue(self.get(reviewed['id'], self.agent)['allowed']['request_payment'])
        self.assertEqual(self.post(f'{reviewed["id"]}/payments', self.payment(), user=self.agent).status_code, 409)  # not granted
        response = self.post(f'{reviewed["id"]}/request-payment', {'note': 'Client paid the rest'}, user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['edit_status'], response.data['edit_kind']), ('requested', 'payment'))
        self.assertFalse(response.data['allowed']['request_edit'])  # one thing at a time
        self.assertEqual(self.told('service_request_payment_requested'), {'head@example.com'})
        self.assertEqual(self.post(f'{reviewed["id"]}/grant-edit', user=self.ops_head).status_code, 200)
        self.assertEqual(self.told('service_request_payment_decided'), {'agent@example.com'})
        detail = self.get(reviewed['id'], self.agent)
        self.assertTrue(detail['allowed']['add_payment'])
        self.assertFalse(detail['allowed']['resubmit'])  # a payment grant is not an edit

        # Checked first, without saving; only the submitter adds it.
        self.assertEqual(self.post(f'{reviewed["id"]}/payments', {**self.payment(), 'check_only': True}, user=self.agent).data, {'ok': True})
        self.assertEqual(self.post(f'{reviewed["id"]}/payments', {'amount': '0', 'evidence': self.payment()['evidence']}).status_code, 400)
        self.assertEqual(self.post(f'{reviewed["id"]}/payments', self.payment(), user=self.agent2).status_code, 403)
        self.assertEqual(RequestPayment.objects.count(), 0)

        response = self.post(f'{reviewed["id"]}/payments', self.payment(amount='30000'), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['payment_status'], response.data['review_status']), ('partially_paid', 'awaiting'))
        self.assertEqual(response.data['balance_due'], {'amount': '19300.00', 'currency': 'NGN'})
        self.assertEqual(response.data['payments'][0]['amount'], '30000.00')
        self.assertEqual((response.data['edit_status'], response.data['edit_kind']), ('', ''))
        self.assertEqual(
            RequestEvent.objects.get(request_id=reviewed['id'], action='payment_added').note,
            f'₦30,000.00 received. Still owed: ₦19,300.00. The client will pay the rest by {timezone.localdate():%d %b %Y}.',
        )
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_PAYMENT_ADDED').exists())
        # The reviewers and Tourism Accounts are told.
        self.assertEqual(self.told('service_request_payment_added'), {'head@example.com', 'acc@example.com'})
        # One payment per grant; it is reviewed again before another.
        self.assertEqual(self.post(f'{reviewed["id"]}/payments', self.payment(key='b.pdf'), user=self.agent).status_code, 409)
        self.assertEqual(self.post(f'{reviewed["id"]}/request-payment', {}, user=self.agent).status_code, 409)

        # Reviewed again, the rest comes in another currency, with a little more: paid, with the excess.
        self.post(f'{reviewed["id"]}/review', user=self.ops_head)
        self.granted(reviewed['id'])
        response = self.post(
            f'{reviewed["id"]}/payments', self.payment(key='usd.pdf', amount='13', currency='USD', rate='1500'), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['payment_status'], 'paid')
        self.assertEqual(response.data['excess_received'], {'amount': '200.00', 'currency': 'NGN'})
        self.assertEqual((response.data['payments'][1]['foreign_amount'], response.data['payments'][1]['amount']), ('13.00', '19500.00'))
        # Paid: nothing more to ask for.
        self.post(f'{reviewed["id"]}/review', user=self.ops_head)
        self.assertFalse(self.get(reviewed['id'], self.agent)['allowed']['request_payment'])

    def test_a_payment_is_reviewed_again_but_is_not_an_edit(self):
        reviewed = self.reviewed(self.part_paid())
        ReviewDay.objects.update_or_create(day=PAST, defaults={'reviewed_notice_at': '2026-01-01T00:00:00Z'})
        self.granted(reviewed['id'])
        response = self.post(f'{reviewed["id"]}/payments', self.payment(), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['payment_status'], 'paid')
        # Reviewable again; it does not count as an edit. Accounts will be told the day is done again.
        self.assertTrue(self.get(reviewed['id'], self.ops_head)['allowed']['review'])
        self.assertFalse(response.data['edited_after_review'])
        self.assertIsNone(ReviewDay.objects.get(day=PAST).reviewed_notice_at)
        self.assertEqual(self.post(f'{reviewed["id"]}/review', user=self.ops_head).status_code, 200)

    def test_the_proof_is_the_submitters_and_used_once(self):
        reviewed = self.reviewed(self.part_paid())
        self.granted(reviewed['id'])
        other = self.payment(evidence=self.evidence(user=self.agent2, key='x.pdf'))
        self.assertIn('not uploaded by you', str(self.post(f'{reviewed["id"]}/payments', other, user=self.agent).data))
        used = self.payment(evidence=self.evidence())  # the submission's own proof
        self.assertEqual(self.post(f'{reviewed["id"]}/payments', used, user=self.agent).status_code, 400)

    def test_a_declined_payment(self):
        reviewed = self.reviewed(self.part_paid())
        self.post(f'{reviewed["id"]}/request-payment', {}, user=self.agent)
        response = self.post(f'{reviewed["id"]}/decline-edit', {'reason': 'No proof of the transfer yet'}, user=self.ops_head)
        self.assertEqual((response.data['edit_status'], response.data['edit_kind']), ('', ''))
        self.assertEqual(RequestEvent.objects.get(request_id=reviewed['id'], action='payment_declined').note, 'No proof of the transfer yet')
        self.assertIn('No proof', Notification.objects.get(notification_type='service_request_payment_decided').body)

    def test_the_evidence_link_opens_a_later_payments_proof(self):
        reviewed = self.reviewed(self.part_paid())
        self.granted(reviewed['id'])
        response = self.post(f'{reviewed["id"]}/payments', self.payment(), user=self.agent)
        payment_id = response.data['payments'][0]['id']
        self.as_user(self.ops_head)
        response = self.client.get(f'/api/v1/service-requests/{reviewed["id"]}/evidence', {'payment': payment_id})
        self.assertIn(response.status_code, (200, 503))
        bad = self.client.get(f'/api/v1/service-requests/{reviewed["id"]}/evidence', {'payment': 'nope'})
        self.assertEqual(bad.status_code, 400)

    def test_list_filter(self):
        owing = self.approved(self.part_paid())
        self.submit(self.ticket(pnr='FULL01', evidence=self.evidence(key='f.pdf')))
        self.as_user(self.ops_head)
        listed = self.client.get('/api/v1/service-requests', {'payment_status': 'unpaid'}).data['results']
        self.assertEqual([row['id'] for row in listed], [owing['id']])


class ReminderTests(PartPaymentTestBase):
    def test_one_list_per_person_every_monday(self):
        first = self.approved(self.part_paid())
        second = self.approved(self.part_paid(paid='0', evidence=None, pnr='SECOND'))
        due = self.approved(self.part_paid(pnr='DUETDY', evidence=self.evidence(key='d.pdf')))  # due today: not overdue
        # Overdue only (2026-12-18): past the day the client said it would pay.
        ServiceRequest.objects.filter(pk__in=[first['id'], second['id']]).update(pay_by=PAST)
        self.submit(self.part_paid(pnr='PENDNG', evidence=self.evidence(key='p.pdf')))  # not approved yet: not listed
        self.submit(self.ticket(pnr='FULL02', evidence=self.evidence(key='f2.pdf')))  # paid
        Notification.objects.all().delete()
        mail.outbox.clear()
        # Internal Control: those who recommend refunds.
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)

        told = remind_unpaid_balances()
        notices = Notification.objects.filter(notification_type='service_request_unpaid_balances')
        self.assertEqual(told, notices.count())
        mine = notices.get(recipient=self.agent)
        self.assertIn(first['reference'], mine.body)
        self.assertIn(second['reference'], mine.body)
        self.assertIn('₦149,300.00 owed by AFRIWINGS (not paid)', mine.body)
        self.assertNotIn(due['reference'], mine.body)
        # The submitters, the head of Operations, Tourism Accounts and Internal Control (decided 2026-12-10).
        self.assertEqual(
            set(notices.values_list('recipient__username', flat=True)),
            {'agent@example.com', 'head@example.com', 'acc@example.com', 'ctl@example.com'},
        )
        self.assertEqual(sum(1 for message in mail.outbox if 'agent@example.com' in message.to), 1)

    def test_nothing_owed_nothing_sent(self):
        self.submit(self.ticket())
        self.assertEqual(remind_unpaid_balances(), 0)


class BalanceTests(PartPaymentTestBase):
    def test_mixed_currencies_are_kept_in_naira(self):
        created = self.approved(self.part_paid(
            pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='90',
            payment_currency='USD', payment_rate='1500', paid='60',
        ))
        service_request = ServiceRequest.objects.get(pk=created['id'])
        RequestPayment.objects.create(
            request=service_request, amount=Decimal('30000'), evidence_key='k', evidence_name='n',
            evidence_type='application/pdf', evidence_size=1, recorded_by=self.agent,
        )
        status, due, currency = payments.balance(service_request)
        self.assertEqual((status, due, currency), ('partially_paid', Decimal('30000.00'), 'NGN'))


class ExportTests(PartPaymentTestBase, ExportTestBase):
    def test_part_payment_columns_and_later_payments_sheet(self):
        reviewed = self.reviewed(self.part_paid())
        self.granted(reviewed['id'])
        self.post(f'{reviewed["id"]}/payments', self.payment(amount='20000'), user=self.agent)
        self.post(f'{reviewed["id"]}/review', user=self.ops_head)
        workbook = self.workbook(self.export(start=str(PAST), end=str(timezone.localdate())))
        row = {item['Reference']: item for item in self.records(workbook['Tickets'])}[reviewed['reference']]
        self.assertEqual(
            (row['Payment status'], row['Why it was part paid'], row['Later payments (NGN)'], row['Balance due'], row['Balance due in']),
            ('Partially paid', 'Balance on arrival', 20000, 29300, 'NGN'),
        )
        later = self.records(workbook['Later payments'])
        self.assertEqual([(item['Reference'], item['Amount (NGN)']) for item in later], [(reviewed['reference'], 20000)])
