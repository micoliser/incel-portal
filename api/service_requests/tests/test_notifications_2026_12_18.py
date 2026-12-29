"""Notifications: group mailboxes for Internal Control and Accounts
(2026-12-18); who is emailed of what (2026-12-22); the MD backs up the ED."""
import importlib
from datetime import timedelta

from django.apps import apps
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from service_requests import services
from service_requests.models import Audience, EmailGroup, ServiceRequest
from service_requests.tests.test_review import ReviewTestBase

GROUPS = {'ic@example.org', 'fin@example.org'}


@override_settings(EMAIL_ENABLED=True, SEND_EMAILS_CELERY=False)
class EmailTests(ReviewTestBase):
    """Emails since 2026-12-22 (the ED): a request's creation and end go to
    everyone involved, anything else only to whoever acts next, the main ones
    of the stage (not backups), at their own address unless their unit has a
    shared one (Internal Control and Accounts)."""

    def setUp(self):
        super().setUp()
        EmailGroup.objects.create(name='Internal Control', address='ic@example.org', unit=self.tic)
        EmailGroup.objects.create(name='Finance', address='fin@example.org', unit=self.accounts)
        for service in ('ticket', 'refund'):
            Audience.objects.create(service=service, purpose='notify', kind='unit_members', unit=self.accounts)
        mail.outbox = []

    def main(self, purpose, **target):
        Audience.objects.filter(purpose=purpose, **target).update(is_main=True)

    def mark_main(self):
        self.main('review', unit=self.operations)
        self.main('first_approval', department=self.tourism)
        self.main('final_approval', role=self.role_ed)

    def sent_to(self):
        return {message.to[0] for message in mail.outbox}

    def run_on_commit(self, call, *args, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return call(*args, **kwargs)

    def over_limit(self, pnr='OVER01', user=None):
        response = self.run_on_commit(
            self.submit, self.credit_ticket(pnr=pnr, selling_price='900000', cost_price='800000'), user=user,
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def step(self, path, user, data=None):
        mail.outbox = []
        response = self.run_on_commit(self.post, path, data, user=user)
        self.assertEqual(response.status_code, 200, response.data)
        return self.sent_to()

    def test_a_submission_goes_to_everyone_involved(self):
        created = self.run_on_commit(self.submit, self.ticket())
        self.assertEqual(created.status_code, 201, created.data)
        # The head of Operations by their own address; IC and Accounts through their groups.
        self.assertEqual(self.sent_to(), GROUPS | {'head@example.com', 'tm@example.com', 'admin@example.com'})
        self.assertEqual(len(mail.outbox), 5)
        self.assertTrue({'ctl@example.com', 'acc@example.com', 'head@example.com'} <= self.told('service_request_submitted'))

    def test_an_approval_goes_turn_by_turn_to_the_main_people_then_to_everyone(self):
        self.mark_main()
        over = self.over_limit()
        self.assertEqual(self.sent_to(), {'head@example.com'})  # only the review's turn
        # Everyone is still told in the portal.
        self.assertTrue({'ctl@example.com', 'tm@example.com', 'saleshead@example.com'} <= self.told('service_request_review_needed'))
        self.assertEqual(self.step(f'{over["id"]}/approve', self.ops_head), {'tm@example.com'})
        self.assertEqual(self.step(f'{over["id"]}/approve', self.manager), {'admin@example.com'})
        done = self.step(f'{over["id"]}/approve', self.ed)
        self.assertTrue(GROUPS | {'agent@example.com', 'head@example.com', 'tm@example.com'} <= done, done)
        self.assertNotIn('admin@example.com', done)  # the actor
        self.assertEqual(len(mail.outbox), len(done))  # one email each

    def test_a_backup_can_still_act_and_the_turn_goes_on(self):
        self.mark_main()
        over = self.over_limit(pnr='OVER02')
        # The head of Sales is not a main first approver: not emailed, but can approve.
        self.step(f'{over["id"]}/approve', self.ops_head)
        self.assertEqual(self.step(f'{over["id"]}/approve', self.sales_head), {'admin@example.com'})

    def test_with_nobody_main_everyone_who_can_act_is_emailed(self):
        over = self.over_limit(pnr='OVER03')
        self.assertEqual(self.sent_to(), {'head@example.com'})
        # The head of Operations reviewed it, so cannot give the first approval: not emailed.
        self.assertEqual(self.step(f'{over["id"]}/approve', self.ops_head), {'saleshead@example.com', 'tm@example.com'})

    def test_the_reviewers_backup_is_emailed_only_when_the_head_cannot_act(self):
        from service_requests.models import SupervisorBackup

        self.mark_main()
        SupervisorBackup.objects.create(unit=self.operations, person=self.agent2)
        self.over_limit(pnr='OVER04')
        self.assertEqual(self.sent_to(), {'head@example.com'})
        mail.outbox = []
        self.over_limit(pnr='OVER05', user=self.ops_head)  # the head's own: the backup reviews it
        self.assertEqual(self.sent_to(), {'agent2@example.com'})

    def test_a_rejection_goes_to_whoever_acted_before(self):
        self.mark_main()
        over = self.over_limit(pnr='OVER06')
        self.step(f'{over["id"]}/approve', self.ops_head)
        rejected = self.step(f'{over["id"]}/reject', self.manager, {'reason': 'Client owes too much'})
        self.assertEqual(rejected, {'agent@example.com', 'head@example.com'})

    def test_the_relationship_manager_and_referrer_are_emailed_when_it_ends(self):
        created = self.run_on_commit(self.submit, self.ticket()).data
        ServiceRequest.objects.filter(pk=created['id']).update(
            relationship_manager=self.sales_head, referrer=self.outsider,
        )
        mail.outbox = []
        service_request = ServiceRequest.objects.get(pk=created['id'])
        self.run_on_commit(services.notify, service_request, 'cancelled', actor=self.agent)
        self.assertTrue({'saleshead@example.com', self.outsider.email} <= self.sent_to(), self.sent_to())

    def test_accounts_action_on_a_payment_goes_to_everyone(self):
        created = self.run_on_commit(self.submit, self.ticket()).data
        mail.outbox = []
        service_request = ServiceRequest.objects.get(pk=created['id'])
        self.run_on_commit(services.notify, service_request, 'payment_confirmed', actor=self.accountant, note='N1')
        self.assertTrue({'agent@example.com', 'head@example.com', 'tm@example.com', 'ic@example.org'} <= self.sent_to())

    def test_an_edit_granted_goes_to_the_submitter_only(self):
        created = self.run_on_commit(self.submit, self.ticket()).data
        mail.outbox = []
        service_request = ServiceRequest.objects.get(pk=created['id'])
        self.run_on_commit(services.notify, service_request, 'edit_granted', actor=self.ops_head)
        self.assertEqual(self.sent_to(), {'agent@example.com'})

    def test_an_urgent_comment_goes_to_whoever_acted(self):
        created = self.run_on_commit(self.submit, self.ticket()).data
        mail.outbox = []
        response = self.run_on_commit(self.post, f'{created["id"]}/comments', {'text': 'Seat 4A'}, user=self.ed)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(mail.outbox, [])
        told = self.told('service_request_commented')
        self.assertTrue({'agent@example.com', 'ctl@example.com', 'head@example.com', 'tm@example.com'} <= told, told)

        response = self.run_on_commit(
            self.post, f'{created["id"]}/comments', {'text': 'Client called', 'urgent': True}, user=self.ed,
        )
        self.assertTrue(response.data['urgent'])
        self.assertEqual(self.sent_to(), {'agent@example.com'})  # only the submitter has acted on it
        self.assertTrue(mail.outbox[0].subject.startswith('Urgent comment: '))

    def test_unpaid_balances_go_to_the_submitter_and_head_and_once_to_each_group(self):
        self.run_on_commit(self.submit, self.ticket(amount_paid='100000', part_payment_reason='Pays Friday'))
        ServiceRequest.objects.update(status='submitted', pay_by=timezone.localdate() - timedelta(days=1))
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)
        mail.outbox = []
        services.remind_unpaid_balances()
        self.assertEqual(
            sorted(message.to[0] for message in mail.outbox), sorted(GROUPS | {'agent@example.com', 'head@example.com'}),
        )

    def test_the_review_reminder_goes_to_the_main_reviewer_only(self):
        from service_requests import review
        from service_requests.models import SupervisorBackup

        self.main('review', unit=self.operations)
        SupervisorBackup.objects.create(unit=self.operations, person=self.agent2)
        self.run_on_commit(self.submit, self.ticket())
        mail.outbox = []
        review.remind_reviewers()
        self.assertEqual(self.sent_to(), {'head@example.com'})
        self.assertTrue({'head@example.com', 'agent2@example.com'} <= self.told('service_request_review_reminder'))

    def test_an_inactive_group_is_not_used(self):
        EmailGroup.objects.filter(address='ic@example.org').update(is_active=False)
        self.run_on_commit(self.submit, self.ticket())
        self.assertIn('ctl@example.com', self.sent_to())
        self.assertNotIn('ic@example.org', self.sent_to())

    def test_a_superuser_ticks_the_main_ones(self):
        root = self.person('root', self.trading)
        root.is_superuser = True
        root.save()
        self.as_user(root)
        row = Audience.objects.get(service='ticket', purpose='first_approval', department=self.tourism)
        path = f'/api/v1/service-requests/setup/groups/{row.pk}'
        response = self.client.patch(path, {'is_main': True, 'every_service': True}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            Audience.objects.filter(purpose='first_approval', department=self.tourism, is_main=True).count(), 5,
        )
        stage = next(
            stage for service in response.data['services'] if service['service'] == 'ticket'
            for stage in service['stages'] if stage['purpose'] == 'first_approval'
        )
        self.assertTrue(stage['can_mark_main'])
        self.assertTrue(next(group for group in stage['groups'] if group['id'] == str(row.pk))['is_main'])
        self.assertEqual(self.client.patch(path, {'is_main': 'yes'}, format='json').status_code, 400)
        submit = Audience.objects.get(service='ticket', purpose='submit')
        self.assertEqual(
            self.client.patch(f'/api/v1/service-requests/setup/groups/{submit.pk}', {'is_main': True}, format='json').status_code,
            409,
        )
        self.as_user(self.agent)
        self.assertEqual(self.client.patch(path, {'is_main': False}, format='json').status_code, 403)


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
