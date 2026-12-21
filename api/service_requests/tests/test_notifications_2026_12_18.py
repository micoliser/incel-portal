"""Notifications after the production check (2026-12-18): group mailboxes for
Internal Control, Accounts and Operations; approval emails only to whoever
decides next; urgent comments emailed; the MD backs up the ED."""
import importlib
from datetime import timedelta

from django.apps import apps
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from notifications.models import Notification
from service_requests import services
from service_requests.models import Audience, EmailGroup, ServiceRequest
from service_requests.tests.test_review import ReviewTestBase

GROUPS = {'ic@example.org', 'fin@example.org', 'res@example.org'}


@override_settings(EMAIL_ENABLED=True, SEND_EMAILS_CELERY=False)
class GroupEmailTests(ReviewTestBase):
    def setUp(self):
        super().setUp()
        EmailGroup.objects.create(name='Internal Control', address='ic@example.org', unit=self.tic)
        EmailGroup.objects.create(name='Finance', address='fin@example.org', unit=self.accounts)
        EmailGroup.objects.create(name='Reservations', address='res@example.org', unit=self.operations, every_request=True)
        for service in ('ticket', 'refund'):
            Audience.objects.create(service=service, purpose='notify', kind='unit_members', unit=self.accounts)
        mail.outbox = []

    def sent_to(self):
        return {message.to[0] for message in mail.outbox}

    def run_on_commit(self, call, *args, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return call(*args, **kwargs)

    def test_a_submission_goes_to_the_groups_and_the_people_outside_them(self):
        created = self.run_on_commit(self.submit, self.ticket())
        self.assertEqual(created.status_code, 201, created.data)
        # The line manager and the ED by their own address; IC, Accounts and the
        # head of Operations through their groups; reservations@ once.
        self.assertEqual(self.sent_to(), GROUPS | {'tm@example.com', 'admin@example.com'})
        self.assertEqual(len(mail.outbox), 5)
        # In the portal, each person is still told.
        self.assertTrue({'ctl@example.com', 'acc@example.com', 'head@example.com'} <= self.told('service_request_submitted'))

    def test_the_relationship_manager_and_referrer_are_emailed(self):
        created = self.run_on_commit(self.submit, self.ticket()).data
        ServiceRequest.objects.filter(pk=created['id']).update(
            relationship_manager=self.sales_head, referrer=self.outsider,
        )
        mail.outbox = []
        service_request = ServiceRequest.objects.get(pk=created['id'])
        self.run_on_commit(services.notify, service_request, 'cancelled', actor=self.agent)
        self.assertTrue({'saleshead@example.com', self.outsider.email} <= self.sent_to(), self.sent_to())

    def test_an_approval_turn_is_emailed_only_to_whoever_decides(self):
        over = self.run_on_commit(
            self.submit, self.credit_ticket(pnr='OVER01', selling_price='900000', cost_price='800000'),
        ).data
        # Created: everyone, the first approvers included.
        self.assertIn('saleshead@example.com', self.sent_to())
        mail.outbox = []
        # The head of Operations sends it for approval: the first approvers' turn only (2026-12-18).
        self.run_on_commit(self.post, f'{over["id"]}/approve', user=self.ops_head)
        self.assertNotIn('admin@example.com', self.sent_to())
        self.assertIn('saleshead@example.com', self.sent_to())
        mail.outbox = []
        response = self.run_on_commit(self.post, f'{over["id"]}/approve', user=self.sales_head)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.sent_to(), {'admin@example.com'})  # the ED's turn; not reservations@
        # The submitter is still told in the portal.
        self.assertIn('agent@example.com', self.told('service_request_approval_needed'))

    def test_the_actor_is_never_emailed_at_their_own_address(self):
        over = self.run_on_commit(
            self.submit, self.credit_ticket(pnr='OVER02', selling_price='900000', cost_price='800000'),
        ).data
        self.run_on_commit(self.post, f'{over["id"]}/approve', user=self.ops_head)
        self.run_on_commit(self.post, f'{over["id"]}/approve', user=self.sales_head)
        mail.outbox = []
        self.run_on_commit(self.post, f'{over["id"]}/approve', user=self.ed)
        self.assertNotIn('admin@example.com', self.sent_to())
        self.assertIn('res@example.org', self.sent_to())

    def test_a_comment_is_not_emailed_unless_urgent(self):
        created = self.run_on_commit(self.submit, self.ticket()).data
        mail.outbox = []
        response = self.run_on_commit(self.post, f'{created["id"]}/comments', {'text': 'Seat 4A'}, user=self.ed)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertFalse(response.data['urgent'])
        self.assertEqual(mail.outbox, [])
        # Everyone involved is still told in the portal and by push.
        told = self.told('service_request_commented')
        self.assertTrue({'agent@example.com', 'ctl@example.com', 'head@example.com', 'tm@example.com'} <= told, told)
        self.assertNotIn('admin@example.com', told)

        Notification.objects.all().delete()
        response = self.run_on_commit(
            self.post, f'{created["id"]}/comments', {'text': 'Client called', 'urgent': True}, user=self.ed,
        )
        self.assertTrue(response.data['urgent'])
        # Everyone involved by email, never the commenter's own address.
        self.assertEqual(self.sent_to(), GROUPS | {'tm@example.com'})
        self.assertTrue(mail.outbox[0].subject.startswith('Urgent comment: '))
        told = self.told('service_request_commented')
        self.assertTrue({'agent@example.com', 'ctl@example.com', 'head@example.com', 'tm@example.com'} <= told, told)
        self.assertNotIn('admin@example.com', told)

    def test_unpaid_balances_go_once_to_each_group(self):
        self.run_on_commit(self.submit, self.ticket(amount_paid='100000', part_payment_reason='Pays Friday'))
        # Overdue (2026-12-18): past the day the client said it would pay.
        ServiceRequest.objects.update(status='submitted', pay_by=timezone.localdate() - timedelta(days=1))
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)
        mail.outbox = []
        services.remind_unpaid_balances()
        self.assertEqual(sorted(message.to[0] for message in mail.outbox), sorted(GROUPS))

    def test_an_inactive_group_is_not_used(self):
        EmailGroup.objects.filter(address='ic@example.org').update(is_active=False)
        self.run_on_commit(self.submit, self.ticket())
        self.assertIn('ctl@example.com', self.sent_to())
        self.assertNotIn('ic@example.org', self.sent_to())


class MigrationTests(ReviewTestBase):
    def test_the_md_gets_every_audience_of_the_ed(self):
        migration = importlib.import_module('service_requests.migrations.0031_group_emails_and_md')
        migration.forwards(apps, None)
        for purpose in ('notify', 'final_approval'):
            self.assertTrue(Audience.objects.filter(service='visa', purpose=purpose, role=self.role_md).exists())
        # The MD can now give a final approval.
        from service_requests import access

        self.assertTrue(access.can_approve(self.md_user, 'final', 'ticket'))
        # Run twice, nothing doubles.
        count = Audience.objects.count()
        migration.forwards(apps, None)
        self.assertEqual(Audience.objects.count(), count)
