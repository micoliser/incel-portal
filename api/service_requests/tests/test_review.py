"""The daily review (team review of 2026-12-07): review marks, changes asked
for and resubmitted, the lock, closing days, who sees what and who is told."""

from datetime import timedelta
from decimal import Decimal

from django.core.management import call_command
from django.utils import timezone

from applications.models import AuditLog
from clients.models import CreditClient
from notifications.models import Notification
from service_requests import review
from service_requests.models import Audience, RequestEvent, ReviewDay, ServiceRequest
from service_requests.tests import test_api
from service_requests.tests.test_api import BASE, RequestTestBase

PAST = timezone.localdate() - timedelta(days=2)


class ReviewTestBase(RequestTestBase):
    # The package helpers, borrowed without importing the class (it would run twice).
    flight = test_api.TravelPackageTests.flight
    hotel = test_api.TravelPackageTests.hotel
    package = test_api.TravelPackageTests.package
    def post(self, path, data=None, user=None):
        if user:
            self.as_user(user)
        return self.client.post(f'{BASE}/{path}', data or {}, format='json')

    def get(self, request_id, user=None):
        if user:
            self.as_user(user)
        return self.client.get(f'{BASE}/{request_id}').data

    def move_to(self, request_id, day):
        ServiceRequest.objects.filter(pk=request_id).update(review_day=day)

    def told(self, notification_type):
        return set(
            Notification.objects.filter(notification_type=notification_type).values_list('recipient__username', flat=True)
        )


class ReviewMarkTests(ReviewTestBase):
    def test_a_transaction_awaits_review_and_the_reviewer_reviews_it(self):
        created = self.submit(self.ticket()).data
        self.assertEqual((created['review_status'], created['review_day']), ('awaiting', str(timezone.localdate())))
        self.assertTrue(created['allowed']['cancel'])
        # Only the reviewer (the head of Operations) reviews.
        for user in (self.agent, self.manager, self.ed, self.accountant):
            self.assertFalse(self.get(created['id'], user)['allowed']['review'], user)
            self.assertEqual(self.post(f'{created["id"]}/review').status_code, 403, user)
        detail = self.get(created['id'], self.ops_head)
        self.assertTrue(detail['allowed']['review'])
        response = self.post(f'{created["id"]}/review')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['review_status'], 'reviewed')
        self.assertEqual(response.data['reviewed_by']['id'], self.ops_head.id)
        self.assertEqual(self.post(f'{created["id"]}/review').status_code, 409)  # already reviewed

        # Reviewed: locked against the submitter.
        detail = self.get(created['id'], self.agent)
        self.assertFalse(detail['allowed']['cancel'])
        response = self.post(f'{created["id"]}/cancel', {'reason': 'x'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('reviewed', str(response.data))

    def test_the_reviewer_reviews_their_own_requests_too(self):
        created = self.submit(self.ticket(evidence=self.evidence(self.ops_head)), user=self.ops_head).data
        self.assertEqual(self.post(f'{created["id"]}/review', user=self.ops_head).status_code, 200)

    def test_requests_waiting_for_approval_join_the_day_they_are_approved(self):
        created = self.submit(self.credit_ticket(selling_price='900000', cost_price='800000')).data
        self.assertEqual((created['review_status'], created['review_day']), ('', None))
        self.assertEqual(self.post(f'{created["id"]}/review', user=self.ops_head).status_code, 409)
        self.post(f'{created["id"]}/approve', user=self.manager)
        response = self.post(f'{created["id"]}/approve', user=self.ed)
        self.assertEqual((response.data['review_status'], response.data['review_day']), ('awaiting', str(timezone.localdate())))

    def test_list_filters(self):
        first = self.submit(self.ticket()).data
        self.submit(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf')))
        self.post(f'{first["id"]}/review', user=self.ops_head)
        self.assertEqual(self.client.get(BASE, {'review_status': 'reviewed'}).data['count'], 1)
        self.assertEqual(self.client.get(BASE, {'review_status': 'awaiting'}).data['count'], 1)
        self.assertEqual(self.client.get(BASE, {'review_day': str(timezone.localdate())}).data['count'], 2)
        self.assertEqual(self.client.get(BASE, {'review_day': str(PAST)}).data['count'], 0)
        self.assertEqual(self.client.get(BASE, {'review_status': 'nope'}).status_code, 400)
        # A cancelled request is not one of the day's transactions.
        third = self.submit(self.ticket(pnr='ZZ12345', evidence=self.evidence(key='c.pdf')), user=self.agent).data
        self.post(f'{third["id"]}/cancel', {'reason': 'wrong client'})
        self.as_user(self.ops_head)
        self.assertEqual(self.client.get(BASE, {'review_day': str(timezone.localdate())}).data['count'], 2)


class ChangeRequestTests(ReviewTestBase):
    def test_asking_for_changes_and_resubmitting(self):
        created = self.submit(self.ticket()).data
        self.as_user(self.ops_head)
        self.assertEqual(self.post(f'{created["id"]}/request-change', {}).status_code, 400)  # a reason is required
        response = self.post(f'{created["id"]}/request-change', {'reason': 'The fare is wrong'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['review_status'], response.data['review_note']), ('changes_requested', 'The fare is wrong'))
        self.assertEqual(self.told('service_request_changes_requested'), {'agent@example.com'})
        self.assertEqual(self.post(f'{created["id"]}/request-change', {'reason': 'again'}).status_code, 409)

        # Only the submitter changes it.
        changed = self.ticket(selling_price='150000', amount_paid='150000', evidence=created['evidence'])
        self.assertEqual(self.post(f'{created["id"]}/resubmit', changed, user=self.agent2).status_code, 403)
        detail = self.get(created['id'], self.agent)
        self.assertTrue(detail['allowed']['resubmit'])
        self.assertTrue(detail['allowed']['cancel'])  # not reviewed: the submitter may still cancel
        # check_only checks without saving; the rules are the form's own.
        self.assertEqual(self.post(f'{created["id"]}/resubmit', {**changed, 'check_only': True}).data, {'ok': True})
        bad = self.post(f'{created["id"]}/resubmit', {**changed, 'selling_price': '1'})
        self.assertEqual(bad.status_code, 400)

        response = self.post(f'{created["id"]}/resubmit', changed)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['review_status'], response.data['review_note']), ('awaiting', ''))
        self.assertEqual(response.data['ticket']['pnr'], 'AB3ZKB')  # its own PNR is not "taken"
        self.assertIn('₦150,000', response.data['title'])
        event = RequestEvent.objects.filter(request_id=created['id'], action='resubmitted').get()
        self.assertIn(['Selling price', '149,300.00', '150,000.00'], event.changes)
        self.assertIn(['Revenue', '3,000.00', '3,700.00'], event.changes)
        self.assertNotIn('Airline', [row[0] for row in event.changes])
        self.assertEqual(self.told('service_request_resubmitted'), {'head@example.com'})
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_RESUBMITTED').exists())
        # Only once per request for changes.
        self.assertEqual(self.post(f'{created["id"]}/resubmit', changed).status_code, 409)

    def test_service_cash_or_credit_and_client_cannot_change(self):
        created = self.submit(self.credit_ticket()).data
        self.post(f'{created["id"]}/request-change', {'reason': 'Check it'}, user=self.ops_head)
        self.as_user(self.agent)
        response = self.post(f'{created["id"]}/resubmit', self.ticket())
        self.assertIn('payment_type', str(response.data))
        response = self.post(f'{created["id"]}/resubmit', self.credit_ticket(client=self.client_usd, pricing_rate='1500', selling_price='100', cost_price='98'))
        self.assertIn('client_id', str(response.data))

    def test_a_changed_credit_amount_moves_the_utilization(self):
        created = self.submit(self.credit_ticket(selling_price='100000', cost_price='90000')).data
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('300000.00'))
        self.post(f'{created["id"]}/request-change', {'reason': 'Amount'}, user=self.ops_head)
        response = self.post(f'{created["id"]}/resubmit', self.credit_ticket(selling_price='150000', cost_price='90000'), user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('350000.00'))  # 100,000 back, 150,000 charged
        self.assertEqual(response.data['credit']['requested_amount'], '150000.00')
        self.assertEqual(self.client_ngn.changes.filter(source='request').count(), 3)

    def test_a_changed_amount_over_the_limit_needs_the_approvals_again(self):
        created = self.submit(self.credit_ticket(selling_price='100000', cost_price='90000')).data
        self.move_to(created['id'], PAST)
        self.post(f'{created["id"]}/request-change', {'reason': 'Amount'}, user=self.ops_head)
        response = self.post(f'{created["id"]}/resubmit', self.credit_ticket(selling_price='900000', cost_price='800000'), user=self.agent)
        self.assertEqual(response.data['status'], 'pending_approval')
        self.assertEqual(response.data['review_status'], '')
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('200000.00'))  # old given back, new not yet charged
        self.assertIn('saleshead@example.com', self.told('service_request_approval_needed'))
        # The day cannot close while it waits.
        self.assertEqual(self.post(f'review-days/{PAST}/close', user=self.accountant).status_code, 409)
        self.post(f'{created["id"]}/approve', user=self.manager)
        response = self.post(f'{created["id"]}/approve', user=self.ed)
        self.assertEqual((response.data['review_status'], response.data['review_day']), ('awaiting', str(PAST)))
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('1100000.00'))

    def test_a_package_keeps_its_own_pnrs(self):
        package = self.package()
        created = self.post('travel-packages', package, user=self.agent).data
        self.post(f'{created["id"]}/request-change', {'reason': 'Hotel name'}, user=self.ops_head)
        package['components'][1]['hotel_name'] = 'Transcorp Hilton'
        package['evidence'] = created['evidence']
        response = self.post(f'{created["id"]}/resubmit', package, user=self.agent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['components'][1]['details']['hotel_name'], 'Transcorp Hilton')
        changes = RequestEvent.objects.get(request_id=created['id'], action='resubmitted').changes
        self.assertEqual([row[0] for row in changes], ['Hotel 2'])

    def test_reopening_a_reviewed_transaction_tells_accounts(self):
        created = self.submit(self.ticket()).data
        self.post(f'{created["id"]}/review', user=self.ops_head)
        response = self.post(f'{created["id"]}/request-change', {'reason': 'Wrong PNR'})
        self.assertEqual(response.data['review_status'], 'changes_requested')
        self.assertIsNotNone(response.data['reviewed_at'])  # kept, so reviewed-only viewers still see it
        self.assertEqual(self.told('service_request_reopened'), {'acc@example.com'})
        self.assertEqual(RequestEvent.objects.filter(request_id=created['id'], action='reopened').count(), 1)


class DayTests(ReviewTestBase):
    def two_in_the_past(self):
        first = self.submit(self.ticket()).data
        second = self.submit(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf'))).data
        for created in (first, second):
            self.move_to(created['id'], PAST)
        return first, second

    def test_days_list_and_review_all(self):
        first, second = self.two_in_the_past()
        self.as_user(self.ops_head)
        days = self.client.get(f'{BASE}/review-days').data['results']
        self.assertEqual(len(days), 1)
        self.assertEqual((days[0]['day'], days[0]['total'], days[0]['awaiting'], days[0]['can_review_all']), (str(PAST), 2, 2, 2))
        self.assertFalse(days[0]['can_close'])
        # The count confirmed must still be right.
        response = self.post(f'review-days/{PAST}/review', {'count': 1})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.post(f'review-days/{PAST}/review', {'count': 2}).data, {'reviewed': 2})
        self.assertEqual(self.get(first['id'])['review_status'], 'reviewed')
        self.assertEqual(self.post(f'review-days/{PAST}/review', {'count': 2}, user=self.agent).status_code, 403)
        self.assertEqual(self.post('review-days/not-a-day/review', {'count': 0}, user=self.ops_head).status_code, 400)
        # Fully reviewed past day: Accounts is told once.
        self.assertEqual(self.told('service_request_day_reviewed'), {'acc@example.com'})
        self.assertFalse(review.tell_accounts_if_reviewed(PAST))

    def test_closing_a_day(self):
        first, second = self.two_in_the_past()
        self.post(f'{first["id"]}/review', user=self.ops_head)
        # Only Tourism Accounts closes, and only a fully reviewed day.
        self.assertEqual(self.post(f'review-days/{PAST}/close', user=self.ops_head).status_code, 403)
        response = self.post(f'review-days/{PAST}/close', user=self.accountant)
        self.assertEqual(response.status_code, 409)
        self.assertIn('1 transaction is not reviewed', str(response.data))
        self.post(f'{second["id"]}/review', user=self.ops_head)
        self.as_user(self.accountant)
        days = self.client.get(f'{BASE}/review-days').data['results']
        self.assertTrue(days[0]['can_close'])
        response = self.post(f'review-days/{PAST}/close')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['closed_by']['id'], self.accountant.id)
        self.assertEqual(self.post(f'review-days/{PAST}/close').status_code, 409)
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUESTS_DAY_CLOSED').exists())

        # Closed: nothing can change any more.
        detail = self.get(first['id'], self.ops_head)
        self.assertTrue(detail['day_closed'])
        self.assertFalse(detail['allowed']['request_change'])
        self.assertEqual(self.post(f'{first["id"]}/request-change', {'reason': 'x'}).status_code, 409)
        self.assertEqual(self.post(f'{first["id"]}/cancel', {'reason': 'x'}, user=self.agent).status_code, 409)

    def test_today_cannot_be_closed(self):
        created = self.submit(self.ticket()).data
        self.post(f'{created["id"]}/review', user=self.ops_head)
        response = self.post(f'review-days/{timezone.localdate()}/close', user=self.accountant)
        self.assertEqual(response.status_code, 400)
        self.assertIn('once it is over', str(response.data))
        # And Accounts is not told about a day still under way.
        self.assertEqual(self.told('service_request_day_reviewed'), set())

    def test_cancelled_and_rejected_requests_leave_the_day(self):
        first, second = self.two_in_the_past()
        self.post(f'{first["id"]}/review', user=self.ops_head)
        self.post(f'{second["id"]}/cancel', {'reason': 'Duplicate'}, user=self.agent)
        self.as_user(self.accountant)
        self.assertEqual(self.client.get(f'{BASE}/review-days').data['results'][0]['total'], 1)
        self.assertEqual(self.post(f'review-days/{PAST}/close').status_code, 200)

    def test_a_closed_day_frees_the_clients_currency(self):
        created = self.submit(self.credit_ticket()).data
        self.assertTrue(self.client_ngn.currency_change_problem(sets_utilization=True))
        self.move_to(created['id'], PAST)
        self.post(f'{created["id"]}/review', user=self.ops_head)
        self.post(f'review-days/{PAST}/close', user=self.accountant)
        self.assertEqual(self.client_ngn.currency_change_problem(sets_utilization=True), '')


class ReviewedOnlyViewTests(ReviewTestBase):
    def setUp(self):
        super().setUp()
        # As in production: Tourism Accounts sees reviewed transactions only.
        Audience.objects.filter(purpose='view', unit=self.accounts).update(purpose='view_reviewed')

    def test_accounts_see_only_reviewed_transactions(self):
        first = self.submit(self.ticket()).data
        self.submit(self.ticket(pnr='XY12345', evidence=self.evidence(key='b.pdf')))
        self.as_user(self.accountant)
        self.assertEqual(self.client.get(BASE).data['count'], 0)
        self.assertEqual(self.client.get(f'{BASE}/{first["id"]}').status_code, 404)
        self.post(f'{first["id"]}/review', user=self.ops_head)
        self.as_user(self.accountant)
        self.assertEqual(self.client.get(BASE).data['count'], 1)
        # Reopened: still visible, so Accounts can follow what they were told about.
        self.post(f'{first["id"]}/request-change', {'reason': 'x'}, user=self.ops_head)
        self.as_user(self.accountant)
        self.assertEqual(self.client.get(BASE).data['count'], 1)
        me = self.client.get('/api/v1/me').data
        self.assertEqual((me['can_see_review'], me['can_review_requests'], me['can_close_days']), (True, False, True))

    def test_review_page_access(self):
        for user in (self.ops_head, self.accountant, self.ed):
            self.as_user(user)
            self.assertEqual(self.client.get(f'{BASE}/review-days').status_code, 200, user)
        for user in (self.agent, self.manager):
            self.as_user(user)
            self.assertEqual(self.client.get(f'{BASE}/review-days').status_code, 403, user)


class ReminderTests(ReviewTestBase):
    def test_reminder_and_nightly_notice(self):
        self.assertEqual(review.remind_reviewers(), 0)
        created = self.submit(self.ticket()).data
        self.move_to(created['id'], PAST)
        self.assertEqual(review.remind_reviewers(), 1)
        self.assertEqual(self.told('service_request_review_reminder'), {'head@example.com'})
        # Reviewed during a day still under way would wait for the nightly check.
        ServiceRequest.objects.filter(pk=created['id']).update(review_status='reviewed')
        self.assertEqual(review.tell_accounts_of_reviewed_days(), 1)
        self.assertEqual(review.tell_accounts_of_reviewed_days(), 0)
        self.assertTrue(ReviewDay.objects.get(day=PAST).reviewed_notice_at)

    def test_the_setup_check_requires_a_reviewer_and_a_closer(self):
        Audience.objects.filter(purpose='review').delete()
        with self.assertRaises(Exception) as raised:
            call_command('check_service_requests_setup', stdout=open('/dev/null', 'w'))
        self.assertIn('problem', str(raised.exception))


class CreditClientCurrencyTests(ReviewTestBase):
    def test_import_notice_counts_only_requests_that_can_still_move(self):
        self.submit(self.credit_ticket())
        self.assertEqual(CreditClient.objects.get(pk=self.client_ngn.pk).service_requests.filter(ServiceRequest.still_open()).count(), 1)


class DataMigrationTests(ReviewTestBase):
    def test_existing_requests_become_reviewed_and_accounts_see_reviewed_only(self):
        import importlib

        from django.apps import apps

        migration = importlib.import_module('service_requests.migrations.0011_daily_review_data')
        done = self.submit(self.ticket()).data
        approved = self.submit(self.credit_ticket(pnr='APPR01', selling_price='900000', cost_price='800000')).data
        pending = self.submit(self.credit_ticket(pnr='PEND01', selling_price='900000', cost_price='800000')).data
        self.post(f'{approved["id"]}/approve', user=self.manager)
        self.post(f'{approved["id"]}/approve', user=self.ed)
        # As before the change: completed, and no review fields.
        ServiceRequest.objects.filter(pk=done['id']).update(status='completed')
        ServiceRequest.objects.update(review_status='', review_day=None)
        Audience.objects.filter(purpose__in=['review', 'close_day']).delete()
        self.trading.code = 'TRADING'
        self.trading.save()
        self.accounts.code = 'tourism-accounts'
        self.accounts.save()

        migration.forwards(apps, None)

        rows = {str(row.pk): row for row in ServiceRequest.objects.all()}
        self.assertEqual((rows[done['id']].status, rows[done['id']].review_status), ('submitted', 'reviewed'))
        self.assertEqual(rows[approved['id']].review_status, 'reviewed')
        self.assertEqual(rows[approved['id']].review_day, timezone.localdate())
        self.assertEqual((rows[pending['id']].review_status, rows[pending['id']].review_day), ('', None))
        self.assertEqual(Audience.objects.filter(purpose='review', unit=self.operations).count(), 5)
        self.assertEqual(Audience.objects.filter(purpose='close_day', unit=self.accounts).count(), 5)
        self.assertFalse(Audience.objects.filter(purpose='view', unit=self.accounts).exists())
        self.assertTrue(Audience.objects.filter(purpose='view_reviewed', unit=self.accounts).exists())
