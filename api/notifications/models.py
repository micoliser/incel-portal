import uuid

from django.conf import settings
from django.db import models

from common.models import CreatedAtModel, TimeStampedModel


class Notification(CreatedAtModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    class Type(models.TextChoices):
        TASK_ASSIGNED = 'task_assigned', 'Task Assigned'
        TASK_STATUS_CHANGED = 'task_status_changed', 'Task Status Changed'
        TASK_COMMENT = 'task_comment', 'Task Comment'
        SUPPORT_SUBMITTED = 'support_request_submitted', 'Support Request Submitted'
        SUPPORT_ASSIGNED = 'support_request_assigned', 'Support Request Assigned'
        SUPPORT_STATUS_UPDATED = 'support_status_updated', 'Support Status Updated'
        SUPPORT_COMMENT = 'support_comment_added', 'Support Comment Added'
        SUPPORT_RESOLVED = 'support_request_resolved', 'Support Request Resolved'
        SUPPORT_CLOSED = 'support_request_closed', 'Support Request Closed'
        TODO_REMINDER = 'todo_reminder', 'To-Do Reminder'
        INVENTORY_ASSIGNED = 'inventory_assigned', 'Inventory Assigned'
        SUMMARY_SHARED = 'summary_shared', 'Summary Shared'
        CHAT_NUDGE = 'chat_nudge', 'Chat Invitation'
        SERVICE_REQUEST_SUBMITTED = 'service_request_submitted', 'Service Request Submitted'
        SERVICE_REQUEST_APPROVAL_NEEDED = 'service_request_approval_needed', 'Service Request Needs Approval'
        SERVICE_REQUEST_APPROVED = 'service_request_approved', 'Service Request Approved'
        SERVICE_REQUEST_REJECTED = 'service_request_rejected', 'Service Request Rejected'
        SERVICE_REQUEST_COMPLETED = 'service_request_completed', 'Service Request Completed'
        SERVICE_REQUEST_CANCELLED = 'service_request_cancelled', 'Service Request Cancelled'
        SERVICE_REQUEST_CHANGES_REQUESTED = 'service_request_changes_requested', 'Service Request Changes Requested'
        SERVICE_REQUEST_RESUBMITTED = 'service_request_resubmitted', 'Service Request Resubmitted'
        SERVICE_REQUEST_REOPENED = 'service_request_reopened', 'Service Request Reopened'
        SERVICE_REQUEST_DAY_REVIEWED = 'service_request_day_reviewed', 'Service Requests Day Reviewed'
        SERVICE_REQUEST_REVIEW_REMINDER = 'service_request_review_reminder', 'Service Requests Awaiting Review'
        SERVICE_REQUEST_VOIDED = 'service_request_voided', 'Service Request Voided'
        SERVICE_REQUEST_COMMENTED = 'service_request_commented', 'Service Request Comment'
        SERVICE_REQUEST_EDIT_REQUESTED = 'service_request_edit_requested', 'Service Request Edit Requested'
        SERVICE_REQUEST_EDIT_DECIDED = 'service_request_edit_decided', 'Service Request Edit Granted or Declined'
        SERVICE_REQUEST_EDITED = 'service_request_edited', 'Service Request Edited After Review'
        SERVICE_REQUEST_PAYMENT_REQUESTED = 'service_request_payment_requested', 'Service Request Payment Asked For'
        SERVICE_REQUEST_PAYMENT_DECIDED = 'service_request_payment_decided', 'Service Request Payment Granted or Declined'
        SERVICE_REQUEST_PAYMENT_ADDED = 'service_request_payment_added', 'Service Request Payment Added'
        SERVICE_REQUEST_UNPAID_BALANCES = 'service_request_unpaid_balances', 'Service Request Unpaid Balances'
        SERVICE_REQUEST_REFUND_TO_CHECK = 'service_request_refund_to_check', 'Service Request Refund To Check'
        SERVICE_REQUEST_REFUND_SENT_BACK = 'service_request_refund_sent_back', 'Service Request Refund Sent Back'
        SERVICE_REQUEST_REFUND_TO_PAY = 'service_request_refund_to_pay', 'Service Request Refund To Pay Out'
        SERVICE_REQUEST_REFUND_PAID_OUT = 'service_request_refund_paid_out', 'Service Request Refund Paid Out'
        # 2026-12-18: the head of Operations' review before the approvals, a
        # request sent back for changes, and a part payment due today.
        SERVICE_REQUEST_REVIEW_NEEDED = 'service_request_review_needed', 'Service Request Review Before Approval'
        SERVICE_REQUEST_SENT_BACK = 'service_request_sent_back', 'Service Request Sent Back'
        SERVICE_REQUEST_PAYMENT_DUE = 'service_request_payment_due', 'Service Request Payment Due'
        # Clients (2026-12-18): added, edited, imported, repaid.
        CLIENT_CREATED = 'client_created', 'Client Added'
        CLIENT_UPDATED = 'client_updated', 'Client Edited'
        CLIENTS_IMPORTED = 'clients_imported', 'Clients Imported'
        CLIENT_REPAYMENT = 'client_repayment', 'Client Repayment Recorded or Reversed'

    TYPE_CHOICES = Type.choices
    # The names the rest of the code uses (plain strings).
    TYPE_TASK_ASSIGNED = Type.TASK_ASSIGNED.value
    TYPE_TASK_STATUS_CHANGED = Type.TASK_STATUS_CHANGED.value
    TYPE_TASK_COMMENT = Type.TASK_COMMENT.value
    TYPE_SUPPORT_SUBMITTED = Type.SUPPORT_SUBMITTED.value
    TYPE_SUPPORT_ASSIGNED = Type.SUPPORT_ASSIGNED.value
    TYPE_SUPPORT_STATUS_UPDATED = Type.SUPPORT_STATUS_UPDATED.value
    TYPE_SUPPORT_COMMENT = Type.SUPPORT_COMMENT.value
    TYPE_SUPPORT_RESOLVED = Type.SUPPORT_RESOLVED.value
    TYPE_SUPPORT_CLOSED = Type.SUPPORT_CLOSED.value
    TYPE_TODO_REMINDER = Type.TODO_REMINDER.value
    TYPE_INVENTORY_ASSIGNED = Type.INVENTORY_ASSIGNED.value
    TYPE_SUMMARY_SHARED = Type.SUMMARY_SHARED.value
    TYPE_CHAT_NUDGE = Type.CHAT_NUDGE.value

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notifications_sent',
    )
    notification_type = models.CharField(max_length=64, choices=TYPE_CHOICES)
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    link_url = models.CharField(max_length=512, blank=True)
    payload_json = models.JSONField(default=dict, blank=True)
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.recipient.username}: {self.title}'


class PushSubscription(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='push_subscriptions',
    )
    endpoint = models.TextField()
    p256dh = models.TextField()
    auth = models.TextField()
    user_agent = models.CharField(max_length=512, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['-updated_at']
        constraints = [
            models.UniqueConstraint(
                fields=['endpoint'],
                name='notifications_unique_endpoint',
            )
        ]

    def __str__(self):
        return f'{self.user.username} push subscription'
