from django.contrib.auth import get_user_model

from applications.models import InternalApplication
from organization.models import Department, Role

User = get_user_model()


def _clean_text(value, fallback='-'):
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _to_bool(value):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    return text in {'1', 'true', 'yes', 'y', 'on'}


def _humanize_token(value):
    text = _clean_text(value, fallback='')
    if not text:
        return ''
    return text.replace('_', ' ').strip().title()


def _lookup_user_email(user_id):
    if not user_id:
        return None

    user = User.objects.filter(id=user_id).only('email').first()
    return user.email if user else None


def _lookup_role_name(role_id, role_code=None):
    if role_id:
        role = Role.objects.filter(id=role_id).only('name').first()
        if role:
            return role.name

    if role_code:
        role = Role.objects.filter(code=role_code).only('name').first()
        if role:
            return role.name

    return _clean_text(role_code, fallback='Unknown role')


def _lookup_department_name(department_id):
    if not department_id:
        return None

    department = Department.objects.filter(id=department_id).only('name').first()
    return department.name if department else None


def _lookup_application_name(application_id):
    if not application_id:
        return None

    application = InternalApplication.objects.filter(id=application_id).only('name').first()
    return application.name if application else None


def _resolve_application_name(payload, target_type, target_id):
    from_payload = payload.get('application_name')
    if from_payload:
        return _clean_text(from_payload, fallback='this application')

    from_payload_id = _lookup_application_name(payload.get('application_id'))
    if from_payload_id:
        return from_payload_id

    target_type_text = _clean_text(target_type, fallback='').lower()
    if target_type_text in {'internalapplication', 'internal_application'} and target_id:
        from_target = _lookup_application_name(target_id)
        if from_target:
            return from_target

    return 'this application'


def action_label(action):
    labels = {
        'APPLICATION_OPEN_GRANTED': 'Application Opened',
        'APPLICATION_OPEN_DENIED': 'Application Access Denied',
        'ADMIN_APPLICATION_CREATED': 'Application Created',
        'ADMIN_APPLICATION_UPDATED': 'Application Updated',
        'ADMIN_APPLICATION_SOFT_DELETED': 'Application Deleted',
        'ADMIN_APPLICATION_DEPARTMENTS_UPDATED': 'Application Departments Updated',
        'ADMIN_APPLICATION_OVERRIDE_UPSERTED': 'Application Access Override Updated',
        'ADMIN_APPLICATION_OVERRIDE_DELETED': 'Application Access Override Deleted',
        'AUTH_LOGIN_FAILED': 'Login Failed',
        'AUTH_LOGIN_SUCCESS': 'Login Succeeded',
        'AUTH_LOGOUT': 'Logged Out',
        'AUTH_PASSWORD_CHANGE_FAILED': 'Password Change Failed',
        'AUTH_PASSWORD_CHANGED': 'Password Changed',
        'ADMIN_USER_CREATED': 'User Created',
        'ADMIN_USER_PASSWORD_RESET': 'User Password Reset',
        'ADMIN_USER_UPDATED': 'User Updated',
        'ADMIN_USER_ROLE_UPDATED': 'User Role Updated',
        'ADMIN_USER_DEPARTMENT_UPDATED': 'User Department Updated',
        'ADMIN_USER_STATUS_UPDATED': 'User Status Updated',
        'TASK_CREATED': 'Task Created',
        'TASK_STATUS_CHANGED': 'Task Status Changed',
        'TASK_RECURRING_SCHEDULE_CREATED': 'Recurring Task Schedule Created',
        'TASK_RECURRING_SCHEDULE_UPDATED': 'Recurring Task Schedule Updated',
        'TASK_RECURRING_SCHEDULE_ENDED': 'Recurring Task Schedule Ended',
        'TASK_RECURRING_SCHEDULE_PAUSED': 'Recurring Task Schedule Paused',
        'TASK_RECURRING_SCHEDULE_RESUMED': 'Recurring Task Schedule Resumed',
    }
    if action in labels:
        return labels[action]
    return _humanize_token(action) or 'Activity Logged'


def target_label(target_type, target_id):
    target = _humanize_token(target_type)
    if not target and target_id:
        return f'Object ({target_id})'
    if not target:
        return 'System'
    if target_id:
        return f'{target} ({target_id})'
    return target


def build_message(action, metadata, target_type='', target_id=''):
    payload = metadata if isinstance(metadata, dict) else {}

    email = _clean_text(payload.get('email'), fallback='this account')
    application_name = _resolve_application_name(payload, target_type, target_id)
    reason = _clean_text(payload.get('reason'), fallback='')
    title = _clean_text(payload.get('title'), fallback='this task')
    user_email = _clean_text(
        payload.get('user_email') or _lookup_user_email(payload.get('user_id')),
        fallback='this user',
    )
    role_name = _clean_text(
        payload.get('role_name') or _lookup_role_name(payload.get('role_id'), payload.get('role_code')),
        fallback='Unknown role',
    )
    department_name = _clean_text(
        payload.get('department_name') or _lookup_department_name(payload.get('department_id')),
        fallback='Unknown department',
    )

    if action == 'AUTH_LOGIN_FAILED':
        if reason == 'disabled_account':
            return f'Login failed for {email} because the account is disabled.'
        return f'Login failed for {email}.'

    if action == 'AUTH_LOGIN_SUCCESS':
        return 'User logged in successfully.'

    if action == 'AUTH_LOGOUT':
        return 'User logged out.'

    if action == 'AUTH_PASSWORD_CHANGE_FAILED':
        if reason == 'incorrect_old_password':
            return 'Password change failed because the old password was incorrect.'
        return 'Password change failed.'

    if action == 'AUTH_PASSWORD_CHANGED':
        return 'Password was changed successfully.'

    if action == 'ADMIN_USER_CREATED':
        return f'Admin created user {email} with role {role_name} in department {department_name}.'

    if action == 'ADMIN_USER_PASSWORD_RESET':
        return f'Admin reset the password for {email}.'

    if action == 'ADMIN_USER_UPDATED':
        return f'Admin updated user {email}.'

    if action == 'ADMIN_USER_ROLE_UPDATED':
        return f'Admin changed a user role to {role_name}.'

    if action == 'ADMIN_USER_DEPARTMENT_UPDATED':
        return f'Admin changed a user department to {department_name}.'

    if action == 'ADMIN_USER_STATUS_UPDATED':
        status_value = 'enabled' if _to_bool(payload.get('is_active')) else 'disabled'
        return f'Admin {status_value} user account {email}.'

    if action == 'APPLICATION_OPEN_GRANTED':
        reason_text = f' Reason: {reason}.' if reason else ''
        return f'Application access was granted.{reason_text}'

    if action == 'APPLICATION_OPEN_DENIED':
        reason_text = f' Reason: {reason}.' if reason else ''
        return f'Application access was denied.{reason_text}'

    if action == 'ADMIN_APPLICATION_CREATED':
        return f'Admin created application {application_name}.'

    if action == 'ADMIN_APPLICATION_UPDATED':
        return f'Admin updated application {application_name}.'

    if action == 'ADMIN_APPLICATION_SOFT_DELETED':
        return 'Admin deleted an application.'

    if action == 'ADMIN_APPLICATION_DEPARTMENTS_UPDATED':
        return 'Admin updated application department access.'

    if action == 'ADMIN_APPLICATION_OVERRIDE_UPSERTED':
        effect = _clean_text(payload.get('effect'), fallback='')
        if effect.upper() == 'ALLOW':
            return f'Admin granted access to {application_name} for {user_email}.'
        if effect.upper() == 'DENY':
            return f'Admin denied access to {application_name} for {user_email}.'
        return f'Admin updated access override for {user_email} on {application_name}.'

    if action == 'ADMIN_APPLICATION_OVERRIDE_DELETED':
        return 'Admin removed an application override.'

    if action == 'TASK_CREATED':
        priority = _clean_text(payload.get('priority'), fallback='unspecified')
        return f'Task "{title}" was created with {priority} priority.'

    if action == 'TASK_STATUS_CHANGED':
        old_status = _humanize_token(payload.get('old_status')) or 'Unknown'
        new_status = _humanize_token(payload.get('new_status')) or 'Unknown'
        return f'Task status changed from {old_status} to {new_status}.'

    if action == 'TASK_RECURRING_SCHEDULE_CREATED':
        return f'Recurring schedule for task "{title}" was created.'

    if action == 'TASK_RECURRING_SCHEDULE_UPDATED':
        return f'Recurring schedule for task "{title}" was updated.'

    if action == 'TASK_RECURRING_SCHEDULE_ENDED':
        return f'Recurring schedule for task "{title}" was ended.'

    if action == 'TASK_RECURRING_SCHEDULE_PAUSED':
        return f'Recurring schedule for task "{title}" was paused.'

    if action == 'TASK_RECURRING_SCHEDULE_RESUMED':
        return f'Recurring schedule for task "{title}" was resumed.'

    if action == 'INVENTORY_ITEM_CREATED':
        item_name = _clean_text(payload.get('name'), fallback='an inventory item')
        return f'Admin created inventory item: {item_name}.'

    if action == 'INVENTORY_ITEM_UPDATED':
        item_name = _clean_text(payload.get('name'), fallback='an inventory item')
        return f'Admin updated inventory item: {item_name}.'

    if action == 'INVENTORY_ITEM_DELETED':
        item_name = _clean_text(payload.get('name'), fallback='an inventory item')
        return f'Admin deleted inventory item: {item_name}.'

    if action == 'INVENTORY_ITEM_ASSIGNED':
        item_name = _clean_text(payload.get('name'), fallback='an inventory item')
        assigned_to = _clean_text(payload.get('assigned_to'), fallback='a user')
        return f'Admin assigned {item_name} to {assigned_to}.'

    if action == 'INVENTORY_ITEM_RETURNED':
        item_name = _clean_text(payload.get('name'), fallback='an inventory item')
        returned_by = _clean_text(payload.get('returned_by_user'), fallback='a user')
        return f'Admin marked {item_name} as returned by {returned_by}.'

    if action in ('SERVICE_REQUESTS_DAY_REVIEWED', 'SERVICE_REQUESTS_DAY_CLOSED'):
        day = _clean_text(payload.get('day'), fallback='a day')
        count = payload.get('count')
        what = 'reviewed all' if action == 'SERVICE_REQUESTS_DAY_REVIEWED' else 'closed the day with'
        return f'Service requests of {day}: {what} {count} transaction{"" if count == 1 else "s"}.'

    if action.startswith('SERVICE_REQUESTS_EXPORT_PRESET_'):
        name = _clean_text(payload.get('name'), fallback='an export preset')
        what = {'SAVED': 'Saved', 'CHANGED': 'Changed', 'DELETED': 'Deleted'}.get(action.rsplit('_', 1)[-1], 'Changed')
        return f'{what} the export preset "{name}".'

    if action in ('SERVICE_REQUESTS_STAGE_GROUP_ADDED', 'SERVICE_REQUESTS_STAGE_GROUP_REMOVED'):
        group = _clean_text(payload.get('group'), fallback='A group')
        stage = _clean_text(payload.get('stage'), fallback='a stage')
        service = _clean_text(payload.get('service'), fallback='service')
        done = 'was added to' if action.endswith('_ADDED') else 'was removed from'
        return f'{group} {done} "{stage}" for {service.lower()} requests.'

    if action == 'SERVICE_REQUESTS_SETTING_CHANGED':
        setting = _clean_text(payload.get('setting'), fallback='A setting')
        target = _clean_text(payload.get('target'), fallback='a record')
        after = _clean_text(payload.get('after'), fallback='nothing')
        before = payload.get('before')
        changed = f'from "{before}" to "{after}"' if before else f'to "{after}"'
        return f'"{setting}" was set {changed} for {target}.'

    if action == 'SERVICE_REQUESTS_BACKUP_SET':
        person = _clean_text(payload.get('person'), fallback='Someone')
        unit = _clean_text(payload.get('unit'), fallback='a unit')
        state = 'stands in' if payload.get('is_active') else 'no longer stands in'
        return f'{person} {state} for the supervisor of {unit} on service requests.'

    if action == 'SERVICE_REQUESTS_EXPORTED':
        start = _clean_text(payload.get('start'), fallback='a day')
        end = _clean_text(payload.get('end'), fallback=start)
        count = payload.get('count')
        days = f'all time (to {end})' if payload.get('all_time') else start if start == end else f'{start} to {end}'
        if payload.get('own_clients'):
            return f'Exported {count} service request{"" if count == 1 else "s"} of their own clients, submitted {days}.'
        if payload.get('scope') == 'all':
            return f'Exported {count} service request{"" if count == 1 else "s"} of every status, submitted {days}.'
        return f'Exported {count} reviewed service request transaction{"" if count == 1 else "s"} of {days}.'

    if action.startswith('SERVICE_REQUEST_'):
        reference = _clean_text(payload.get('reference'), fallback='A service request')
        verb = {
            'SERVICE_REQUEST_SUBMITTED': 'was submitted',
            'SERVICE_REQUEST_APPROVED': 'was approved' + (' (first approval)' if payload.get('stage') == 'first' else ''),
            'SERVICE_REQUEST_REJECTED': 'was rejected',
            'SERVICE_REQUEST_COMPLETED': 'was marked completed',
            'SERVICE_REQUEST_CANCELLED': 'was cancelled',
            'SERVICE_REQUEST_REVIEWED': 'was reviewed',
            'SERVICE_REQUEST_CHANGES_REQUESTED': (
                'was reopened for changes' if payload.get('reopened') else 'was sent back for changes'
            ),
            'SERVICE_REQUEST_RESUBMITTED': 'was changed and resubmitted',
            'SERVICE_REQUEST_VOIDED': 'was voided',
            'SERVICE_REQUEST_COMMENTED': 'was commented on',
            'SERVICE_REQUEST_EDIT_REQUESTED': 'had an edit requested',
            'SERVICE_REQUEST_EDIT_GRANTED': 'had an edit granted',
            'SERVICE_REQUEST_EDIT_DECLINED': 'had an edit declined',
            'SERVICE_REQUEST_EDITED': 'was edited after review',
            'SERVICE_REQUEST_PAYMENT_REQUESTED': 'had a later payment asked for',
            'SERVICE_REQUEST_PAYMENT_GRANTED': 'had a later payment granted',
            'SERVICE_REQUEST_PAYMENT_DECLINED': 'had a later payment declined',
            'SERVICE_REQUEST_PAYMENT_ADDED': 'had a payment added',
            'SERVICE_REQUEST_PAYMENT_CONFIRMED': 'had a payment confirmed as received',
            'SERVICE_REQUEST_PAYMENT_NOT_RECEIVED': 'had a payment marked not received',
            'SERVICE_REQUEST_REFUND_RECOMMENDED': 'was recommended to the ED by Internal Control',
            'SERVICE_REQUEST_REFUND_SENT_BACK': 'was sent back by Internal Control',
            'SERVICE_REQUEST_REVIEW_PASSED': 'was reviewed and sent for approval',
            'SERVICE_REQUEST_SENT_BACK': 'was sent back for changes',
            'SERVICE_REQUEST_REFUND_PAID_OUT': 'was paid out',
            'SERVICE_REQUEST_REFUND_STATUS_CHANGED': (
                'is now ' + _humanize_token(payload.get('refund_status') or 'not refunded').lower()
                + (f' (by {payload.get("refund_reference")})' if payload.get('refund_reference') else '')
            ),
        }.get(action, 'changed')
        message = f'{reference} {verb}: {_clean_text(payload.get("title"), fallback="")}'.rstrip(': ') + '.'
        moved = payload.get('utilization')
        if isinstance(moved, dict) and moved.get('before') is not None:
            message += (
                f' Client credit utilization {_clean_text(moved.get("currency"), fallback="")} '
                f'{_clean_text(moved.get("before"), "")} → {_clean_text(moved.get("after"), "")}.'
            )
        return message

    if action in ('CREDIT_CLIENT_CREATED', 'CASH_CLIENT_CREATED'):
        kind = 'Cash' if action.startswith('CASH') else 'Credit'
        return f'{kind} client added: {_clean_text(payload.get("name"), fallback="a client")}.'

    if action in ('CREDIT_CLIENT_UPDATED', 'CASH_CLIENT_UPDATED'):
        kind = 'Cash' if action.startswith('CASH') else 'Credit'
        changes = payload.get('changes') or {}
        fields = ', '.join(_humanize_token(field).lower() for field in changes) if isinstance(changes, dict) else ''
        name = _clean_text(payload.get('name'), fallback='a client')
        return f'{kind} client {name} updated' + (f' ({fields}).' if fields else '.')

    if action in ('CREDIT_CLIENT_REPAYMENT_RECORDED', 'CREDIT_CLIENT_REPAYMENT_REVERSED'):
        name = _clean_text(payload.get('name'), fallback='a client')
        amount = f'{_clean_text(payload.get("currency"), fallback="")} {_clean_text(payload.get("amount"), "")}'.strip()
        if action.endswith('REVERSED'):
            return f'Repayment of {amount} by {name} reversed: {_clean_text(payload.get("reason"), fallback="")}'.rstrip(': ') + '.'
        return f'Repayment of {amount} by {name} recorded (paid {_clean_text(payload.get("paid_on"), "")}).'

    if action in ('CREDIT_CLIENTS_IMPORTED', 'CASH_CLIENTS_IMPORTED'):
        kind = 'Cash' if action.startswith('CASH') else 'Credit'
        return (
            f'{kind} clients imported from {_clean_text(payload.get("file_name"), fallback="a file")}: '
            f'{_clean_text(payload.get("created"), "0")} added, {_clean_text(payload.get("updated"), "0")} updated, '
            f'{_clean_text(payload.get("rejected"), "0")} rejected.'
        )

    label = action_label(action)
    target = target_label(target_type, target_id)
    return f'{label} on {target}.'
