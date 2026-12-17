"""Role-based DRF permission classes aligned 1:1 with CustomUser CRM capabilities."""
from rest_framework.permissions import BasePermission, SAFE_METHODS


class TenantUserPermission(BasePermission):
    """Base permission requiring authenticated active tenant user."""

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        return bool(user and user.is_authenticated and getattr(request, 'tenant', None) is not None)


class CanManageHajis(TenantUserPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS:
            return True
        if request.method == 'DELETE':
            return request.user.can_delete_hajis
        return request.user.can_manage_hajis


class CanManageOperations(TenantUserPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS:
            return True
        return request.user.can_manage_operations


class CanManagePayments(TenantUserPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS:
            return True
        return request.user.can_manage_payments


class CanManageAgents(TenantUserPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS:
            return request.user.can_view_agents
        return request.user.can_manage_agents


class CanManagePackages(TenantUserPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS:
            return True
        return request.user.can_manage_packages


class CanManageAgreements(TenantUserPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS:
            return request.user.can_view_agreements
        if request.method == 'DELETE':
            return request.user.can_delete_agreements
        return request.user.can_manage_agreements


class CanVerifyWelcomeKit(TenantUserPermission):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.can_verify_welcome_kit


class CanViewReports(TenantUserPermission):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.can_view_reports


class CanManageSettings(TenantUserPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS:
            return True
        return request.user.can_manage_settings


class CanBulkImport(TenantUserPermission):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.can_bulk_import
