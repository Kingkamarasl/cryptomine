from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsStaff(BasePermission):
    """Control-panel access, with mandatory MFA for mutating operations.

    Staff may sign in and complete MFA enrolment from the Security tab, but a
    state-changing request (money movement, role changes, KYC decisions, setting
    changes) requires an enrolled second factor. Views that must bootstrap MFA
    can set ``allow_without_mfa = True`` explicitly.
    """

    message = "Staff access is required."

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated and (user.is_staff or user.is_superuser)):
            return False

        if (
            request.method not in SAFE_METHODS
            and not user.mfa_enabled
            and not getattr(view, "allow_without_mfa", False)
        ):
            self.message = "Staff two-factor authentication is required for this action."
            return False
        return True


class IsComplianceReviewer(BasePermission):
    message = "A compliance reviewer role is required."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if not (user.is_superuser or (user.is_staff and user.groups.filter(name="compliance").exists())):
            return False
        if (
            request.method not in SAFE_METHODS
            and not user.mfa_enabled
            and not getattr(view, "allow_without_mfa", False)
        ):
            self.message = "Staff two-factor authentication is required for this action."
            return False
        return True
