from django.urls import include, path

from common.routers import ApiRouter

from .views_api import (
    EvidenceUploadUrlView,
    CustomExportView,
    ExportChoicesView,
    ExportPresetView,
    ExportPresetsView,
    ExportView,
    ReviewDayAllView,
    ReviewDaysView,
    ServiceRequestViewSet,
    SetupBackupsView,
    SetupBackupView,
    SetupGroupsView,
    SetupDepartmentView,
    SetupEmailGroupsView,
    SetupEmailGroupView,
    SetupGroupView,
    SetupRoleView,
    SetupUnitView,
    SetupView,
    SuggestionsView,
)

router = ApiRouter()
router.register(r'service-requests', ServiceRequestViewSet, basename='service-request')

urlpatterns = [
    path('service-requests/evidence-upload-url', EvidenceUploadUrlView.as_view(), name='service-request-evidence-upload-url'),
    path('service-requests/suggestions', SuggestionsView.as_view(), name='service-request-suggestions'),
    path('service-requests/export', ExportView.as_view(), name='service-request-export'),
    path('service-requests/export/choices', ExportChoicesView.as_view(), name='service-request-export-choices'),
    path('service-requests/export/custom', CustomExportView.as_view(), name='service-request-export-custom'),
    path('service-requests/export/presets', ExportPresetsView.as_view(), name='service-request-export-presets'),
    path(
        'service-requests/export/presets/<int:pk>', ExportPresetView.as_view(),
        name='service-request-export-preset',
    ),
    path('service-requests/review-days', ReviewDaysView.as_view(), name='service-request-review-days'),
    path('service-requests/review-days/<str:day>/review', ReviewDayAllView.as_view(), name='service-request-review-day-all'),
    path('service-requests/setup', SetupView.as_view(), name='service-request-setup'),
    path('service-requests/setup/groups', SetupGroupsView.as_view(), name='service-request-setup-groups'),
    path('service-requests/setup/groups/<uuid:pk>', SetupGroupView.as_view(), name='service-request-setup-group'),
    path('service-requests/setup/backups', SetupBackupsView.as_view(), name='service-request-setup-backups'),
    path('service-requests/setup/backups/<uuid:pk>', SetupBackupView.as_view(), name='service-request-setup-backup'),
    path('service-requests/setup/units/<uuid:pk>', SetupUnitView.as_view(), name='service-request-setup-unit'),
    path('service-requests/setup/departments/<uuid:pk>', SetupDepartmentView.as_view(), name='service-request-setup-department'),
    path('service-requests/setup/roles/<uuid:pk>', SetupRoleView.as_view(), name='service-request-setup-role'),
    path('service-requests/setup/email-groups', SetupEmailGroupsView.as_view(), name='service-request-setup-email-groups'),
    path('service-requests/setup/email-groups/<uuid:pk>', SetupEmailGroupView.as_view(), name='service-request-setup-email-group'),
    path('', include(router.urls)),
]
