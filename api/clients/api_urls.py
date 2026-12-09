from django.urls import include, path

from common.routers import ApiRouter

from .views_api import (
    CashClientImportConfirmView,
    CashClientImportListView,
    CashClientImportPreviewView,
    CashClientImportTemplateView,
    CashClientViewSet,
    CreditClientImportConfirmView,
    CreditClientImportListView,
    CreditClientImportPreviewView,
    CreditClientImportTemplateView,
    CreditClientViewSet,
    PeopleView,
)

router = ApiRouter()
router.register(r'clients', CreditClientViewSet, basename='credit-client')
router.register(r'cash-clients', CashClientViewSet, basename='cash-client')

urlpatterns = [
    # Before the router, so "imports" is never read as a client id.
    path('clients/people', PeopleView.as_view(), name='credit-client-people'),
    path('clients/imports', CreditClientImportListView.as_view(), name='credit-client-imports'),
    path('clients/imports/template', CreditClientImportTemplateView.as_view(), name='credit-client-import-template'),
    path('clients/imports/preview', CreditClientImportPreviewView.as_view(), name='credit-client-import-preview'),
    path('clients/imports/confirm', CreditClientImportConfirmView.as_view(), name='credit-client-import-confirm'),
    path('cash-clients/imports', CashClientImportListView.as_view(), name='cash-client-imports'),
    path('cash-clients/imports/template', CashClientImportTemplateView.as_view(), name='cash-client-import-template'),
    path('cash-clients/imports/preview', CashClientImportPreviewView.as_view(), name='cash-client-import-preview'),
    path('cash-clients/imports/confirm', CashClientImportConfirmView.as_view(), name='cash-client-import-confirm'),
    path('', include(router.urls)),
]
