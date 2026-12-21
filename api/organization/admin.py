from django.contrib import admin

from service_requests.setup_access import AuditedSettingsAdmin

from .models import Department, Role, Team, Unit


@admin.register(Role)
class RoleAdmin(AuditedSettingsAdmin, admin.ModelAdmin):
    list_display = ('name', 'code', 'has_global_access', 'is_active', 'updated_at')
    list_filter = ('has_global_access', 'is_active')
    search_fields = ('name', 'code')


@admin.register(Department)
class DepartmentAdmin(AuditedSettingsAdmin, admin.ModelAdmin):
    list_display = ('name', 'code', 'line_manager', 'is_active', 'updated_at')
    list_filter = ('is_active', 'manager_views_credit_clients')
    search_fields = ('name', 'code')


@admin.register(Unit)
class UnitAdmin(AuditedSettingsAdmin, admin.ModelAdmin):
    list_display = (
        'name', 'code', 'department', 'supervisor', 'credit_client_access', 'cash_client_access',
        'provides_relationship_managers', 'is_active', 'updated_at',
    )
    list_filter = (
        'is_active', 'credit_client_access', 'cash_client_access', 'provides_relationship_managers', 'department',
    )
    search_fields = ('name', 'code')


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'unit', 'team_lead', 'is_active', 'updated_at')
    list_filter = ('is_active', 'unit')
    search_fields = ('name', 'code')
