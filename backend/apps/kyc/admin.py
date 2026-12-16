from django.contrib import admin
from django.utils import timezone

from .models import (
    CaseStatus,
    IdentityDocument,
    KycRefreshPolicy,
    LivenessCheck,
    ProcessingConsent,
    ReviewAction,
    ReviewActionType,
    SanctionsScreen,
    SourceOfFunds,
    VerificationCase,
)


class IdentityDocumentInline(admin.TabularInline):
    model = IdentityDocument
    extra = 0
    fields = (
        "document_type",
        "status",
        "front_image",
        "back_image",
        "issuing_country",
        "expiry_date",
        "file_sha256",
        "legal_hold",
        "retention_until",
    )
    readonly_fields = ("file_sha256", "document_number_hash", "created_at")


class LivenessCheckInline(admin.TabularInline):
    model = LivenessCheck
    extra = 0
    fields = ("status", "selfie_image", "match_score", "liveness_score", "provider", "attempts", "checked_at")
    readonly_fields = ("provider_payload", "biometric_template_stored")


class SanctionsScreenInline(admin.TabularInline):
    model = SanctionsScreen
    extra = 0
    fields = ("provider", "list_version", "query_name", "hit_count", "cleared", "screened_at", "adjudication_notes")
    readonly_fields = ("hits",)


class ReviewActionInline(admin.TabularInline):
    model = ReviewAction
    extra = 0
    readonly_fields = ("actor", "action", "comment", "previous_status", "new_status", "metadata", "created_at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(VerificationCase)
class VerificationCaseAdmin(admin.ModelAdmin):
    """The manual review queue.

    List filters are ordered so the default view is the actionable one: cases
    submitted and waiting. `review_due_at` drives the SLA; overdue cases sort to
    the top so CDD does not silently stall.
    """

    list_display = (
        "created_at",
        "user",
        "tier",
        "status",
        "risk_level",
        "is_pep",
        "assigned_to",
        "review_due_at",
        "overdue_flag",
        "decided_at",
    )
    list_filter = ("status", "tier", "risk_level", "is_pep", "is_sanctioned", "edd_required", "assigned_to")
    search_fields = ("user__email", "legal_name", "rejection_code", "reviewer_notes")
    date_hierarchy = "created_at"
    autocomplete_fields = ("user",)
    inlines = (IdentityDocumentInline, LivenessCheckInline, SanctionsScreenInline, ReviewActionInline)
    actions = ("approve_cases", "reject_cases", "assign_to_me", "escalate_cases")
    readonly_fields = (
        "created_at",
        "updated_at",
        "submitted_at",
        "assigned_at",
        "decided_at",
        "decided_by",
        "resubmission_count",
    )
    fieldsets = (
        (None, {"fields": ("user", "tier", "status", "risk_level", "risk_score", "risk_factors")}),
        (
            "Workflow",
            {
                "fields": (
                    "submitted_at",
                    "review_due_at",
                    "assigned_at",
                    "assigned_to",
                    "decided_at",
                    "decided_by",
                    "expires_at",
                    "resubmission_count",
                )
            },
        ),
        (
            "Customer identity",
            {
                "fields": (
                    "legal_name",
                    "date_of_birth",
                    "nationality",
                    "country_of_residence",
                    "residential_address_line1",
                    "residential_address_line2",
                    "residential_city",
                    "residential_postcode",
                )
            },
        ),
        ("Risk & PEP", {"fields": ("is_pep", "pep_details", "is_sanctioned", "sanctions_details")}),
        (
            "Enhanced due diligence",
            {"fields": ("edd_required", "edd_approved_by", "edd_approved_at")},
        ),
        ("Decision", {"fields": ("rejection_code", "rejection_reason", "reviewer_notes")}),
    )

    @admin.display(boolean=True, description="Overdue")
    def overdue_flag(self, obj) -> bool:
        return obj.is_overdue

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "assigned_to", "decided_by")

    def _record(self, request, case, action, previous, new, comment=""):
        ReviewAction.objects.create(
            case=case,
            actor=request.user,
            action=action,
            comment=comment,
            previous_status=previous,
            new_status=new,
        )

    @admin.action(description="Approve selected cases")
    def approve_cases(self, request, queryset):
        now = timezone.now()
        for case in queryset.exclude(status=CaseStatus.APPROVED):
            previous = case.status
            if case.is_pep or case.edd_required:
                # PEP and EDD cases need senior sign-off, not a bulk action.
                self.message_user(
                    request,
                    f"Case {case.pk} needs enhanced due diligence sign-off and was skipped.",
                    level="warning",
                )
                continue
            case.status = CaseStatus.APPROVED
            case.decided_at = now
            case.decided_by = request.user
            case.save(update_fields=["status", "decided_at", "decided_by", "updated_at"])
            self._record(request, case, ReviewActionType.APPROVED, previous, case.status)
        self.message_user(request, "Selected cases approved.")

    @admin.action(description="Reject selected cases")
    def reject_cases(self, request, queryset):
        now = timezone.now()
        for case in queryset.exclude(status=CaseStatus.REJECTED):
            previous = case.status
            case.status = CaseStatus.REJECTED
            case.decided_at = now
            case.decided_by = request.user
            case.rejection_code = "reviewer_decision"
            case.save(
                update_fields=["status", "decided_at", "decided_by", "rejection_code", "updated_at"]
            )
            self._record(request, case, ReviewActionType.REJECTED, previous, case.status)
        self.message_user(request, "Selected cases rejected.")

    @admin.action(description="Assign selected cases to me")
    def assign_to_me(self, request, queryset):
        now = timezone.now()
        updated = queryset.update(assigned_to=request.user, assigned_at=now)
        self.message_user(request, f"Assigned {updated} cases to you.")

    @admin.action(description="Escalate selected cases")
    def escalate_cases(self, request, queryset):
        for case in queryset:
            case.edd_required = True
            case.save(update_fields=["edd_required", "updated_at"])
            self._record(request, case, ReviewActionType.ESCALATED, case.status, case.status, "Escalated via admin")
        self.message_user(request, "Selected cases escalated for enhanced due diligence.")

    def has_delete_permission(self, request, obj=None):
        # CDD records are under a statutory retention duty.
        return False


@admin.register(IdentityDocument)
class IdentityDocumentAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "user",
        "document_type",
        "status",
        "issuing_country",
        "expiry_date",
        "legal_hold",
        "retention_until",
        "purged_at",
    )
    list_filter = ("document_type", "status", "legal_hold", "issuing_country")
    search_fields = ("user__email", "document_number_hash", "file_sha256", "full_name_on_document")
    date_hierarchy = "created_at"
    autocomplete_fields = ("user",)
    readonly_fields = (
        "document_number_encrypted",
        "document_number_hash",
        "mrz_line",
        "file_sha256",
        "created_at",
        "updated_at",
        "purged_at",
        "purge_method",
        "purge_evidence_ref",
    )
    fieldsets = (
        (None, {"fields": ("case", "user", "document_type", "status")}),
        ("Images", {"fields": ("front_image", "back_image", "mime_type", "file_size_bytes", "file_sha256", "storage_class")}),
        ("Extracted data", {"fields": ("issuing_country", "document_number_encrypted", "document_number_hash", "full_name_on_document", "date_of_birth_on_document", "expiry_date", "mrz_line")}),
        ("Review", {"fields": ("reviewed_by", "reviewed_at", "rejection_reason")}),
        (
            "Retention (GDPR vs AMLR)",
            {
                "fields": (
                    "legal_hold",
                    "legal_hold_reason",
                    "legal_hold_until",
                    "retention_until",
                    "purged_at",
                    "purge_method",
                    "purge_evidence_ref",
                ),
                "description": "Legal hold blocks erasure while the AMLR five-year duty applies.",
            },
        ),
    )

    def has_delete_permission(self, request, obj=None):
        # Purging is an explicit, evidenced process - not an admin delete.
        return False


@admin.register(LivenessCheck)
class LivenessCheckAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "status", "match_score", "liveness_score", "provider", "attempts", "checked_at")
    list_filter = ("status", "provider")
    search_fields = ("user__email", "provider_reference")
    autocomplete_fields = ("user",)
    readonly_fields = ("provider_payload", "biometric_template_stored", "created_at", "updated_at")


@admin.register(SanctionsScreen)
class SanctionsScreenAdmin(admin.ModelAdmin):
    list_display = ("screened_at", "user", "provider", "list_version", "query_name", "hit_count", "cleared", "adjudicated_by")
    list_filter = ("provider", "cleared")
    search_fields = ("query_name", "user__email")
    date_hierarchy = "screened_at"
    readonly_fields = ("hits", "created_at", "updated_at")


@admin.register(SourceOfFunds)
class SourceOfFundsAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "status", "declared_source", "crypto_origin", "reviewed_at")
    list_filter = ("status", "declared_source", "crypto_origin")
    search_fields = ("user__email", "explanation")
    autocomplete_fields = ("user",)
    filter_horizontal = ("supporting_documents",)


@admin.register(ProcessingConsent)
class ProcessingConsentAdmin(admin.ModelAdmin):
    list_display = ("user", "purpose", "legal_basis", "policy_version", "granted", "granted_at", "withdrawn_at")
    list_filter = ("purpose", "legal_basis", "granted")
    search_fields = ("user__email",)
    autocomplete_fields = ("user",)
    readonly_fields = ("created_at", "updated_at")

    def has_delete_permission(self, request, obj=None):
        # Consent history is itself evidence under GDPR Art. 7(1).
        return False


@admin.register(KycRefreshPolicy)
class KycRefreshPolicyAdmin(admin.ModelAdmin):
    list_display = ("risk_level", "refresh_months", "requires_new_document", "requires_new_liveness", "is_active")
    list_editable = ("is_active", "refresh_months")
