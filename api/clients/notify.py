"""Who is told about clients (decided 2026-12-18, widened 2026-12-22).

Adding or editing a credit or cash client (by hand or by an import), and a
repayment or its reversal, tells Internal Control, Tourism Accounts, the ED and
the MD, the head of Operations, the head of Sales and the
Tourism line manager: in the portal, by push and by email. Adding, editing or a
repayment also tells the client's relationship manager and referrer (an edit
that changes them tells the old ones too). An import sends one summary, not one
notice per client, to the fixed group only. Emails go through the service
request email groups (service_requests/mailing.py): Internal Control,
Accounts at their shared mailboxes, everyone else at their own address (the
Operations mailbox is no longer used, 2026-12-22); never to whoever made the change.
"""
from django.contrib.auth import get_user_model
from django.db import transaction

from notifications.services import create_notification

User = get_user_model()

CREDIT = 'credit'
CASH = 'cash'


def _heads_of_operations():
    """The main reviewers: the head of Operations (2026-12-22, not their backup)."""
    from service_requests import review

    return set(review.main_reviewers())


def told(*clients, previous=()):
    """Internal Control (who recommend refunds), Tourism Accounts, the
    executives (roles with global access: the ED and the MD), the head of
    Operations (the main reviewers, not their backup), the head of Sales (the
    supervisor of each Sales unit), the line manager of the head of
    Operations' department (the Tourism line manager), and each client's
    relationship manager and referrer (`previous`: people an edit replaced)."""
    from service_requests import access, review
    from service_requests.models import Audience, Service

    people = set(access.users_for(Service.REFUND, Audience.Purpose.RECOMMEND)) | set(review.accounts())
    people |= set(User.objects.filter(
        staff_profile__role__has_global_access=True, staff_profile__role__is_active=True,
        staff_profile__is_active=True, is_active=True,
    ))
    heads_of_operations = _heads_of_operations()
    people |= heads_of_operations
    people |= set(User.objects.filter(
        managed_units__provides_relationship_managers=True, managed_units__is_active=True, is_active=True,
    ))
    for head in heads_of_operations:
        profile = getattr(head, 'staff_profile', None)
        department = profile.department if profile else None
        if department is not None and department.is_active and department.line_manager is not None:
            people.add(department.line_manager)
    for client in clients:
        people |= {client.relationship_manager, client.referrer}
    people |= set(previous)
    return {person for person in people if person is not None and person.is_active}


def link(kind, client_id=None):
    base = '/service-requests/clients' + ('/cash' if kind == CASH else '')
    return f'{base}/{client_id}' if client_id else base


def send(*, kind, notification_type, heading, title, body, actor, client=None, rows=(), people=None):
    """In the portal and by push to each person (not the actor), and one email
    per address. Runs after the change is saved."""
    from service_requests import mailing

    people = set(people if people is not None else told())
    path = link(kind, getattr(client, 'id', None))
    payload = {'kind': kind, 'client_id': str(client.id) if client else None}

    def deliver():
        for person in people:
            if actor is not None and person.pk == actor.pk:
                continue
            create_notification(
                recipient=person, actor=actor, notification_type=notification_type,
                title=title, body=body, link_url=path, payload=payload,
            )
        mailing.send(
            mailing.addresses(people, actor=actor), subject=f'{heading}: {title}',
            context={
                'title': title, 'rows': list(rows), 'heading': heading, 'message': body,
                'button_label': 'Open the client', 'link_url': mailing.portal_link(path),
            },
        )

    transaction.on_commit(deliver)


def _kind_label(kind):
    return 'Cash client' if kind == CASH else 'Credit client'


def _who(user):
    from common.users import display_name

    return display_name(user) if user else 'Someone'


def client_rows(client, kind):
    from .importer import HEADER_LABELS as FIELD_LABELS

    rows = [('Name', client.name)]
    if kind == CREDIT:
        rows += [
            ('Credit limit', f'{client.currency} {client.credit_limit:,.2f}'),
            ('Credit utilization', f'{client.currency} {client.credit_utilization:,.2f}'),
            ('Available balance', f'{client.currency} {client.available_balance:,.2f}'),
            ('Credit days', str(client.credit_days)),
        ]
    for field in ('tin', 'contact_person', 'phone', 'email', 'address'):
        value = getattr(client, field, '')
        if value:
            rows.append((FIELD_LABELS.get(field, field), value))
    rows.append(('Status', client.get_status_display()))
    return rows


def created(client, kind, actor):
    label = _kind_label(kind)
    send(
        kind=kind, notification_type='client_created', heading=f'{label} added', title=client.name,
        body=f'{_who(actor)} added the {label.lower()} {client.name}.', actor=actor, client=client,
        rows=client_rows(client, kind), people=told(client),
    )


def updated(client, kind, actor, changes, previous=()):
    """`previous`: the relationship manager and referrer before the edit."""
    from .importer import HEADER_LABELS as FIELD_LABELS

    label = _kind_label(kind)
    described = '; '.join(
        f'{FIELD_LABELS.get(field, field)}: {before or "(empty)"} → {after or "(empty)"}'
        for field, (before, after) in changes.items()
    )
    send(
        kind=kind, notification_type='client_updated', heading=f'{label} edited', title=client.name,
        body=f'{_who(actor)} edited the {label.lower()} {client.name}. {described}'[:1000], actor=actor,
        client=client,
        rows=[(FIELD_LABELS.get(field, field), f'{before or "(empty)"} → {after or "(empty)"}')
              for field, (before, after) in changes.items()],
        people=told(client, previous=previous),
    )


def imported(record, kind, actor):
    """One summary of an import: how many were added and updated, by name."""
    label = 'Cash clients' if kind == CASH else 'Credit clients'
    changes = list(record.changes.select_related('client').order_by('client__name'))
    added = [change.client.name for change in changes if not change.changes]
    edited = [change.client.name for change in changes if change.changes]
    body = (
        f'{_who(actor)} imported {record.file_name}: {record.created_count} added, '
        f'{record.updated_count} updated.'
    )
    rows = []
    if added:
        rows.append(('Added', ', '.join(added)))
    if edited:
        rows.append(('Updated', ', '.join(edited)))
    send(
        kind=kind, notification_type='clients_imported', heading=f'{label} imported', title=record.file_name,
        body=body, actor=actor, rows=rows,
    )


def repayment(entry, actor, *, reversed_=False):
    client = entry.client
    amount = f'{entry.currency} {entry.amount:,.2f}'
    people = told(client)
    if reversed_:
        heading = 'Repayment reversed'
        body = (
            f'{_who(actor)} reversed the repayment of {amount} by {client.name} (paid {entry.paid_on:%d %b %Y}): '
            f'{entry.reversal_reason}'
        )
    else:
        heading = 'Repayment recorded'
        body = f'{_who(actor)} recorded a repayment of {amount} by {client.name}, paid {entry.paid_on:%d %b %Y}.'
    rows = [
        ('Amount', amount), ('Paid on', f'{entry.paid_on:%d %b %Y}'),
        ('Credit limit', f'{client.currency} {client.credit_limit:,.2f}'),
        ('Credit utilization now', f'{client.currency} {client.credit_utilization:,.2f}'),
        ('Available balance now', f'{client.currency} {client.available_balance:,.2f}'),
    ]
    if entry.note:
        rows.append(('Note', entry.note))
    send(
        kind=CREDIT, notification_type='client_repayment', heading=heading, title=client.name, body=body,
        actor=actor, client=client, rows=rows, people=people,
    )
