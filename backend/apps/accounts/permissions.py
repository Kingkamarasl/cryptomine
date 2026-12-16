"""Permission classes.

Tier gating is data-driven: a view declares `required_tier` and `HasTier`
compares it against the tier the `TierLimit` table says the user has earned. The
privileges themselves (can rent, can withdraw) are also read from `TierLimit`
rather than hardcoded, so compliance can change a limit without a deploy.
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import TierLimit, UserStatus


class IsAccountActive(BasePermission):
    """Rejects disabled, suspended, frozen, banned and closed accounts.

    `is_active` alone is not enough: graduated restrictions live in `status`, and
    a frozen account must keep being able to sign in to see why.
    """

    message = "This account is not able to perform that action."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if not user.is_active:
            return False
        return user.status in (UserStatus.PENDING, UserStatus.ACTIVE)


class HasTier(BasePermission):
    """Requires `view.required_tier` (default 0) or higher."""

    message = "Your verification tier is not high enough for this action."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        required = getattr(view, "required_tier", 0)
        return int(user.kyc_tier) >= int(required)


class TierLimitAllows(BasePermission):
    """Checks a specific privilege flag on the user's `TierLimit` row.

    Views set `required_privilege` to one of `rent_enabled`,
    `withdraw_enabled` or `upgrade_enabled`. Reading the flag from the table
    means the API and the frontend stay in step with whatever compliance set.
    """

    message = "Your verification tier does not permit this action."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        privilege = getattr(view, "required_privilege", None)
        if not privilege:
            return True

        limit = TierLimit.objects.filter(tier=user.kyc_tier, is_active=True).first()
        if limit is None:
            return False
        return bool(getattr(limit, privilege, False))


class IsOwnerOrStaff(BasePermission):
    """Object-level guard: the owner, or a staff member."""

    message = "You do not have access to this resource."

    def has_object_permission(self, request, view, obj) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_staff or user.is_superuser:
            return True
        owner = getattr(obj, "user", None) or getattr(obj, "owner_user", None)
        if owner is None and hasattr(obj, "pk") and obj.__class__.__name__ == "User":
            return obj.pk == user.pk
        return owner is not None and owner.pk == user.pk


class IsReadOnly(BasePermission):
    def has_permission(self, request, view) -> bool:
        return request.method in SAFE_METHODS


class IsComplianceReviewer(BasePermission):
    """Staff with permission to decide KYC cases.

    Separate from `is_staff` because the backoffice will expose non-compliance
    staff roles (fleet operations, support) who must not be able to approve
    identity documents.
    """

    message = "You are not authorised to review identity documents."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        return bool(user.is_staff and (user.is_superuser or user.groups.filter(name="compliance").exists()))
