"""Credit balances stay right when clients are edited or imported while requests
are open, and a retried submit never charges twice (audit H-1, H-2, M-1, M-4)."""

import io
import json
import uuid
import zipfile
from unittest.mock import patch
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from openpyxl import Workbook

from clients.models import CreditClient
from organization.models import Unit
from applications.models import AuditLog
from service_requests import access
from service_requests.models import Audience, Service, ServiceRequest

from . import test_api
from .test_api import BASE, RequestTestBase

CLIENTS = '/api/v1/clients'


def workbook(rows):
    book = Workbook()
    sheet = book.active
    sheet.append(['Name', 'TIN', 'Contact Person', 'Phone', 'Email', 'Credit Limit', 'Credit Days',
                  'Credit Utilization', 'Currency', 'Address'])
    for row in rows:
        # Credit clients need an address (2026-12-18).
        sheet.append([*row, '1 Marina, Lagos'] if len(row) == 9 else row)
    output = io.BytesIO()
    book.save(output)
    return SimpleUploadedFile('clients.xlsx', output.getvalue())


class AuditFixTests(RequestTestBase):
    def setUp(self):
        super().setUp()
        self.accounts.credit_client_access = Unit.CreditClientAccess.MANAGE
        self.accounts.save()

    def edit(self, client, data, updated_at=None):
        self.as_user(self.accountant)
        payload = dict(data)
        if updated_at is not None:
            payload['updated_at'] = updated_at
        return self.client.patch(f'{CLIENTS}/{client.id}', payload, format='json')

    def loaded(self, client):
        """The client's updated_at as the edit form gets it."""
        self.as_user(self.accountant)
        return self.client.get(f'{CLIENTS}/{client.id}').data['updated_at']

    def over_limit(self, client=None, **extra):
        return self.credit_ticket(client=client, selling_price='900000', cost_price='800000', **extra)

    # H-1 -------------------------------------------------------------------

    def test_an_edit_never_writes_back_the_utilization(self):
        opened = self.loaded(self.client_ngn)
        self.assertEqual(self.submit(self.credit_ticket()).status_code, 201)  # 200,000 -> 349,300
        # The form was opened before the request; it only changes the notes.
        response = self.edit(self.client_ngn, {'notes': 'Pays late'}, updated_at=opened)
        self.assertEqual(response.status_code, 200, response.data)
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('349300.00'))
        self.assertEqual(self.client_ngn.notes, 'Pays late')

    def test_a_figure_edited_from_an_old_form_is_refused(self):
        opened = self.loaded(self.client_ngn)
        self.submit(self.credit_ticket())
        response = self.edit(self.client_ngn, {'credit_utilization': '50000'}, updated_at=opened)
        self.assertEqual(response.status_code, 409)
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('349300.00'))
        # From an up-to-date form it goes through.
        response = self.edit(self.client_ngn, {'credit_utilization': '50000'}, updated_at=self.loaded(self.client_ngn))
        self.assertEqual(response.status_code, 200, response.data)
        # Setting the utilization without saying which version was edited is refused.
        self.assertEqual(self.edit(self.client_ngn, {'credit_utilization': '1'}).status_code, 400)

    # H-2 -------------------------------------------------------------------

    def test_currency_fixed_while_requests_are_open(self):
        created = self.submit(self.over_limit()).data  # pending: no utilization moved
        response = self.edit(self.client_ngn, {'currency': 'USD', 'credit_utilization': '0'},
                             updated_at=self.loaded(self.client_ngn))
        self.assertEqual(response.status_code, 400)
        self.assertIn('open requests', str(response.data))
        self.as_user(self.agent)
        self.client.post(f'{BASE}/{created["id"]}/cancel', {'reason': 'x'}, format='json')
        # Closed now, but the utilization is in Naira: the change must restate it.
        response = self.edit(self.client_ngn, {'currency': 'USD'}, updated_at=self.loaded(self.client_ngn))
        self.assertEqual(response.status_code, 400)
        self.assertIn('new currency', str(response.data))
        response = self.edit(self.client_ngn, {'currency': 'USD', 'credit_utilization': '150'},
                             updated_at=self.loaded(self.client_ngn))
        self.assertEqual(response.status_code, 200, response.data)

    def test_no_credit_moves_in_the_wrong_currency(self):
        created = self.submit(self.over_limit()).data
        self.send_for_approval(created['id'])
        CreditClient.objects.filter(pk=self.client_ngn.pk).update(currency='USD')  # however it got there
        self.as_user(self.sales_head)
        self.client.post(f'{BASE}/{created["id"]}/approve')
        self.as_user(self.ed)
        response = self.client.post(f'{BASE}/{created["id"]}/approve')
        self.assertEqual(response.status_code, 409)
        self.assertIn('NGN', str(response.data))
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('200000.00'))
        self.assertEqual(ServiceRequest.objects.get(pk=created['id']).approval_stage, 'final')

    def test_import_cannot_change_the_currency_of_a_client_with_open_requests(self):
        self.submit(self.over_limit())
        self.as_user(self.accountant)
        response = self.client.post(f'{CLIENTS}/imports/preview', {'file': workbook([
            ['Beamco', '12345678', 'A', '08031234567', 'a@b.com', 1000000, 30, 0, 'USD'],
        ])}, format='multipart')
        self.assertFalse(response.data['can_import'])
        self.assertEqual(response.data['row_errors'][0]['field'], 'currency')

    # M-1 -------------------------------------------------------------------

    def test_a_give_back_larger_than_the_utilization_is_recorded(self):
        created = self.submit(self.credit_ticket()).data  # 349,300
        self.edit(self.client_ngn, {'credit_utilization': '50000'}, updated_at=self.loaded(self.client_ngn))
        self.as_user(self.agent)
        self.client.post(f'{BASE}/{created["id"]}/cancel', {'reason': 'x'}, format='json')
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('0.00'))
        note = self.client_ngn.changes.filter(source='request').order_by('-created_at').first().note
        self.assertIn('gave back 149300.00 but utilization was only 50000.00', note)

    def test_import_shows_replaced_utilization_and_refuses_a_stale_preview(self):
        upload = workbook([['Beamco', '12345678', 'A', '08031234567', 'a@b.com', 1000000, 30, 50000, 'NGN']])
        self.as_user(self.accountant)
        preview = self.client.post(f'{CLIENTS}/imports/preview', {'file': upload}, format='multipart').data
        notice = next(n for n in preview['notices'] if n['code'] == 'utilization_replaced')
        self.assertEqual((notice['rows'][0]['current'], notice['rows'][0]['new']), ('200000.00', '50000.00'))
        group = preview['duplicates'][0]['id']

        self.submit(self.credit_ticket())  # charged after the preview
        self.as_user(self.accountant)
        upload.seek(0)
        response = self.client.post(f'{CLIENTS}/imports/confirm', {
            'file': upload, 'confirmed': 'true', 'decisions': json.dumps({group: 2}),
            'fingerprint': preview['fingerprint'],
        }, format='multipart')
        self.assertEqual(response.status_code, 409)
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('349300.00'))

    # M-4 -------------------------------------------------------------------

    def test_a_retried_submit_returns_the_first_request(self):
        token = str(uuid.uuid4())
        visa = {
            'payment_type': 'credit', 'client_id': str(self.client_ngn.id), 'applicants': ['A/B'],
            'country': 'Ghana', 'visa_type': 'Tourist', 'vendor': 'VFS', 'selling_price': '100000',
            'cost_price': '90000', 'client_token': token,
        }
        self.as_user(self.agent)
        first = self.client.post(f'{BASE}/visas', visa, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        # The response was lost: the form checks and submits again with the same token.
        checked = self.client.post(f'{BASE}/visas', {**visa, 'check_only': True}, format='json')
        self.assertEqual(checked.data['id'], first.data['id'])
        again = self.client.post(f'{BASE}/visas', visa, format='json')
        self.assertEqual((again.status_code, again.data['id']), (200, first.data['id']))
        self.assertEqual(ServiceRequest.objects.count(), 1)
        self.client_ngn.refresh_from_db()
        self.assertEqual(self.client_ngn.credit_utilization, Decimal('300000.00'))  # charged once
        # Another person's form never matches.
        self.as_user(self.agent2)
        self.assertEqual(self.client.post(f'{BASE}/visas', visa, format='json').status_code, 201)


class PerServiceViewTests(RequestTestBase):
    """M-3: people see only the services they are involved in, plus their own requests."""

    def setUp(self):
        super().setUp()
        self.visa_desk = Unit.objects.create(department=self.tourism, name='Visa desk', code='visa-desk')
        self.visa_only = self.person('visaonly', self.tourism, self.visa_desk)
        Audience.objects.create(service='visa', purpose='notify', kind='unit_members', unit=self.visa_desk)
        self.as_user(self.agent)
        self.ticket_id = self.submit(self.credit_ticket()).data['id']
        self.visa_id = self.client.post(f'{BASE}/visas', {
            'payment_type': 'credit', 'client_id': str(self.client_ngn.id), 'applicants': ['A/B'],
            'country': 'Ghana', 'visa_type': 'Tourist', 'vendor': 'VFS', 'selling_price': '1000',
            'cost_price': '900',
        }, format='json').data['id']

    def test_only_their_services(self):
        self.as_user(self.visa_only)
        listed = [row['id'] for row in self.client.get(BASE).data['results']]
        self.assertEqual(listed, [self.visa_id])
        self.assertEqual(self.client.get(f'{BASE}/{self.visa_id}').status_code, 200)
        for path in ('', '/history', '/evidence'):
            self.assertEqual(self.client.get(f'{BASE}/{self.ticket_id}{path}').status_code, 404, path)
        self.assertEqual(self.client.get(f'{BASE}/suggestions', {'service': 'ticket', 'field': 'airline'}).status_code, 403)
        self.assertEqual(self.client.get(f'{BASE}/suggestions', {'service': 'visa', 'field': 'country'}).status_code, 200)
        me = self.client.get('/api/v1/me').data
        self.assertEqual((me['request_services'], me['submit_services']), (['visa'], []))

    def test_executives_see_everything(self):
        self.as_user(self.md_user)
        self.assertEqual(self.client.get(BASE).data['count'], 2)

    def test_submitters_always_see_their_own(self):
        self.as_user(self.agent2)
        other = self.submit(self.credit_ticket(pnr='ZZ9QQ1'), user=self.agent2).data['id']
        # The agent leaves Operations: no audience names them any more.
        profile = self.agent.staff_profile
        profile.unit = None
        profile.save()
        self.as_user(self.agent)
        self.assertEqual(self.client.get(f'{BASE}/{self.ticket_id}').status_code, 200)
        self.assertEqual(self.client.get(f'{BASE}/{other}').status_code, 404)
        self.assertEqual({row['id'] for row in self.client.get(BASE).data['results']}, {self.ticket_id, self.visa_id})
        # And can still cancel it.
        response = self.client.post(f'{BASE}/{self.ticket_id}/cancel', {'reason': 'x'}, format='json')
        self.assertEqual(response.status_code, 200)


class SetupCheckTests(RequestTestBase):
    """M-5: the deploy check fails when a service cannot be used."""

    def setUp(self):
        super().setUp()
        self.accounts.credit_client_access = Unit.CreditClientAccess.MANAGE
        self.accounts.save()
        # Refunds involve the same people as tickets, plus Internal Control (as migration 0019 sets up).
        for row in list(Audience.objects.filter(service='ticket')):
            Audience.objects.create(
                service='refund', purpose=row.purpose, kind=row.kind,
                unit=row.unit, department=row.department, role=row.role,
            )
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)

    def test_fails_without_internal_control_for_refunds(self):
        Audience.objects.filter(service='refund', purpose='recommend').delete()
        with self.assertRaises(CommandError):
            call_command('check_service_requests_setup', stdout=io.StringIO())

    def test_passes_when_everyone_is_there(self):
        out = io.StringIO()
        call_command('check_service_requests_setup', stdout=out)
        self.assertIn('Every service has people to submit, approve and review.', out.getvalue())

    def test_fails_without_final_approvers(self):
        Audience.objects.filter(service='visa', purpose='final_approval').delete()
        with self.assertRaises(CommandError):
            call_command('check_service_requests_setup', stdout=io.StringIO())

    def test_warns_about_an_inactive_unit(self):
        # Someone else can still recommend refunds, so this is a warning only.
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.accounts)
        self.tic.is_active = False
        self.tic.save()
        out = io.StringIO()
        call_command('check_service_requests_setup', stdout=out)
        self.assertIn('the unit is inactive', out.getvalue())

    # Audit 2026-12-09 L-3: the deploy check warns when no unit is set to manage cash clients.
    def test_l3_warns_without_a_cash_client_unit(self):
        out = io.StringIO()
        call_command('check_service_requests_setup', stdout=out)
        self.assertIn('Cash clients: no active unit is set to manage them', out.getvalue())
        self.accounts.cash_client_access = Unit.CreditClientAccess.MANAGE
        self.accounts.save()
        out = io.StringIO()
        call_command('check_service_requests_setup', stdout=out)
        self.assertNotIn('no active unit is set to manage them', out.getvalue())
        self.assertIn('Members manage', out.getvalue())


class HostileInputTests(RequestTestBase):
    """L-1 to L-3: odd numbers and payloads get a field error, never a 500."""

    # The package helpers, borrowed without importing the class (it would run twice).
    flight = test_api.TravelPackageTests.flight
    hotel = test_api.TravelPackageTests.hotel
    package = test_api.TravelPackageTests.package

    def setUp(self):
        super().setUp()
        self.accounts.credit_client_access = Unit.CreditClientAccess.MANAGE
        self.accounts.save()

    def test_huge_or_exponent_amounts_on_a_client(self):
        self.as_user(self.accountant)
        base = {'name': 'Big Co', 'tin': '11112222', 'contact_person': 'A', 'phone': '08031234567',
                'email': 'big@co.com', 'credit_days': 30}
        for value in ('1e30', '123456789012345678901234567890.001', '-1e30'):
            response = self.client.post(CLIENTS, {**base, 'credit_limit': value}, format='json')
            self.assertEqual(response.status_code, 400, value)
            self.assertIn('credit_limit', response.data['error']['details'])

    def test_huge_amount_in_an_import(self):
        self.as_user(self.accountant)
        response = self.client.post(f'{CLIENTS}/imports/preview', {'file': workbook([
            ['Big Co', '11112222', 'A', '08031234567', 'big@co.com', '1e30', 30, 0, 'NGN'],
        ])}, format='multipart')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['row_errors'][0]['field'], 'credit_limit')

    def test_huge_foreign_amount_and_rate(self):
        big = '9999999999999999.99'
        response = self.submit(self.ticket(pricing_currency='USD', selling_price=big,
                                           pricing_rate='999999999999.999999', check_only=True))
        self.assertEqual(response.status_code, 400)
        self.assertIn('pricing_rate', response.data['error']['details'])
        # The largest amount at the largest rate is refused with a message, not a crash.
        response = self.submit(self.ticket(pricing_currency='USD', selling_price=big,
                                           pricing_rate='1000000', check_only=True))
        self.assertEqual(response.status_code, 400)
        self.assertIn('more than the largest amount', str(response.data['error']['details']['selling_price']))

    def test_package_totals_must_fit(self):
        big = '9999999999999999.99'
        response = self.post_package(self.package(
            components=[self.hotel(selling_price=big, cost_price='1'), self.hotel(selling_price=big, cost_price='1')],
            payment_type='credit', client_id=str(self.client_ngn.id), client_name=..., amount_paid=..., evidence=...,
        ))
        self.assertEqual(response.status_code, 400)
        self.assertIn('too large', str(response.data['error']['details']['components']))

    def test_a_component_kind_that_is_not_text(self):
        response = self.post_package(self.package(components=[{'kind': ['ticket']}, {'kind': {'a': 1}}]))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.data['error']['details']['components']), {'0', '1'})

    def post_package(self, data):
        self.as_user(self.agent)
        return self.client.post(f'{BASE}/travel-packages', data, format='json')


class InactiveOrganizationTests(RequestTestBase):
    """L-4: an inactive unit, department or role gives no service request rights."""

    def test_inactive_unit(self):
        self.operations.is_active = False
        self.operations.save()
        self.assertEqual(self.submit(self.ticket()).status_code, 403)

    def test_inactive_role_and_department(self):
        created = self.submit(self.credit_ticket(selling_price='900000', cost_price='800000')).data
        self.send_for_approval(created['id'])
        self.tourism.is_active = False
        self.tourism.save()
        self.as_user(self.manager)  # the Tourism line manager: no longer in any audience
        self.assertEqual(self.client.post(f'{BASE}/{created["id"]}/approve').status_code, 403)
        self.as_user(self.sales_head)
        self.assertEqual(self.client.post(f'{BASE}/{created["id"]}/approve').status_code, 200)
        self.role_ed.is_active = False
        self.role_ed.save()
        self.as_user(self.ed)  # still sees it (global access), but cannot give the final approval
        self.assertEqual(self.client.post(f'{BASE}/{created["id"]}/approve').status_code, 403)


class EvidenceReuseTests(RequestTestBase):
    """L-7: one evidence file per live request, and a reused file keeps its checked size and type."""

    def test_a_copy_keeps_the_recorded_size_and_type(self):
        first = self.submit(self.ticket()).data
        self.client.post(f'{BASE}/{first["id"]}/cancel', {'reason': 'x'}, format='json')
        claimed = {**self.evidence(), 'size': 1, 'content_type': 'image/png'}
        response = self.submit(self.ticket(evidence=claimed, created_from=first['id']))
        self.assertEqual(response.status_code, 201, response.data)
        copy = ServiceRequest.objects.get(pk=response.data['id'])
        self.assertEqual((copy.evidence_size, copy.evidence_type), (1000, 'application/pdf'))

    def test_two_live_requests_cannot_share_a_file(self):
        self.assertEqual(self.submit(self.ticket()).status_code, 201)
        # As if both submits passed the check at the same moment: the database refuses the second.
        with patch('service_requests.services._check_evidence', side_effect=lambda evidence, _user: evidence):
            response = self.submit(self.ticket(pnr='QQ7RRT'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('evidence', response.data['error']['details'])
        self.assertEqual(ServiceRequest.objects.count(), 1)


class WorkbookSizeTests(RequestTestBase):
    """L-9: a workbook that unpacks to far more than its size is refused before it is read."""

    def test_zip_bomb_refused(self):
        self.accounts.credit_client_access = Unit.CreditClientAccess.MANAGE
        self.accounts.save()
        upload = workbook([['Big Co', '11112222', 'A', '08031234567', 'big@co.com', 1000, 30, 0, 'NGN']])
        data = io.BytesIO(upload.read())
        with zipfile.ZipFile(data, 'a', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('xl/padding.bin', b'\0' * (60 * 1024 * 1024))
        self.assertLess(len(data.getvalue()), 5 * 1024 * 1024)
        self.as_user(self.accountant)
        response = self.client.post(f'{CLIENTS}/imports/preview', {
            'file': SimpleUploadedFile('clients.xlsx', data.getvalue()),
        }, format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('too large once opened', str(response.data))


class AuditTrailAndQueryTests(RequestTestBase):
    """I-1: audit entries carry the money; I-2: /me asks the database a few times, not dozens."""

    def test_audit_entries_tell_the_money_story(self):
        created = self.submit(self.credit_ticket()).data
        entry = AuditLog.objects.filter(action='SERVICE_REQUEST_SUBMITTED').latest('created_at')
        meta = entry.metadata_json
        self.assertEqual(
            (meta['client_id'], meta['requested_amount'], meta['requested_currency'], meta['selling_price']),
            (str(self.client_ngn.id), '149300.00', 'NGN', '149300.00'),
        )
        self.assertEqual(meta['utilization'], {'before': '200000.00', 'after': '349300.00', 'currency': 'NGN'})
        self.client.post(f'{BASE}/{created["id"]}/cancel', {'reason': 'x'}, format='json')
        entry = AuditLog.objects.filter(action='SERVICE_REQUEST_CANCELLED').latest('created_at')
        self.assertEqual(entry.metadata_json['utilization']['after'], '200000.00')

    def test_in_memory_audiences_match_the_database_rule(self):
        # Edge cases: an inactive unit, an inactive role, an inactive staff profile.
        self.sales.is_active = False
        self.sales.save()
        self.role_staff.is_active = False
        self.role_staff.save()
        Audience.objects.create(service='hotel', purpose='view', kind='role', role=self.role_staff)
        profile = self.agent2.staff_profile
        profile.is_active = False
        profile.save()
        people = [self.ops_head, self.agent, self.agent2, self.sales_head, self.manager, self.controller,
                  self.accountant, self.ed, self.md_user, self.outsider]
        for person in people:
            expected = {
                (service, purpose)
                for service in Service.values for purpose in Audience.Purpose.values
                if access.users_for(service, purpose).filter(pk=person.pk).exists()
            }
            self.assertEqual(set(access.involvement(person)), expected, person.email)

    def test_me_uses_few_queries(self):
        self.as_user(self.agent)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get('/api/v1/me')
        self.assertTrue(response.data['can_submit_requests'])
        self.assertLess(len(queries), 20)  # 27 before I-2
