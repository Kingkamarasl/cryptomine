from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.utils.translation import gettext_lazy as _

from .models import (
    ErasureRequest,
    LoginEvent,
    SecurityEvent,
    TierLimit,
    TotpDevice,
    User,
    UserPreference,
    VerificationToken,
)


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    ordering = ("-created_at",)
    list_display = ("email", "display_name", "status", "kyc_tier", "country_of_residence", "is_exploring", "created_at")
    list_filter = ("status", "kyc_tier", "is_staff", "is_superuser", "is_exploring", "country_of_residence", "mfa_enabled")
    search_fields = ("email", "first_name", "last_name", "display_name", "phone", "referral_code")
    readonly_fields = (
        "last_login",
        "created_at",
        "updated_at",
        "email_verified_at",
        "phone_verified_at",
        "kyc_approved_at",
        "onboarded_at",
        "last_login_ip",
        "login_count",
        "risk_score",
    )
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (_("Profile"), {"fields": ("first_name", "last_name", "display_name", "phone")}),
        (
            _("Status & verification"),
            {
                "fields": (
                    "status",
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "kyc_tier",
                    "kyc_approved_at",
                    "kyc_expires_at",
                    "email_verified_at",
                    "phone_verified_at",
                    "mfa_enabled",
                    "mfa_required",
                    "withdrawal_lock_until",
                    "suspended_reason",
                )
            },
        ),
        (
            _("Jurisdiction"),
            {
                "fields": (
                    "country_of_residence",
                    "country_of_nationality",
                    "is_restricted_jurisdiction",
                )
            },
        ),
        (
            _("Onboarding"),
            {
                "fields": (
                    "is_exploring",
                    "onboarded_at",
                    "onboarding_step",
                    "tos_version_accepted",
                    "privacy_version_accepted",
                    "accepted_at",
                    "marketing_consent",
                )
            },
        ),
        (_("Referral"), {"fields": ("referral_code", "referred_by", "acquisition_source")}),
        (_("Risk"), {"fields": ("risk_score", "internal_notes", "groups", "user_permissions")}),
        (_("Meta"), {"fields": ("last_login", "last_login_ip", "login_count", "created_at", "updated_at"), "classes": ("collapse",)}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "password1", "password2", "status", "kyc_tier", "country_of_residence"),
            },
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("referred_by")


@admin.register(TierLimit)
class TierLimitAdmin(admin.ModelAdmin):
    list_display = (
        "tier",
        "label",
        "deposit_cap_eur",
        "daily_withdraw_limit_eur",
        "rent_enabled",
        "withdraw_enabled",
        "is_active",
    )
    list_editable = ("is_active",)
    fieldsets = (
        (None, {"fields": ("tier", "label", "description", "is_active")}),
        ("Limits", {"fields": ("deposit_cap_eur", "single_withdraw_limit_eur", "daily_withdraw_limit_eur", "monthly_withdraw_limit_eur")}),
        (
            "Privileges",
            {"fields": ("rent_enabled", "withdraw_enabled", "upgrade_enabled")},
        ),
        (
            "Requirements",
            {
                "fields": (
                    "requires_email_verification",
                    "requires_phone_verification",
                    "requires_identity_document",
                    "requires_liveness_check",
                    "requires_proof_of_address",
                    "requires_source_of_funds",
                    "requires_enhanced_due_diligence",
                )
            },
        ),
    )


class ReadOnlyAuditMixin:
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LoginEvent)
class LoginEventAdmin(ReadOnlyAuditMixin, admin.ModelAdmin):
    list_display = ("created_at", "event_type", "success", "email_attempted", "user", "ip_address", "ip_country", "mfa_used")
    list_filter = ("event_type", "success", "mfa_used", "ip_country")
    search_fields = ("email_attempted", "user__email", "ip_address")
    date_hierarchy = "created_at"


@admin.register(SecurityEvent)
class SecurityEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event_type", "severity", "user", "resolved", "ip_address")
    list_filter = ("event_type", "severity", "resolved")
    search_fields = ("user__email", "description", "ip_address")
    date_hierarchy = "created_at"
    readonly_fields = ("created_at", "updated_at")
    actions = ("mark_resolved",)

    @admin.action(description="Mark selected events resolved")
    def mark_resolved(self, request, queryset):
        from django.utils import timezone

        queryset.update(resolved=True, resolved_at=timezone.now(), resolved_by=request.user)


@admin.register(ErasureRequest)
class ErasureRequestAdmin(admin.ModelAdmin):
    list_display = ("requested_at", "user", "status", "response_due_at", "identity_verified")
    list_filter = ("status", "identity_verified")
    search_fields = ("user__email",)
    date_hierarchy = "requested_at"
    readonly_fields = ("requested_at", "created_at", "updated_at")


@admin.register(VerificationToken)
class VerificationTokenAdmin(ReadOnlyAuditMixin, admin.ModelAdmin):
    list_display = ("created_at", "user", "purpose", "channel", "destination", "expires_at", "consumed_at", "attempts")
    list_filter = ("purpose", "channel")
    search_fields = ("user__email", "destination")

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


@admin.register(TotpDevice)
class TotpDeviceAdmin(admin.ModelAdmin):
    list_display = ("user", "name", "is_primary", "confirmed_at", "last_used_at", "use_count")
    search_fields = ("user__email", "name")
    readonly_fields = ("secret_encrypted", "created_at", "updated_at")

    def has_add_permission(self, request):
        # 2FA enrolment must go through the verified user flow.
        return False


@admin.register(UserPreference)
class UserPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "locale", "timezone", "theme", "display_currency")
    search_fields = ("user__email",)
