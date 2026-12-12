from django.contrib import admin

from .models import (
    AcknowledgedAnnouncement,
    PlatformAnnouncement,
    PlatformSetting,
    StaffAction,
)


@admin.register(PlatformSetting)
class PlatformSettingAdmin(admin.ModelAdmin):
    list_display = ("key", "category", "display_value", "unit", "version", "last_changed_at", "last_changed_by", "is_sensitive", "requires_dual_authorisation")
    list_filter = ("category", "value_type", "is_sensitive", "requires_dual_authorisation", "is_active")
    search_fields = ("key", "description")
    readonly_fields = ("version", "last_changed_at", "last_changed_by", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("key", "category", "description", "value_type", "unit", "is_active")}),
        (
            "Value",
            {
                "fields": ("value", "is_sensitive"),
                "description": "Stored as a string and cast on read according to value_type.",
            },
        ),
        (
            "Change control",
            {
                "fields": (
                    "requires_dual_authorisation",
                    "editable_by_groups",
                    "pending_value",
                    "pending_requested_by",
                    "pending_requested_at",
                    "pending_reason",
                ),
                "description": "Dual-authorisation changes sit in pending_value until a second approver promotes them.",
            },
        ),
        ("Audit", {"fields": ("version", "last_changed_at", "last_changed_by", "change_reason")}),
    )

    @admin.display(description="Value")
    def display_value(self, obj) -> str:
        if obj.is_sensitive:
            return "••••••"
        return obj.value[:60]

    def has_delete_permission(self, request, obj=None):
        # Settings history is configuration audit evidence.
        return False


class AcknowledgedAnnouncementInline(admin.TabularInline):
    model = AcknowledgedAnnouncement
    extra = 0
    readonly_fields = ("user", "acknowledged_at", "ip_address")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(PlatformAnnouncement)
class PlatformAnnouncementAdmin(admin.ModelAdmin):
    list_display = ("title", "severity", "audience", "is_published", "pinned", "requires_acknowledgement", "publish_from", "publish_until", "live_flag")
    list_filter = ("severity", "audience", "is_published", "pinned", "requires_acknowledgement")
    search_fields = ("title", "body", "affected_algorithm")
    date_hierarchy = "publish_from"
    inlines = (AcknowledgedAnnouncementInline,)
    readonly_fields = ("created_at", "updated_at", "created_by")

    @admin.display(boolean=True, description="Live")
    def live_flag(self, obj) -> bool:
        return obj.is_live

    def save_model(self, request, obj, form, change):
        if not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(StaffAction)
class StaffActionAdmin(admin.ModelAdmin):
    """Append-only. No add, no edit, no delete - by anyone, including superusers.

    If this table were editable it would not be an audit trail.
    """

    list_display = (
        "performed_at",
        "actor",
        "category",
        "action",
        "target_model",
        "target_id",
        "requires_approval",
        "approved_by",
        "eur_impact",
    )
    list_filter = ("category", "action", "requires_approval")
    search_fields = ("actor__email", "action", "description", "reason", "target_id", "target_user__email")
    date_hierarchy = "performed_at"
    readonly_fields = tuple(f.name for f in StaffAction._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AcknowledgedAnnouncement)
class AcknowledgedAnnouncementAdmin(admin.ModelAdmin):
    list_display = ("acknowledged_at", "announcement", "user", "ip_address")
    search_fields = ("user__email", "announcement__title")
    date_hierarchy = "acknowledged_at"
    readonly_fields = ("created_at", "updated_at")
