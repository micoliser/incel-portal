"""Fixes from the independent audit of 2026-12-21 (S-1 to S-9, S-13, S-14)."""

import importlib
from datetime import timedelta

from django.apps import apps
from django.utils import timezone

from clients.permissions import client_rights
from notifications.models import Notification
from organization.models import Unit
from service_requests import payments, services
from service_requests.models import Audience, HeldChange, ServiceRequest, SupervisorBackup
from service_requests.tests.test_api import RequestTestBase, TravelPackageTests
from service_requests.tests.test_payments_confirmed import ConfirmTestBase
from service_requests.tests.test_stage_g import RefundTestBase

TODAY = timezone.localdate()


class PaymentTests(ConfirmTestBase):
    def edit_granted(self, request_id):
        self.assertEqual(self.post(f'{request_id}/request-edit', {'reason': 'Fix it'}, user=self.agent).status_code, 200)
        self.assertEqual(self.post(f'{request_id}/grant-edit', user=self.ops_head).status_code, 200)

    def test_s1_a_payment_edited_since_its_review_is_not_confirmed(self):
        migration = importlib.import_module('service_requests.migrations.0036_confirm_reviewed_payments')
        item = self.paid_and_reviewed()
        self.edit_granted(item['id'])
        changed = self.ticket(selling_price='200000', amount_paid='200000', evidence=self.evidence(key='new.pdf'))
        response = self.post(f'{item["id"]}/resubmit', changed, user=self.agent)
        self.assertEqual((response.status_code, response.data['review_status']), (200, 'awaiting'), response.data)
        migration.forwards(apps, None)
        self.assertEqual(ServiceRequest.objects.get(pk=item['id']).payment_confirmation, '')

    def test_s3_money_not_received_is_overdue_from_the_next_day(self):
        item = self.paid_and_reviewed()
        self.assertIsNone(item['pay_by'])
        response = self.refusing(item)
        self.assertEqual(response.data['pay_by'], str(TODAY))
        # Not also in today's reminder; in the Monday one once it is past.
        self.assertEqual(services.remind_payments_due(), 0)
        ServiceRequest.objects.filter(pk=item['id']).update(pay_by=TODAY - timedelta(days=1))
        self.assertGreater(services.remind_unpaid_balances(), 0)

    def test_s3_a_date_already_given_stays(self):
        later = str(TODAY + timedelta(days=5))
        part = self.approved(self.part_paid(pay_by=later))
        self.assertEqual(self.refusing(part).data['pay_by'], later)

    def test_s3_an_unrelated_edit_keeps_the_date(self):
        item = self.paid_and_reviewed()
        self.refusing(item)
        self.edit_granted(item['id'])
        response = self.post(
            f'{item["id"]}/resubmit', self.ticket(airline='AIR PEACE', evidence=item['evidence']), user=self.agent,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['pay_by'], response.data['payment_status']), (str(TODAY), 'not_paid'))

    def test_s13_no_void_once_a_payment_is_confirmed(self):
        item = self.paid_and_reviewed()
        self.assertTrue(self.get(item['id'], self.agent)['allowed']['void'])
        self.confirming(item)
        self.assertFalse(self.get(item['id'], self.agent)['allowed']['void'])
        response = self.post(f'{item["id"]}/void', {'reason': 'Airline voided it'}, user=self.agent)
        self.assertEqual(response.status_code, 409)
        self.assertIn('refund', response.data['error']['message'])


class HeldChangeTests(ConfirmTestBase):
    def held(self, item, data):
        """An edit granted before its review, held for approval."""
        self.assertEqual(self.post(f'{item["id"]}/request-edit', {'reason': 'Fare'}, user=self.agent).status_code, 200)
        self.assertEqual(self.post(f'{item["id"]}/grant-edit', user=self.ops_head).status_code, 200)
        response = self.post(f'{item["id"]}/resubmit', data, user=self.agent)
        self.assertEqual(response.data['approval_stage'], 'review', response.data)

    def decide(self, item):
        self.send_for_approval(item['id'])
        self.assertEqual(self.post(f'{item["id"]}/approve', user=self.manager).status_code, 200)
        return self.post(f'{item["id"]}/approve', user=self.ed)

    def over_limit(self):
        item = self.submit(self.credit_ticket(selling_price='100000', cost_price='90000')).data
        self.held(item, self.credit_ticket(selling_price='900000', cost_price='800000'))
        return item

    def test_s4_the_edit_is_used_up(self):
        item = self.over_limit()
        response = self.decide(item)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['edit_status'], response.data['selling_price']), ('', '900000.00'))
        self.assertFalse(response.data['edited_after_review'])  # never reviewed before the change
        self.assertFalse(self.get(item['id'], self.agent)['allowed']['resubmit'])

    def test_s4_accounts_is_told_when_it_was_reviewed_meanwhile(self):
        item = self.over_limit()
        self.assertEqual(self.post(f'{item["id"]}/review', user=self.ops_head).status_code, 200)
        Notification.objects.all().delete()
        response = self.decide(item)
        self.assertTrue(response.data['edited_after_review'])
        self.assertIn('acc@example.com', self.told('service_request_edited'))

    def part_paid_change(self):
        item = self.submit(self.ticket()).data
        self.held(item, self.part_paid(evidence=item['evidence'], pay_by=str(TODAY)))
        return item

    def test_s6_a_date_valid_when_the_change_was_made(self):
        item = self.part_paid_change()
        yesterday = TODAY - timedelta(days=1)
        change = HeldChange.objects.get(request_id=item['id'])
        HeldChange.objects.filter(pk=change.pk).update(
            data={**change.data, 'pay_by': str(yesterday)}, created_at=timezone.now() - timedelta(days=2),
        )
        response = self.decide(item)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['pay_by'], str(yesterday))

    def test_s5_a_change_with_no_date_says_why(self):
        item = self.part_paid_change()
        change = HeldChange.objects.get(request_id=item['id'])
        change.data.pop('pay_by')
        change.save(update_fields=['data'])
        response = self.decide(item)
        self.assertEqual(response.status_code, 409)
        self.assertIn('Enter the day the client will pay the rest.', response.data['error']['message'])
        self.assertEqual(self.post(f'{item["id"]}/send-back', {'reason': 'Add the date'}, user=self.ed).status_code, 200)


class RefundTests(RefundTestBase):
    def test_s2_not_paid_out_unless_the_money_is_confirmed(self):
        original = self.original()
        refund = self.approved(self.refund(original['id'])['id'])
        # A second refund, still waiting for approval, does not hold up the first.
        self.refund(original['id'], amount='137300', key='second.pdf')
        body = {'evidence': self.evidence(user=self.accountant, key='proof.pdf')}
        ServiceRequest.objects.filter(pk=original['id']).update(payment_confirmation='not_received')
        response = self.post(f'{refund["id"]}/pay-out', body, user=self.accountant)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertIn('once the payment is confirmed', response.data['error']['message'])
        # Enough for the approved one, not for both.
        ServiceRequest.objects.filter(pk=original['id']).update(payment_confirmation='confirmed', amount_paid='20000')
        self.assertEqual(self.post(f'{refund["id"]}/pay-out', body, user=self.accountant).status_code, 200)

    def test_s7_the_ed_does_not_see_one_sent_back_by_internal_control(self):
        refund = self.refund(self.original()['id'])
        self.send_for_approval(refund['id'])
        self.post(f'{refund["id"]}/approve', user=self.manager)
        response = self.post(f'{refund["id"]}/send-back', {'reason': 'Check the fare'}, user=self.controller)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(self.visible_to(self.ed, refund['id']))
        self.assertTrue(self.visible_to(self.agent, refund['id']))


class PackageRateTests(RequestTestBase):
    flight, hotel, package = TravelPackageTests.flight, TravelPackageTests.hotel, TravelPackageTests.package
    post = TravelPackageTests.post

    def test_s8_a_wrong_currency_or_rate_is_an_error_on_the_form(self):
        for extra, field in (
            ({'pricing_currency': 'USD'}, 'pricing_rate'), ({'pricing_currency': 'USD', 'pricing_rate': '0'}, 'pricing_rate'),
            ({'pricing_currency': 'XYZ', 'pricing_rate': '1500'}, 'pricing_currency'),
        ):
            response = self.post(self.package(**extra))
            self.assertEqual(response.status_code, 400, extra)
            self.assertIn(field, response.data['error']['details'])


class PeopleTests(RequestTestBase):
    def test_s9_someone_named_to_accounts_can_open_credit_clients(self):
        self.assertFalse(client_rights(self.outsider)['view'])
        Audience.objects.create(service='refund', purpose='close_day', kind='person', person=self.outsider)
        rights = client_rights(self.outsider)
        self.assertTrue(rights['view'])
        self.assertFalse(rights['manage'])
        self.as_user(self.outsider)
        self.assertEqual(self.client.get('/api/v1/clients').status_code, 200)

    def test_s14_a_backup_of_another_unit_is_not_the_head_of_operations_backup(self):
        other = Unit.objects.exclude(supervisor=self.ops_head).filter(is_active=True).first()
        SupervisorBackup.objects.create(unit=other, person=self.ops_head)
        Audience.objects.create(service='ticket', purpose='review', kind='person', person=self.agent2)
        item = self.submit(self.ticket(evidence=self.evidence(self.ops_head)), user=self.ops_head).data
        deciders = services.edit_deciders(ServiceRequest.objects.get(pk=item['id']))
        # The Tourism manager, not the other reviewer.
        self.assertNotIn(self.agent2, deciders)


class HelperTests(ConfirmTestBase):
    def test_any_confirmed(self):
        item = ServiceRequest.objects.get(pk=self.paid_and_reviewed()['id'])
        self.assertFalse(payments.any_confirmed(item))
        self.confirm(item.pk)
        item.refresh_from_db()
        self.assertTrue(payments.any_confirmed(item))
