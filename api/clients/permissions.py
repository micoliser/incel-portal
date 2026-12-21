"""Who may see and manage credit clients.

Rights come from organization records, not from names or codes:
- a unit's `credit_client_access` gives its members view or manage rights
  ("supervisor_manages": members view, the unit's supervisor manages;
  "supervisor_views": only the unit's supervisor views, members get nothing);
- a department's `manager_views_credit_clients` lets its line manager view;
- global access (ED, MD and superusers) can always view; superusers can also manage;
- whoever records repayments (Tourism Accounts) can view, however they were named (2026-12-21).

Salespeople with none of these rights open their own clients only, read only
(2026-12-21): the ones that name them as the relationship manager.
"""

from rest_framework.permissions import BasePermission

from common.permissions import has_global_access


def _profile(user):
    if not user or not user.is_authenticated or not user.is_active:
        return None
    return getattr(user, 'staff_profile', None)


def client_rights(user, *, involved=None):
    """Every client right at once, in at most three queries (the `/me` page asks
    for all four): {'view', 'manage', 'view_cash', 'manage_cash'}. `involved`: the
    user's service request audiences, if already worked out."""
    rights = dict.fromkeys(('view', 'manage', 'view_cash', 'manage_cash'), False)
    if not user or not user.is_authenticated or not user.is_active:
        return rights
    if user.is_superuser:
        return dict.fromkeys(rights, True)
    from organization.models import Department, Unit
    from service_requests import access

    Access = Unit.CreditClientAccess
    profile = _profile(user)
    unit = profile.unit if profile and profile.is_active else None
    unit = unit if unit and unit.is_active else None
    # "Supervisor views" gives the members nothing.
    credit_access = unit.credit_client_access if unit and unit.credit_client_access != Access.SUPERVISOR_VIEWS else ''
    cash_access = unit.cash_client_access if unit and unit.cash_client_access != Access.SUPERVISOR_VIEWS else ''
    # The units this user supervises (a leader is always a member).
    supervised = list(Unit.objects.filter(supervisor=user, is_active=True).values_list(
        'credit_client_access', 'cash_client_access',
    ))
    rights['manage'] = credit_access == Access.MANAGE or any(
        credit == Access.SUPERVISOR_MANAGES for credit, _cash in supervised
    )
    rights['view'] = (
        rights['manage'] or has_global_access(user) or bool(credit_access)
        or any(credit == Access.SUPERVISOR_VIEWS for credit, _cash in supervised)
        or bool(profile and profile.is_active and Department.objects.filter(
            line_manager=user, is_active=True, manager_views_credit_clients=True,
        ).exists())
        or access.can_pay_out(user, involved=involved)
    )
    rights['manage_cash'] = rights['manage'] or cash_access == Access.MANAGE or any(
        cash == Access.SUPERVISOR_MANAGES for _credit, cash in supervised
    )
    rights['view_cash'] = (
        rights['view'] or rights['manage_cash'] or bool(cash_access)
        or any(cash == Access.SUPERVISOR_VIEWS for _credit, cash in supervised)
    )
    return rights


def can_manage_clients(user):
    return client_rights(user)['manage']


def can_view_clients(user):
    return client_rights(user)['view']


def is_salesperson(user):
    """Whether the user can be a relationship manager, so has clients of their own."""
    from service_requests import access

    return access.is_salesperson(user)


class CanOpenClients(BasePermission):
    """Viewers may read; salespeople may read their own clients (the view leaves
    out the rest); only managers may write."""

    def has_permission(self, request, _view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return can_view_clients(request.user) or is_salesperson(request.user)
        return can_manage_clients(request.user)


class CanViewOrManageClients(BasePermission):
    """Viewers may read; only managers may write."""

    def has_permission(self, request, _view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return can_view_clients(request.user)
        return can_manage_clients(request.user)


class CanManageClients(BasePermission):
    def has_permission(self, request, _view):
        return can_manage_clients(request.user)


# Cash clients (2026-12-09) ---------------------------------------------------
#
# A unit's `cash_client_access` works like `credit_client_access`, and whoever
# can see or manage credit clients can also see or manage cash clients.
# Whoever submits service requests can search them (to pick one on a request).

def can_manage_cash_clients(user):
    return client_rights(user)['manage_cash']


def can_view_cash_clients(user):
    return client_rights(user)['view_cash']


def can_search_cash_clients(user):
    from service_requests import access

    return can_view_cash_clients(user) or access.can_submit(user)


class CanOpenCashClients(BasePermission):
    """As `CanOpenClients`, for cash clients; submitters read them all."""

    def has_permission(self, request, _view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return can_search_cash_clients(request.user) or is_salesperson(request.user)
        return can_manage_cash_clients(request.user)


class CanManageCashClients(BasePermission):
    def has_permission(self, request, _view):
        return can_manage_cash_clients(request.user)
