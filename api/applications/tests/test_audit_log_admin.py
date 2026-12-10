"""The audit log cannot be added to, changed or deleted in Django admin, by a
superuser either (2026-12-10, Internal Control's requirement)."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from applications.models import AuditLog


# Admin pages render without the collected-static manifest the deploy builds.
PLAIN_STATIC = {**settings.STORAGES, 'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}}


@override_settings(STORAGES=PLAIN_STATIC)
class AuditLogAdminTests(TestCase):
    def setUp(self):
        self.root = get_user_model().objects.create_superuser(username='root', email='root@example.com', password='x')
        self.client.force_login(self.root)
        self.entry = AuditLog.objects.create(action='SERVICE_REQUEST_APPROVED', target_type='service_request')

    def test_entries_can_be_read(self):
        self.assertEqual(self.client.get(reverse('admin:applications_auditlog_changelist')).status_code, 200)
        page = self.client.get(reverse('admin:applications_auditlog_change', args=[self.entry.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="_save"')

    def test_entries_cannot_be_added_changed_or_deleted(self):
        self.assertEqual(self.client.get(reverse('admin:applications_auditlog_add')).status_code, 403)
        self.client.post(
            reverse('admin:applications_auditlog_change', args=[self.entry.pk]),
            {'action': 'CHANGED', 'target_type': 'x', 'target_id': '', 'metadata_json': 'null'},
        )
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.action, 'SERVICE_REQUEST_APPROVED')
        self.assertEqual(
            self.client.post(reverse('admin:applications_auditlog_delete', args=[self.entry.pk]), {'post': 'yes'}).status_code,
            403,
        )
        self.client.post(
            reverse('admin:applications_auditlog_changelist'),
            {'action': 'delete_selected', '_selected_action': [self.entry.pk], 'post': 'yes'},
        )
        self.assertTrue(AuditLog.objects.filter(pk=self.entry.pk).exists())
