"""KYC serialisers.

Two rules shape these:

* **Allowlist, never blacklist.** `internal_notes`, `reviewer_notes`, encrypted
  document numbers, MRZ data and sanctions hits are excluded explicitly. A
  reviewer's internal note leaking to the customer it describes is a serious
  incident, and an allowlist cannot regress when a new field is added.
* **Uploads are validated before they touch storage.** CDD files are retained
  for years under AMLR, so accepting an oversized or wrong-type file is a
  storage and data-minimisation problem, not just a validation one.
"""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    CaseStatus,
    DocumentType,
    IdentityDocument,
    LivenessCheck,
    ProcessingConsent,
    ReviewAction,
    SanctionsScreen,
    SourceOfFunds,
    VerificationCase,
)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_CONTENT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
    "image/heic": "heic",
}


def validate_uploaded_file(value) -> None:
    if value.size > MAX_UPLOAD_BYTES:
        raise DjangoValidationError(
            {"file": f"File is too large. Maximum size is {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."}
        )
    content_type = getattr(value, "content_type", "")
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise DjangoValidationError(
            {"file": f"Unsupported file type '{content_type}'. Accepted: JPG, PNG, WEBP, HEIC, PDF."}
        )


class IdentityDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = IdentityDocument
        fields = (
            "id",
            "document_type",
            "status",
            "issuing_country",
            "full_name_on_document",
            "expiry_date",
            "rejection_reason",
            "reviewed_at",
            "created_at",
        )
        read_only_fields = fields


class LivenessCheckSerializer(serializers.ModelSerializer):
    class Meta:
        model = LivenessCheck
        # `match_score` and `liveness_score` are shown, the raw payload is not.
        fields = ("id", "status", "match_score", "liveness_score", "attempts", "failure_reason", "checked_at", "created_at")
        read_only_fields = fields


class SanctionsScreenSerializer(serializers.ModelSerializer):
    class Meta:
        model = SanctionsScreen
        # `hits` is deliberately excluded: raw list matches name third parties who
        # have nothing to do with this customer.
        fields = ("id", "provider", "cleared", "screened_at")
        read_only_fields = fields


class ReviewActionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReviewAction
        # `comment` is excluded: reviewer comments are internal work product and
        # may reference risk assessments the customer is not entitled to see.
        fields = ("id", "action", "previous_status", "new_status", "created_at")
        read_only_fields = fields


class VerificationCaseSerializer(serializers.ModelSerializer):
    documents = IdentityDocumentSerializer(many=True, read_only=True)
    liveness_checks = LivenessCheckSerializer(many=True, read_only=True)
    sanctions_screens = SanctionsScreenSerializer(many=True, read_only=True)
    review_actions = ReviewActionSerializer(many=True, read_only=True)
    is_open = serializers.BooleanField(read_only=True)
    is_overdue = serializers.BooleanField(read_only=True)

    class Meta:
        model = VerificationCase
        fields = (
            "id",
            "tier",
            "status",
            "submitted_at",
            "review_due_at",
            "decided_at",
            "expires_at",
            "risk_level",
            "is_pep",
            "edd_required",
            "rejection_code",
            "rejection_reason",
            "resubmission_count",
            "is_open",
            "is_overdue",
            "documents",
            "liveness_checks",
            "sanctions_screens",
            "review_actions",
            "created_at",
        )
        read_only_fields = fields


class VerificationCaseListSerializer(serializers.ModelSerializer):
    class Meta:
        model = VerificationCase
        fields = ("id", "tier", "status", "submitted_at", "decided_at", "expires_at", "rejection_code")
        read_only_fields = fields


class SubmitCaseSerializer(serializers.Serializer):
    """Submit or resubmit a case for a tier."""

    tier = serializers.IntegerField(min_value=1, max_value=3)
    legal_name = serializers.CharField(max_length=190)
    date_of_birth = serializers.DateField()
    nationality = serializers.CharField(max_length=2)
    country_of_residence = serializers.CharField(max_length=2)
    address_line1 = serializers.CharField(max_length=190, required=False, allow_blank=True, default="")
    address_line2 = serializers.CharField(max_length=190, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=90, required=False, allow_blank=True, default="")
    postcode = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")

    def validate_tier(self, value: int) -> int:
        request = self.context["request"]
        user = request.user
        # A jump straight to tier 3 is allowed (enhanced due diligence may be
        # requested up front), but a user cannot submit a tier *below* one they
        # already hold approved - that would be a downgrade attempt.
        approved = VerificationCase.objects.filter(
            user=user, status=CaseStatus.APPROVED, tier__gte=value
        ).exists()
        if approved:
            raise DjangoValidationError(
                {"tier": f"You already hold an approved verification at tier {value} or above."}
            )
        return value

    def validate_date_of_birth(self, value):
        from django.utils import timezone

        age_days = (timezone.now().date() - value).days
        if age_days < 18 * 365:
            raise DjangoValidationError("You must be at least 18 years old to use this service.")
        if age_days > 120 * 365:
            raise DjangoValidationError("That date of birth is not valid.")
        return value


class DocumentUploadSerializer(serializers.Serializer):
    document_type = serializers.ChoiceField(choices=DocumentType.choices)
    file = serializers.FileField()
    issuing_country = serializers.CharField(max_length=2, required=False, allow_blank=True, default="")
    document_number = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default="", write_only=True
    )
    full_name_on_document = serializers.CharField(max_length=190, required=False, allow_blank=True, default="")
    date_of_birth_on_document = serializers.DateField(required=False, allow_null=True)
    expiry_date = serializers.DateField(required=False, allow_null=True)

    def validate_file(self, value):
        validate_uploaded_file(value)
        return value


class SelfieUploadSerializer(serializers.Serializer):
    """Liveness selfie upload.

    The biometric match itself is performed by a reviewer in milestone 2; this
    endpoint records the submission and creates a pending check. The template is
    never derived or stored - only the image, on the shortest retention schedule
    the law allows, and only the outcome survives it.
    """

    file = serializers.FileField()

    def validate_file(self, value):
        validate_uploaded_file(value)
        content_type = getattr(value, "content_type", "")
        if content_type == "application/pdf":
            raise DjangoValidationError({"file": "A selfie must be an image, not a PDF."})
        return value


class SourceOfFundsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SourceOfFunds
        fields = (
            "id",
            "status",
            "declared_occupation",
            "declared_annual_income_eur",
            "declared_source",
            "crypto_origin",
            "explanation",
            "reviewed_at",
            "rejection_reason",
            "created_at",
        )
        read_only_fields = ("id", "status", "reviewed_at", "rejection_reason", "created_at")


class ProcessingConsentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProcessingConsent
        fields = ("id", "purpose", "legal_basis", "policy_version", "granted", "granted_at", "withdrawn_at")
        read_only_fields = fields


class VerificationStatusSerializer(serializers.Serializer):
    """Everything the Verify page needs in one call."""

    tier = serializers.IntegerField()
    email_verified = serializers.BooleanField()
    phone_verified = serializers.BooleanField()
    active_case = VerificationCaseSerializer(allow_null=True)
    approved_case = VerificationCaseSerializer(allow_null=True)
    next_tier = serializers.IntegerField(allow_null=True)
    next_tier_label = serializers.CharField(allow_blank=True)
    next_tier_requirements = serializers.ListField(child=serializers.CharField())
    retention_years = serializers.IntegerField()
    travel_rule_threshold_eur = serializers.IntegerField()
    can_withdraw = serializers.BooleanField()
