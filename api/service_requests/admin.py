from django.contrib import admin

from .models import (
    ApprovalDecision,
    Audience,
    EmailGroup,
    EvidenceFile,
    HotelDetails,
    OtherServiceDetails,
    PackageComponent,
    PackageDetails,
    PnrClaim,
    ReferenceCounter,
    RequestEvent,
    ReviewDay,
    SupervisorBackup,
    ServiceRequest,
    TicketDetails,
    VisaDetails,
)

from .setup_access import AuditedSettingsAdmin


@admin.register(Audience)
class AudienceAdmin(admin.ModelAdmin):
    """Who submits, views, is notified of and approves each service's requests.
    Superusers set most of this on the portal's Approval setup page."""

    list_display = ('service', 'purpose', 'kind', 'unit', 'department', 'role', 'person', 'is_main', 'is_active')
    list_filter = ('service', 'purpose', 'kind', 'is_active')
    autocomplete_fields = ('person',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        self._audit(request, obj, added=obj.is_active)

    def delete_model(self, request, obj):
        self._audit(request, obj, added=False)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self._audit(request, obj, added=False)
        super().delete_queryset(request, queryset)

    def _audit(self, request, obj, *, added):
        from audit.actions import AuditAction

        from . import setup

        setup.audit_group(
            AuditAction.SERVICE_REQUESTS_STAGE_GROUP_ADDED if added
            else AuditAction.SERVICE_REQUESTS_STAGE_GROUP_REMOVED,
            obj, user=request.user, request=request,
        )


@admin.register(EmailGroup)
class EmailGroupAdmin(AuditedSettingsAdmin, admin.ModelAdmin):
    """Shared mailboxes: a unit's people are emailed here instead of one by one.
    Superusers set these on the portal's Approval setup page too."""

    list_display = ('name', 'address', 'unit', 'every_request', 'is_active')
    list_filter = ('every_request', 'is_active')


@admin.register(SupervisorBackup)
class SupervisorBackupAdmin(admin.ModelAdmin):
    """Backups for a unit's supervisor (the head of Operations' backup): they
    review, send on or back, grant edits and payments, and approve wherever
    the supervisor does, at any time."""

    list_display = ('person', 'unit', 'is_active', 'updated_at')
    list_filter = ('is_active',)
    autocomplete_fields = ('person', 'unit')

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        from . import setup

        setup.audit_backup(obj, user=request.user, request=request)


class TicketDetailsInline(admin.StackedInline):
    model = TicketDetails
    can_delete = False
    extra = 0
    readonly_fields = [field.name for field in TicketDetails._meta.fields]


def _details_inline(details_model):
    return type(f'{details_model.__name__}Inline', (admin.StackedInline,), {
        'model': details_model, 'can_delete': False, 'extra': 0, 'max_num': 0,
        'readonly_fields': [field.name for field in details_model._meta.fields],
    })


class ComponentInline(admin.TabularInline):
    model = PackageComponent
    extra = 0
    can_delete = False
    max_num = 0
    readonly_fields = [field.name for field in PackageComponent._meta.fields]


class DecisionInline(admin.TabularInline):
    model = ApprovalDecision
    extra = 0
    can_delete = False
    readonly_fields = [field.name for field in ApprovalDecision._meta.fields]


@admin.register(ServiceRequest)
class ServiceRequestAdmin(admin.ModelAdmin):
    """Read-only: requests change only through the portal, so every change is recorded."""

    list_display = ('reference', 'title', 'status', 'review_status', 'review_day', 'payment_type', 'submitted_by', 'created_at')
    list_filter = ('service', 'status', 'review_status', 'payment_type', 'party_type')
    search_fields = ('reference', 'title', 'client_name', 'ticket__pnr')
    inlines = [
        TicketDetailsInline, _details_inline(VisaDetails), _details_inline(HotelDetails),
        _details_inline(OtherServiceDetails), _details_inline(PackageDetails), ComponentInline, DecisionInline,
    ]

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in ServiceRequest._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(RequestEvent)
class RequestEventAdmin(admin.ModelAdmin):
    list_display = ('request', 'action', 'actor', 'created_at')
    list_filter = ('action',)
    readonly_fields = [field.name for field in RequestEvent._meta.fields]


admin.site.register(ReferenceCounter)


@admin.register(ReviewDay)
class ReviewDayAdmin(admin.ModelAdmin):
    """Read-only: days are closed in the portal, so the close is audited."""

    list_display = ('day', 'reviewed_notice_at', 'closed_at', 'closed_by')
    readonly_fields = ('day', 'reviewed_notice_at', 'closed_at', 'closed_by')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PnrClaim)
class PnrClaimAdmin(admin.ModelAdmin):
    list_display = ('pnr', 'request')
    search_fields = ('pnr',)
    readonly_fields = ('pnr', 'request')


@admin.register(EvidenceFile)
class EvidenceFileAdmin(admin.ModelAdmin):
    """The second to fifth proof files of an upload. Read only: they change only through the forms."""

    list_display = ('request', 'kind', 'position', 'file_name', 'created_at')
    list_filter = ('kind',)
    search_fields = ('request__reference', 'file_name')
    readonly_fields = (
        'request', 'payment', 'kind', 'position', 'object_key', 'file_name', 'content_type', 'size', 'created_at',
    )

    def has_add_permission(self, request):
        return False
