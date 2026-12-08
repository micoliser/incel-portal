from django.urls import include, path

from common.routers import ApiRouter

from .views_api import (
    EvidenceUploadUrlView,
    ExportView,
    ReviewDayAllView,
    ReviewDayCloseView,
    ReviewDaysView,
    ServiceRequestViewSet,
    SuggestionsView,
)

router = ApiRouter()
router.register(r'service-requests', ServiceRequestViewSet, basename='service-request')

urlpatterns = [
    path('service-requests/evidence-upload-url', EvidenceUploadUrlView.as_view(), name='service-request-evidence-upload-url'),
    path('service-requests/suggestions', SuggestionsView.as_view(), name='service-request-suggestions'),
    path('service-requests/export', ExportView.as_view(), name='service-request-export'),
    path('service-requests/review-days', ReviewDaysView.as_view(), name='service-request-review-days'),
    path('service-requests/review-days/<str:day>/review', ReviewDayAllView.as_view(), name='service-request-review-day-all'),
    path('service-requests/review-days/<str:day>/close', ReviewDayCloseView.as_view(), name='service-request-review-day-close'),
    path('', include(router.urls)),
]
