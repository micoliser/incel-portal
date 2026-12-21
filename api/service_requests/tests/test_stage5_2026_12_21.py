"""Stage 5 of the production feedback of 2026-12-18 (built 2026-12-21): Tourism
Accounts sees every request, Sales sees its own clients' requests and clients,
the export of all requests, and the Approval setup page."""

from applications.models import AuditLog
from clients.models import CashClient, CreditClient, CreditClientRepayment
from notifications.models import Notification
from organization.models import Unit
from service_requests import access
from service_requests.models import Audience, RequestPayment, Service, ServiceRequest, SupervisorBackup
from service_requests.tests.test_api import BASE
from service_requests.tests.test_export import TODAY, ExportTestBase
from service_requests.tests.test_export_choices import CHOICES, CUSTOM, PRESETS
from service_requests.tests.test_review import ReviewTestBase
from service_requests.tests.test_stage_g import RefundTestBase

SETUP = f'{BASE}/setup'


class AccountsTests(RefundTestBase):
    def test_accounts_see_every_request_and_refund_but_act_only_on_payouts(self):
        original = self.original()
        refund = self.refund(original['id'])
        for request_id in (original['id'], refund['id']):
            self.assertTrue(self.visible_to(self.accountant, request_id))
            allowed = self.get(request_id, self.accountant)['allowed']
            self.assertFalse(any(allowed.values()), allowed)
        self.as_user(self.accountant)
        me = self.client.get('/api/v1/me').data
        self.assertTrue(me['can_view_requests'] and me['can_see_review'] and me['reviewed_tab_only'])
        self.assertFalse(me['can_review_requests'])

    def test_the_reviewed_tab_is_only_for_accounts(self):
        for user in (self.ops_head, self.agent, self.ed, self.controller, self.outsider):
            self.assertFalse(access.reviewed_tab_only(user), user)
        self.assertTrue(access.reviewed_tab_only(self.accountant))


class SalesBase(RefundTestBase):
    def setUp(self):
        super().setUp()
        self.sales.provides_relationship_managers = True
        self.sales.save()
        self.seller = self.person('seller', self.tourism, self.sales)
        self.seller2 = self.person('seller2', self.tourism, self.sales)
        self.client_ngn.relationship_manager = self.seller
        self.client_ngn.save()
        self.cash_client = CashClient.objects.create(name='Walk In Ltd', relationship_manager=self.seller)
        self.other_cash = CashClient.objects.create(name='Not Theirs')

    def rows(self, path, user):
        self.as_user(user)
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.data)
        return {row['id'] for row in response.data['results']}


class SalesTests(SalesBase):
    def test_a_salesperson_sees_only_their_clients_requests_whatever_the_status(self):
        # Over the limit: waiting for approval.
        credit = self.submit(self.credit_ticket(selling_price='900000', cost_price='800000')).data
        self.assertEqual(credit['status'], 'pending_approval')
        named = self.submit(self.ticket(
            pnr='NAMED1', evidence=self.evidence(key='n.pdf'), relationship_manager_id=self.seller.id,
        )).data
        by_client = self.submit(self.ticket(
            pnr='CASH01', evidence=self.evidence(key='c.pdf'), cash_client_id=str(self.cash_client.id),
            client_name=self.cash_client.name,
        )).data
        # As if the person was left off the request: its client still names them.
        ServiceRequest.objects.filter(pk=by_client['id']).update(relationship_manager=None)
        other = self.submit(self.ticket(pnr='OTHER1', evidence=self.evidence(key='o.pdf'))).data
        self.assertEqual(self.rows(BASE, self.seller), {credit['id'], named['id'], by_client['id']})
        self.assertEqual(self.client.get(f'{BASE}/{other["id"]}').status_code, 404)
        self.assertEqual(self.rows(BASE, self.seller2), set())
        # The cost price and revenue show, and nothing can be decided.
        detail = self.get(credit['id'], self.seller)
        self.assertEqual(detail['cost_price'], '800000.00')
        self.assertFalse(any(detail['allowed'].values()), detail['allowed'])
        self.assertTrue(detail['client_id'])

    def test_a_cash_clients_refund_is_seen_too(self):
        original = self.submit(self.ticket(cash_client_id=str(self.cash_client.id), client_name=self.cash_client.name)).data
        self.confirm(original['id'])
        refund = self.refund(original['id'])
        ServiceRequest.objects.update(relationship_manager=None)
        self.assertEqual(self.rows(BASE, self.seller), {original['id'], refund['id']})

    def test_a_client_that_moves_takes_its_history(self):
        request = self.submit(self.credit_ticket()).data
        self.client_ngn.relationship_manager = self.seller2
        self.client_ngn.save()
        self.assertEqual(self.rows(BASE, self.seller2), {request['id']})
        # The old one keeps the request that carries their name, not the client.
        self.assertEqual(self.rows(BASE, self.seller), {request['id']})
        self.assertEqual(self.rows('/api/v1/clients', self.seller), set())

    def test_they_comment_and_do_nothing_else(self):
        request = self.submit(self.credit_ticket()).data
        self.assertEqual(self.post(f'{request["id"]}/comments', {'text': 'Client called.'}, user=self.seller).status_code, 201)
        for name, body in (('review', {}), ('request-change', {'reason': 'x'}), ('cancel', {'reason': 'x'}), ('void', {'reason': 'x'})):
            self.assertIn(self.post(f'{request["id"]}/{name}', body, user=self.seller).status_code, (403, 409), name)
        self.assertEqual(self.submit(self.ticket(evidence=self.evidence(self.seller)), user=self.seller).status_code, 403)
        self.as_user(self.seller)
        self.assertEqual(self.client.get(f'{BASE}/review-days').status_code, 403)

    def test_only_their_clients_read_only(self):
        credit, cash = str(self.client_ngn.id), str(self.cash_client.id)
        self.assertEqual(self.rows('/api/v1/clients', self.seller), {credit})
        self.assertEqual(self.rows('/api/v1/cash-clients', self.seller), {cash})
        for path in (f'clients/{credit}', f'clients/{credit}/summary', f'clients/{credit}/history',
                     f'clients/{credit}/transactions', f'clients/{credit}/repayments', f'cash-clients/{cash}'):
            self.assertEqual(self.client.get(f'/api/v1/{path}').status_code, 200, path)
        for path in (f'clients/{self.client_usd.id}', f'clients/{self.client_usd.id}/repayments',
                     f'clients/{self.client_usd.id}/summary', f'cash-clients/{self.other_cash.id}'):
            self.assertEqual(self.client.get(f'/api/v1/{path}').status_code, 404, path)
        for path in (f'clients/{credit}', f'cash-clients/{cash}'):
            self.assertEqual(self.client.patch(f'/api/v1/{path}', {'notes': 'x'}, format='json').status_code, 403, path)
        for path in ('clients', 'cash-clients'):
            self.assertEqual(self.client.post(f'/api/v1/{path}', {'name': 'New'}, format='json').status_code, 403)
        for path in ('clients/imports', 'cash-clients/imports'):
            self.assertEqual(self.client.get(f'/api/v1/{path}').status_code, 403, path)

    def test_me(self):
        self.as_user(self.seller)
        me = self.client.get('/api/v1/me').data
        for key in ('can_view_requests', 'can_view_clients', 'can_view_cash_clients', 'own_clients_only'):
            self.assertTrue(me[key], key)
        for key in ('can_submit_requests', 'can_approve_requests', 'can_manage_clients', 'can_manage_cash_clients',
                    'can_export_requests', 'can_see_review', 'can_record_repayments', 'can_set_up_requests'):
            self.assertFalse(me[key], key)
        self.assertEqual(me['request_services'], list(Service.values))
        self.assertTrue(me['can_export_own_clients'])

    def test_the_head_of_sales_still_sees_every_request(self):
        request = self.submit(self.ticket()).data
        self.assertEqual(self.rows(BASE, self.sales_head), {request['id']})

    def test_leaving_sales_ends_it(self):
        request = self.submit(self.credit_ticket()).data
        self.seller.staff_profile.unit = self.accounts
        self.seller.staff_profile.unit = Unit.objects.create(department=self.trading, name='Stores', code='stores')
        self.seller.staff_profile.save()
        self.as_user(self.seller)
        self.assertEqual(self.client.get(f'{BASE}/{request["id"]}').status_code, 403)

    def test_they_are_told_in_the_portal(self):
        Notification.objects.all().delete()
        request = self.submit(self.credit_ticket()).data
        notice = Notification.objects.get(recipient=self.seller)
        self.assertEqual(notice.link_url, f'/service-requests/requests/{request["id"]}')
        self.assertFalse(Notification.objects.filter(recipient=self.seller2).exists())
        # The client moves: its new salesperson is told too.
        self.client_ngn.relationship_manager = self.seller2
        self.client_ngn.save()
        self.assertEqual(self.post(f'{request["id"]}/void', {'reason': 'Wrong date'}, user=self.agent).status_code, 200)
        self.assertTrue(Notification.objects.filter(recipient=self.seller2).exists())


class SalesExportTests(SalesBase, ExportTestBase):
    def references(self, book, sheet):
        return {row['Reference'] for row in self.records(book[sheet])}

    def test_only_their_clients_on_every_sheet(self):
        self.other_credit = CreditClient.objects.create(
            name='Not Their Credit', tin='99999999', credit_limit=10000000, credit_days=30, currency='NGN', status='active',
            relationship_manager=self.seller2,
        )
        credit = self.submit(self.credit_ticket(pnr='MINE01')).data
        mine = self.submit(self.ticket(
            pnr='MINE02',
            cash_client_id=str(self.cash_client.id), client_name=self.cash_client.name, evidence=self.evidence(key='a.pdf'),
        )).data
        others = [
            self.submit(self.credit_ticket(pnr='THEIR1', client_id=str(self.other_credit.id))).data,
            self.submit(self.ticket(
                pnr='THEIR2', cash_client_id=str(self.other_cash.id), client_name=self.other_cash.name, evidence=self.evidence(key='b.pdf'),
            )).data,
            self.submit(self.ticket(pnr='THEIR3', evidence=self.evidence(key='c.pdf'))).data,
        ]
        void = self.submit(self.credit_ticket(pnr='MINE03')).data
        other_void = self.submit(self.credit_ticket(pnr='THEIR4', client_id=str(self.other_credit.id))).data
        for item in (void, other_void):
            self.assertEqual(self.post(f'{item["id"]}/void', {'reason': 'x'}, user=self.agent).status_code, 200)
        for client in (self.client_ngn, self.other_credit):
            CreditClientRepayment.objects.create(
                client=client, amount=100, currency='NGN', paid_on=TODAY, utilization_before=100, utilization_after=0,
                proof_key=f'{client.pk}.pdf', proof_name='proof.pdf', proof_type='application/pdf', proof_size=1, recorded_by=self.accountant,
            )
        response = self.export(self.seller, start=str(TODAY), scope='all')
        self.assertIn(f'"my-clients-requests-{TODAY}.xlsx"', response['Content-Disposition'])
        book = self.workbook(response)
        self.assertEqual(self.references(book, 'Tickets'), {credit['reference'], mine['reference'], void['reference']})
        self.assertEqual(self.references(book, 'Voided'), {void['reference']})
        self.assertEqual([row['Client name'] for row in self.records(book['Credit clients'])], [self.client_ngn.name])
        self.assertEqual([row['Client name'] for row in self.records(book['Cash clients'])], ['Walk In Ltd'])
        self.assertEqual([row['Client name'] for row in self.records(book['Repayments'])], [self.client_ngn.name])
        # Nothing of anyone else's, anywhere in the file.
        text = ' '.join(str(cell) for sheet in book for row in sheet.iter_rows(values_only=True) for cell in row if cell)
        for hidden in [item['reference'] for item in (*others, other_void)] + ['Not Their Credit', 'Not Theirs']:
            self.assertNotIn(hidden, text)
        log = AuditLog.objects.filter(action='SERVICE_REQUESTS_EXPORTED').latest('created_at')
        self.assertTrue(log.metadata_json['own_clients'])

    def test_later_payments_and_refunds_of_their_clients(self):
        original = self.original()
        refund = self.refund(original['id'])
        item = ServiceRequest.objects.get(pk=original['id'])
        RequestPayment.objects.create(
            request=item, amount=10, recorded_by=self.agent, evidence_key='later.pdf', evidence_name='later.pdf',
            evidence_type='application/pdf', evidence_size=1,
        )
        book = self.workbook(self.export(self.seller, start=str(TODAY)))
        for sheet in ('Refunds', 'Later payments'):
            self.assertEqual(self.references(book, sheet), set(), sheet)
        ServiceRequest.objects.filter(pk=original['id']).update(cash_client=self.cash_client)
        book = self.workbook(self.export(self.seller, start=str(TODAY)))
        self.assertEqual(self.references(book, 'Refunds'), {refund['reference']})
        self.assertEqual(self.references(book, 'Later payments'), {original['reference']})

    def test_any_way_of_asking_gives_only_their_clients(self):
        self.submit(self.ticket(pnr='THEIR1', evidence=self.evidence(key='c.pdf')))
        mine = self.submit(self.credit_ticket(pnr='MINE01')).data
        self.as_user(self.seller)
        self.assertEqual(self.client.get(CHOICES).status_code, 200)
        choice = {'sheets': ['tickets'], 'fields': ['status']}
        for body in ({'start': str(TODAY)}, {'all_time': True}, {'start': str(TODAY), 'scope': 'reviewed'}):
            book = self.workbook(self.client.post(CUSTOM, {**body, **choice}, format='json'))
            self.assertEqual(self.references(book, 'Tickets'), {mine['reference']}, body)
        self.assertEqual(self.references(self.workbook(self.export(self.seller2, start=str(TODAY))), 'Tickets'), set())
        # The head of Sales sees every request, and exports their own clients' too.
        self.assertEqual(self.references(self.workbook(self.export(self.sales_head, start=str(TODAY))), 'Tickets'), set())

    def test_a_salesperson_who_is_an_exporter_exports_everything(self):
        Audience.objects.create(service='ticket', purpose='export', kind='person', person=self.seller)
        other = self.submit(self.ticket(evidence=self.evidence(key='c.pdf'))).data
        book = self.workbook(self.export(self.seller, start=str(TODAY), scope='all'))
        self.assertEqual(self.references(book, 'Tickets'), {other['reference']})


class ExportAllTests(ExportTestBase):
    def seed(self):
        """One reviewed, one awaiting review, one waiting for approval, one cancelled, one voided."""
        done = self.reviewed(self.ticket(pnr='DONE01', evidence=self.evidence(key='1.pdf')))
        fresh = self.submit(self.ticket(pnr='FRESH1', evidence=self.evidence(key='2.pdf'))).data
        pending = self.submit(self.credit_ticket(pnr='PEND01', selling_price='900000', cost_price='800000')).data
        gone = self.submit(self.credit_ticket(pnr='GONE01', selling_price='950000', cost_price='800000')).data
        self.assertEqual(self.post(f'{gone["id"]}/cancel', {'reason': 'x'}, user=self.agent).status_code, 200)
        void = self.submit(self.ticket(pnr='VOID01', evidence=self.evidence(key='3.pdf'))).data
        self.assertEqual(self.post(f'{void["id"]}/void', {'reason': 'x'}, user=self.agent).status_code, 200)
        return done, fresh, pending, gone, void

    def test_every_status_with_who_it_waits_for(self):
        done, fresh, pending, gone, void = self.seed()
        response = self.export(start=str(TODAY), scope='all')
        self.assertEqual(
            response['Content-Disposition'], f'attachment; filename="all-service-requests-{TODAY}.xlsx"',
        )
        book = self.workbook(response)
        rows = {row['Reference']: (row['Status'], row['Waiting for']) for row in self.records(book['Tickets'])}
        review = "The head of Operations' review"
        self.assertEqual(rows, {
            done['reference']: ('Submitted', None),
            fresh['reference']: ('Submitted', review),
            pending['reference']: ('Pending approval', review),
            gone['reference']: ('Cancelled', None),
            void['reference']: ('Voided', None),
        })
        summary = [row for row in book['Summary'].iter_rows(values_only=True)]
        self.assertEqual(summary[0][0], 'All service requests')
        total = next(row for row in summary if row[0] == 'Total')
        self.assertEqual((total[1], total[2]), (2, 298600))  # the two that went through
        self.assertEqual(next(row for row in summary if row[0] == 'Pending approval')[1], 1)
        log = AuditLog.objects.filter(action='SERVICE_REQUESTS_EXPORTED').latest('created_at')
        self.assertEqual((log.metadata_json['scope'], str(log.metadata_json['count'])), ('all', '5'))

    def test_the_stage_it_waits_at(self):
        pending = self.submit(self.credit_ticket(selling_price='900000', cost_price='800000')).data
        self.send_for_approval(pending['id'])
        rows = self.records(self.workbook(self.export(start=str(TODAY), scope='all'))['Tickets'])
        self.assertEqual(rows[0]['Waiting for'], 'First approval')

    def test_the_reviewed_export_is_as_it_was(self):
        done, *_rest = self.seed()
        response = self.export(start=str(TODAY))
        self.assertIn(f'"service-requests-{TODAY}.xlsx"', response['Content-Disposition'])
        rows = self.records(self.workbook(response)['Tickets'])
        self.assertEqual([row['Reference'] for row in rows], [done['reference']])
        self.assertNotIn('Waiting for', rows[0])

    def test_only_exporters_and_a_known_scope(self):
        self.assertEqual(self.export(self.outsider, start=str(TODAY), scope='all').status_code, 403)
        self.assertEqual(self.export(start=str(TODAY), scope='some').status_code, 400)
        self.assertEqual(self.export(all_time='true', scope='all').status_code, 200)

    def test_the_choices_and_a_preset_shared_by_both(self):
        self.seed()
        keys = lambda data: {field['key'] for group in data['groups'] for field in group['fields']}  # noqa: E731
        self.as_user(self.accountant)
        self.assertIn('waiting_for', keys(self.client.get(CHOICES, {'scope': 'all'}).data))
        self.assertNotIn('waiting_for', keys(self.client.get(CHOICES).data))
        choice = {'sheets': ['tickets'], 'fields': ['status', 'waiting_for']}
        saved = self.client.post(PRESETS, {'name': 'Follow up', **choice}, format='json')
        self.assertEqual(saved.status_code, 201, saved.data)
        custom = self.client.post(CUSTOM, {'start': str(TODAY), 'scope': 'all', **choice}, format='json')
        self.assertEqual(list(self.records(self.workbook(custom)['Tickets'])[0]), ['Reference', 'Status', 'Waiting for'])
        reviewed = self.client.post(CUSTOM, {'start': str(TODAY), **choice}, format='json')
        self.assertEqual(list(self.records(self.workbook(reviewed)['Tickets'])[0]), ['Reference', 'Status'])


class ExportAllRefundTests(RefundTestBase, ExportTestBase):
    def test_refunds_of_every_status(self):
        Audience.objects.create(service='refund', purpose='export', kind='unit_members', unit=self.accounts)
        refund = self.refund(self.original()['id'])
        rows = self.records(self.workbook(self.export(start=str(TODAY), scope='all'))['Refunds'])
        self.assertEqual(
            [(row['Reference'], row['Status'], row['Waiting for']) for row in rows],
            [(refund['reference'], 'Pending approval', "The head of Operations' review")],
        )


class SetupTests(ReviewTestBase):
    def setUp(self):
        super().setUp()
        for row in list(Audience.objects.filter(service='ticket')):
            Audience.objects.create(
                service='refund', purpose=row.purpose, kind=row.kind, unit=row.unit, department=row.department, role=row.role,
            )
        Audience.objects.create(service='refund', purpose='recommend', kind='unit_members', unit=self.tic)
        self.root = self.person('root', self.trading)
        self.root.is_superuser = True
        self.root.save()

    def add(self, user=None, **body):
        self.as_user(user or self.root)
        return self.client.post(f'{SETUP}/groups', body, format='json')

    def drop(self, pk, user=None, **params):
        self.as_user(user or self.root)
        query = '?every_service=true' if params.get('every_service') else ''
        return self.client.delete(f'{SETUP}/groups/{pk}{query}')

    def stage(self, data, service, purpose):
        found = next(item for item in data['services'] if item['service'] == service)
        return next(item for item in found['stages'] if item['purpose'] == purpose)

    def test_superusers_only(self):
        for user in (self.ed, self.md_user, self.ops_head, self.outsider):
            self.as_user(user)
            self.assertEqual(self.client.get(SETUP).status_code, 403, user)
            self.assertEqual(self.add(user, services=['ticket'], purpose='notify', kind='person', person_id=user.id).status_code, 403)
            self.assertEqual(self.client.post(f'{SETUP}/backups', {}, format='json').status_code, 403)
        self.as_user(self.root)
        self.assertEqual(self.client.get(SETUP).status_code, 200)
        self.assertTrue(self.client.get('/api/v1/me').data['can_set_up_requests'])

    def test_the_stages_with_their_people(self):
        self.as_user(self.root)
        data = self.client.get(SETUP).data
        self.assertEqual([item['service'] for item in data['services']], list(Service.values))
        first = self.stage(data, 'ticket', 'first_approval')
        self.assertEqual([group['label'] for group in first['groups']], [
            'The line manager of Tourism', 'The supervisor of Operations (Tourism)', 'The supervisor of Sales (Tourism)',
        ])
        self.assertEqual({p['email'] for group in first['groups'] for p in group['people']},
                         {'tm@example.com', 'head@example.com', 'saleshead@example.com'})
        self.assertEqual((first['people_count'], first['required']), (3, True))
        purposes = lambda service: [stage['purpose'] for stage in next(  # noqa: E731
            item for item in data['services'] if item['service'] == service)['stages']]
        self.assertNotIn('recommend', purposes('ticket'))
        self.assertIn('recommend', purposes('refund'))
        # View-only access is set here too.
        self.assertTrue(self.stage(data, 'ticket', 'view')['can_add'])
        self.assertTrue(self.stage(data, 'refund', 'view_reviewed')['can_add'])
        self.assertEqual([unit['label'] for unit in data['options']['backup_units']], ['Operations (Tourism)'])

    def test_one_person_is_added_and_can_act_at_once(self):
        pending = self.submit(self.credit_ticket(selling_price='900000', cost_price='800000')).data
        self.send_for_approval(pending['id'])
        self.assertFalse(access.can_approve(self.outsider, 'first', 'ticket'))
        response = self.add(services=['ticket', 'visa'], purpose='first_approval', kind='person', person_id=self.outsider.id)
        self.assertEqual(response.status_code, 201, response.data)
        for service, expected in (('ticket', True), ('visa', True), ('hotel', False)):
            self.assertEqual(access.can_approve(self.outsider, 'first', service), expected, service)
            self.assertEqual(self.outsider in access.users_for(service, 'first_approval'), expected, service)
        self.assertEqual(self.post(f'{pending["id"]}/approve', user=self.outsider).status_code, 200)
        log = AuditLog.objects.filter(action='SERVICE_REQUESTS_STAGE_GROUP_ADDED')
        self.assertEqual(log.count(), 2)
        self.assertEqual(self.add(services=['ticket'], purpose='first_approval', kind='person', person_id=self.outsider.id).status_code, 409)
        # An inactive person counts for nothing.
        self.outsider.staff_profile.is_active = False
        self.outsider.staff_profile.save()
        self.assertFalse(access.users_for('ticket', 'first_approval').filter(pk=self.outsider.pk).exists())

    def test_what_is_sent_is_checked(self):
        cases = [
            ({'services': [], 'purpose': 'notify', 'kind': 'person', 'person_id': self.outsider.id}, 'services'),
            ({'services': ['ticket'], 'purpose': 'notify', 'kind': 'person'}, 'person_id'),
            ({'services': ['ticket'], 'purpose': 'notify', 'kind': 'role', 'unit_id': self.sales.id}, 'role_id'),
            ({'services': ['ticket', 'refund'], 'purpose': 'recommend', 'kind': 'unit_members', 'unit_id': self.tic.id}, 'services'),
        ]
        for body, field in cases:
            response = self.add(**body)
            self.assertEqual(response.status_code, 400, body)
            self.assertIn(field, response.data['error']['details'], body)

    def test_removing_from_one_service_or_all_and_adding_back(self):
        row = Audience.objects.get(service='ticket', purpose='first_approval', unit=self.sales)
        self.assertEqual(self.drop(row.pk).status_code, 200)
        self.assertFalse(access.can_approve(self.sales_head, 'first', 'ticket'))
        self.assertTrue(access.can_approve(self.sales_head, 'first', 'visa'))
        self.assertEqual(self.drop(row.pk).status_code, 409)  # already removed
        self.assertEqual(self.add(services=['ticket'], purpose='first_approval', kind='unit_supervisor', unit_id=self.sales.id).status_code, 201)
        row.refresh_from_db()
        self.assertTrue(row.is_active)  # the same row, not a second one
        self.assertEqual(self.drop(row.pk, every_service=True).status_code, 200)
        self.assertFalse(access.can_approve(self.sales_head, 'first'))
        self.assertTrue(AuditLog.objects.filter(action='SERVICE_REQUESTS_STAGE_GROUP_REMOVED').exists())

    def test_the_last_person_stays_in_a_stage_requests_need(self):
        for service, purpose in (('ticket', 'final_approval'), ('ticket', 'review'), ('ticket', 'submit'),
                                 ('refund', 'recommend'), ('refund', 'close_day'), ('ticket', 'close_day')):
            row = Audience.objects.get(service=service, purpose=purpose)
            response = self.drop(row.pk)
            self.assertEqual(response.status_code, 409, (service, purpose))
            self.assertIn('Someone must be left', str(response.data))
            row.refresh_from_db()
            self.assertTrue(row.is_active)
        # Not needed: may be emptied.
        self.assertEqual(self.drop(Audience.objects.filter(service='ticket', purpose='notify').first().pk).status_code, 200)
        # Someone else there first: then it can go.
        self.add(services=['ticket'], purpose='final_approval', kind='person', person_id=self.md_user.id)
        self.assertEqual(self.drop(Audience.objects.get(service='ticket', purpose='final_approval', kind='role').pk).status_code, 200)

    def test_the_head_of_operations_cannot_be_left_as_the_only_first_approver(self):
        rows = Audience.objects.filter(service='ticket', purpose='first_approval')
        self.assertEqual(self.drop(rows.get(kind='department_manager').pk).status_code, 200)
        response = self.drop(rows.get(unit=self.sales).pk)
        self.assertEqual(response.status_code, 409)
        self.assertIn('cannot approve what they review', str(response.data))
        self.assertTrue(rows.get(unit=self.sales).is_active)

    def test_the_head_of_operations_backup(self):
        self.as_user(self.root)
        body = {'unit_id': self.operations.id, 'person_id': self.agent.id}
        self.assertEqual(self.client.post(f'{SETUP}/backups', body, format='json').status_code, 201)
        self.assertTrue(access.can_review(self.agent, 'ticket'))
        self.assertEqual(self.client.post(f'{SETUP}/backups', body, format='json').status_code, 409)
        wrong = {'unit_id': self.sales.id, 'person_id': self.agent.id}
        self.assertEqual(self.client.post(f'{SETUP}/backups', wrong, format='json').status_code, 400)
        backup = SupervisorBackup.objects.get()
        # With the head of Operations gone, the backup is the only reviewer left.
        self.ops_head.is_active = False
        self.ops_head.save()
        self.assertEqual(self.client.delete(f'{SETUP}/backups/{backup.pk}').status_code, 409)
        self.ops_head.is_active = True
        self.ops_head.save()
        self.assertEqual(self.client.delete(f'{SETUP}/backups/{backup.pk}').status_code, 200)
        self.assertFalse(access.can_review(self.agent, 'ticket'))
        self.assertEqual(AuditLog.objects.filter(action='SERVICE_REQUESTS_BACKUP_SET').count(), 2)

    def test_removed_accounts_are_no_longer_told(self):
        from service_requests import review

        self.assertIn(self.accountant, review.accounts())
        row = Audience.objects.get(service='ticket', purpose='close_day')
        self.add(services=list(Service.values), purpose='close_day', kind='person', person_id=self.outsider.id)
        self.assertEqual(self.drop(row.pk, every_service=True).status_code, 200)
        self.assertEqual(review.accounts(), [self.outsider])
