"""Stage D of the team review of 2026-12-07: comments, same-day void, and the
overpayment label."""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from applications.models import AuditLog
from notifications.models import Notification
from service_requests.models import RequestEvent, ServiceRequest
from service_requests.tests.test_export import ExportTestBase
from service_requests.tests.test_review import ReviewTestBase

TODAY = timezone.localdate()


class VoidTests(ReviewTestBase):
    def void(self, request_id, user=None, reason='Airline voided the ticket'):
        return self.post(f'{request_id}/void', {'reason': reason}, user=user or self.agent)

    def test_the_submitter_voids_on_the_day_even_after_review(self):
        created = self.submit(self.credit_ticket()).data
        self.post(f'{created["id"]}/review', user=self.ops_head)
        detail = self.get(created['id'], self.agent)
        self.assertTrue(detail['allowed']['void'])
        self.assertFalse(detail['allowed']['cancel'])  # reviewed: cancel is over, void is not
        response = self.void(created['id'])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['status'], response.data['closed_reason']), ('voided', 'Airline voided the ticket'))
        # The credit goes back, the PNR is free again, and it leaves the day's review.
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('200000.00'))
        self.assertEqual(self.submit(self.ticket(evidence=self.evidence(key='other.pdf'))).status_code, 201)
        self.as_user(self.ops_head)
        listed = self.client.get(BASE_LIST, {'review_day': str(TODAY)}).data['results']
        self.assertNotIn(created['id'], [str(row['id']) for row in listed])
        self.assertTrue(RequestEvent.objects.filter(request_id=created['id'], action='voided').exists())
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_VOIDED').exists())
        # Everyone told of it, and the reviewer, hear it was voided.
        self.assertIn('head@example.com', self.told('service_request_voided'))
        self.assertIn('ctl@example.com', self.told('service_request_voided'))

    def test_only_the_submitter_and_only_the_same_day(self):
        created = self.submit(self.ticket()).data
        for user in (self.agent2, self.ops_head, self.ed):
            self.assertFalse(self.get(created['id'], user)['allowed']['void'])
            self.assertEqual(self.void(created['id'], user).status_code, 403, user)
        # Submitted yesterday: no void (a refund is the way back).
        yesterday = timezone.now() - timedelta(days=1)
        ServiceRequest.objects.filter(pk=created['id']).update(created_at=yesterday)
        self.assertFalse(self.get(created['id'], self.agent)['allowed']['void'])
        response = self.void(created['id'])
        self.assertEqual(response.status_code, 409)
        self.assertIn('refund', str(response.data))

    def test_a_reason_is_needed_and_pending_requests_are_cancelled_not_voided(self):
        created = self.submit(self.ticket()).data
        self.assertEqual(self.void(created['id'], reason='').status_code, 400)
        pending = self.submit(self.credit_ticket(selling_price='900000', cost_price='800000', pnr='PEND01')).data
        self.assertEqual(pending['status'], 'pending_approval')
        self.assertFalse(pending['allowed']['void'])
        self.assertEqual(self.void(pending['id']).status_code, 409)

    def test_a_voided_request_can_be_copied(self):
        created = self.submit(self.ticket()).data
        self.void(created['id'])
        self.assertTrue(self.get(created['id'], self.agent)['allowed']['copy'])
        response = self.submit(self.ticket(created_from=created['id']))
        self.assertEqual(response.status_code, 201, response.data)


BASE_LIST = '/api/v1/service-requests'


class CommentTests(ReviewTestBase):
    def comment(self, request_id, text, user):
        self.as_user(user)
        return self.client.post(f'{BASE_LIST}/{request_id}/comments', {'text': text}, format='json')

    def test_anyone_who_can_see_it_comments_and_it_shows_in_the_history(self):
        created = self.submit(self.ticket()).data
        response = self.comment(created['id'], '  Client paid by two transfers.  ', self.controller)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data['action'], response.data['note']), ('commented', 'Client paid by two transfers.'))
        self.as_user(self.agent)
        history = self.client.get(f'{BASE_LIST}/{created["id"]}/history').data['results']
        self.assertEqual(history[0]['action'], 'commented')
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUEST_COMMENTED').exists())
        # Someone who cannot see it cannot comment on it.
        self.assertEqual(self.comment(created['id'], 'Hello', self.outsider).status_code, 403)
        self.assertEqual(self.comment(created['id'], '', self.agent).status_code, 400)
        self.assertEqual(self.comment(created['id'], 'x' * 2001, self.agent).status_code, 400)

    def test_the_submitter_and_earlier_commenters_are_told_in_app(self):
        created = self.submit(self.ticket()).data
        self.comment(created['id'], 'First note', self.controller)
        self.assertEqual(self.told('service_request_commented'), {'agent@example.com'})
        Notification.objects.all().delete()
        self.comment(created['id'], 'Second note', self.ops_head)
        self.assertEqual(self.told('service_request_commented'), {'agent@example.com', 'ctl@example.com'})
        Notification.objects.all().delete()
        self.comment(created['id'], 'Thanks', self.agent)  # the author is not told of their own
        self.assertEqual(self.told('service_request_commented'), {'ctl@example.com', 'head@example.com'})

    def test_comments_on_a_closed_day(self):
        created = self.submit(self.ticket()).data
        self.post(f'{created["id"]}/review', user=self.ops_head)
        self.move_to(created['id'], TODAY - timedelta(days=2))
        response = self.post(f'review-days/{TODAY - timedelta(days=2)}/close', user=self.accountant)
        self.assertEqual(response.status_code, 200, response.data)
        # Tourism Accounts sees reviewed transactions, and can comment on them after the close.
        self.assertEqual(self.comment(created['id'], 'Matched to the bank statement.', self.accountant).status_code, 201)


class ExcessTests(ReviewTestBase):
    def test_cash_above_the_selling_price_is_labelled(self):
        created = self.submit(self.ticket(amount_paid='150000')).data
        self.assertEqual(created['excess_received'], {'amount': '700.00', 'currency': 'NGN'})
        exact = self.submit(self.ticket(pnr='EXACT1', evidence=self.evidence(key='e.pdf'))).data
        self.assertIsNone(exact['excess_received'])
        credit = self.submit(self.credit_ticket(pnr='CRED01')).data
        self.assertIsNone(credit['excess_received'])

    def test_in_the_pricing_currency_when_paid_in_it(self):
        created = self.submit(self.ticket(
            pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='90',
            payment_currency='USD', payment_rate='1500', amount_paid='120',
        )).data
        self.assertEqual(created['excess_received'], {'amount': '20.00', 'currency': 'USD'})
        # Paid in Naira for a USD price: the excess is in Naira.
        other = self.submit(self.ticket(
            pnr='NAIRA1', evidence=self.evidence(key='n.pdf'),
            pricing_currency='USD', pricing_rate='1500', selling_price='100', cost_price='90', amount_paid='151000',
        )).data
        self.assertEqual(other['excess_received'], {'amount': '1000.00', 'currency': 'NGN'})


class ExportTests(ExportTestBase):
    def test_voided_on_their_own_sheet_and_the_excess_column(self):
        kept = self.reviewed(self.ticket(amount_paid='150000'))
        gone = self.reviewed(self.ticket(pnr='VOID01', evidence=self.evidence(key='v.pdf')))
        self.post(f'{gone["id"]}/void', {'reason': 'Same-day void'}, user=self.agent)
        workbook = self.workbook(self.export(start=str(TODAY)))
        rows = self.records(workbook['Transactions'])
        self.assertEqual([row['Reference'] for row in rows], [kept['reference']])
        self.assertEqual((rows[0]['Excess received'], rows[0]['Excess received in']), (700, 'NGN'))
        voided = self.records(workbook['Voided'])
        self.assertEqual([(row['Reference'], row['Why it was voided']) for row in voided], [(gone['reference'], 'Same-day void')])
        self.assertEqual(voided[0]['Status'], 'Voided')
        summary = {row[0]: row[1] for row in workbook['Summary'].iter_rows(values_only=True) if row and row[0]}
        self.assertEqual(summary['Voided the day they were submitted (own sheet, not in totals)'], 1)
