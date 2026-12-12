"""Know-your-customer, customer due diligence and the manual review queue.

Two regimes pull in opposite directions here and the model has to say which one
wins, per record, rather than picking a global default:

* **GDPR** - data minimisation (Art. 5(1)(c)), storage limitation (Art. 5(1)(e))
  and the right to erasure (Art. 17). Liveness/selfie matching is biometric data
  under Art. 9, so it needs an explicit lawful basis.
* **AMLR / 6AMLD** - CDD records must be retained for **five years after the
  business relationship ends**, and Art. 17(3)(b) GDPR exempts processing that
  is required to comply with a legal obligation.

So an identity document carries `retention_until`, `legal_hold` and
`legal_hold_reason`. Erasure is granted for anything not under hold, refused
with a recorded statutory reason for anything that is, and the refusal is
auditable. Purging is a separate, deliberate act - never a cascade delete.

Milestone 1 uses a **manual review queue**: staff approve or reject cases in the
Django admin / backoffice. Every decision writes a `ReviewAction` so the
operator can evidence that CDD was actually performed by a competent person. The
vendor-facing interface (Sumsub/Veriff/Persona) slots in later behind the same
`VerificationCase` states, which is why the status machine is explicit rather
than a boolean.
"""
from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from apps.common.fields import EncryptedCharField, FiatAmountField
from apps.common.models import BaseModel
from apps.common.validators import validate_iso_country


class CaseStatus(models.TextChoices):
    NOT_STARTED = "not_started", "Not started"
    DRAFT = "draft", "In progress by user"
    SUBMITTED = "submitted", "Submitted, awaiting review"
    IN_REVIEW = "in_review", "Assigned to a reviewer"
    INFO_REQUESTED = "info_requested", "More information requested"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    EXPIRED = "expired", "Expired - refresh required"
    CANCELLED = "cancelled", "Cancelled by user"


class CaseTier(models.IntegerChoices):
    TIER_1 = 1, "Basic - email + phone"
    TIER_2 = 2, "Standard CDD - identity document + liveness"
    TIER_3 = 3, "Enhanced CDD - proof of address + source of funds"


class RiskLevel(models.TextChoices):
    LOW = "low", "Low"
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"
    PROHIBITED = "prohibited", "Prohibited"


class VerificationCase(BaseModel):
    """One CDD assessment for one user at one tier.

    A user may hold several cases over time: tier upgrades, and periodic
    refreshes when documents expire. The case is the unit that is reviewed,
    approved and retained - not the user.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="kyc_cases",
        help_text="PROTECT: a CDD record under retention duty must not vanish via cascade.",
    )
    tier = models.PositiveSmallIntegerField(choices=CaseTier.choices, db_index=True)
    status = models.CharField(max_length=16, choices=CaseStatus.choices, default=CaseStatus.NOT_STARTED, db_index=True)

    submitted_at = models.DateTimeField(null=True, blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_kyc_cases"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="decided_kyc_cases"
    )

    # Service-level target. CDD that sits unreviewed for a week is both a
    # compliance exposure and the main cause of abandoned onboarding.
    review_due_at = models.DateTimeField(null=True, blank=True)

    legal_name = models.CharField(max_length=190, blank=True, default="")
    date_of_birth = models.DateField(null=True, blank=True)
    nationality = models.CharField(max_length=2, blank=True, default="", validators=[validate_iso_country])
    country_of_residence = models.CharField(max_length=2, blank=True, default="", validators=[validate_iso_country])
    residential_address_line1 = models.CharField(max_length=190, blank=True, default="")
    residential_address_line2 = models.CharField(max_length=190, blank=True, default="")
    residential_city = models.CharField(max_length=90, blank=True, default="")
    residential_postcode = models.CharField(max_length=20, blank=True, default="")

    risk_level = models.CharField(max_length=12, choices=RiskLevel.choices, default=RiskLevel.LOW)
    risk_score = models.PositiveSmallIntegerField(default=0, help_text="0-100, reviewer-set or vendor-set.")
    risk_factors = models.JSONField(default=list, blank=True, help_text="e.g. ['pep_match', 'high_risk_jurisdiction']")

    rejection_reason = models.CharField(max_length=255, blank=True, default="")
    rejection_code = models.CharField(
        max_length=32, blank=True, default="",
        help_text="Machine-readable so the UI can tell the user exactly what to fix.",
    )
    reviewer_notes = models.TextField(blank=True, default="", help_text="Internal. Never exposed via the API.")

    # PEP = politically exposed person. Triggers enhanced due diligence and a
    # senior-approver requirement rather than an automatic refusal.
    is_pep = models.BooleanField(default=False)
    pep_details = models.TextField(blank=True, default="")
    is_sanctioned = models.BooleanField(default=False)
    sanctions_details = models.TextField(blank=True, default="")

    edd_required = models.BooleanField(default=False)
    edd_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="edd_approvals"
    )
    edd_approved_at = models.DateTimeField(null=True, blank=True)

    expires_at = models.DateTimeField(
        null=True, blank=True,
        help_text="CDD refresh due date. Expiry downgrades the user's tier.",
    )
    resubmission_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status="approved") & models.Q(decided_at__isnull=False)
                | ~models.Q(status="approved"),
                name="approved_case_has_decision_time",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "tier", "-created_at"], name="kyc_review_queue_idx"),
            models.Index(fields=["assigned_to", "status"], name="kyc_assignee_idx"),
            models.Index(fields=["user", "-created_at"], name="kyc_user_case_idx"),
        ]
        ordering = ("-created_at",)
        verbose_name = "Verification case"
        verbose_name_plural = "Verification cases"

    def __str__(self) -> str:
        return f"Tier {self.tier} {self.status} for {self.user_id}"

    @property
    def is_open(self) -> bool:
        return self.status in (
            CaseStatus.DRAFT,
            CaseStatus.SUBMITTED,
            CaseStatus.IN_REVIEW,
            CaseStatus.INFO_REQUESTED,
        )

    @property
    def is_overdue(self) -> bool:
        return bool(self.review_due_at and self.is_open and self.review_due_at < timezone.now())


class DocumentType(models.TextChoices):
    PASSPORT = "passport", "Passport"
    NATIONAL_ID = "national_id", "National identity card"
    DRIVING_LICENCE = "driving_licence", "Driving licence"
    RESIDENCE_PERMIT = "residence_permit", "Residence permit"
    UTILITY_BILL = "utility_bill", "Utility bill (proof of address)"
    BANK_STATEMENT = "bank_statement", "Bank statement (proof of address / funds)"
    TAX_DOCUMENT = "tax_document", "Tax document (source of funds)"
    PAYSLIP = "payslip", "Payslip (source of funds)"
    COMPANY_REGISTRY = "company_registry", "Company registry extract"
    OTHER = "other", "Other"


class DocumentStatus(models.TextChoices):
    PENDING = "pending", "Awaiting review"
    ACCEPTED = "accepted", "Accepted"
    REJECTED = "rejected", "Rejected"
    UNREADABLE = "unreadable", "Unreadable - resubmission required"
    EXPIRED = "expired", "Document expired"
    PURGED = "purged", "Securely purged after retention period"


IMAGE_VALIDATORS = [FileExtensionValidator(allowed_extensions=["jpg", "jpeg", "png", "webp", "pdf", "heic"])]


class IdentityDocument(BaseModel):
    """An uploaded CDD document.

    The images are the sensitive part. `storage_class` records where the bytes
    actually live so that a purge is provable, and `legal_hold` overrides
    erasure while a statutory retention duty applies.

    Only the hash of the document number is indexed for duplicate detection;
    the number itself is stored encrypted. Two customers presenting the same
    passport is a fraud signal that must be detectable without decrypting
    anything.
    """

    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT, related_name="documents")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="identity_documents")
    document_type = models.CharField(max_length=24, choices=DocumentType.choices, db_index=True)
    status = models.CharField(max_length=12, choices=DocumentStatus.choices, default=DocumentStatus.PENDING)

    front_image = models.FileField(upload_to="kyc/documents/%Y/%m/", validators=IMAGE_VALIDATORS, blank=True)
    back_image = models.FileField(upload_to="kyc/documents/%Y/%m/", validators=IMAGE_VALIDATORS, blank=True)

    issuing_country = models.CharField(max_length=2, blank=True, default="", validators=[validate_iso_country])
    document_number_encrypted = EncryptedCharField(help_text="Encrypted at rest.")
    document_number_hash = models.CharField(
        max_length=64, blank=True, default="", db_index=True,
        help_text="HMAC-SHA256 of the number, for duplicate detection without decryption.",
    )
    full_name_on_document = models.CharField(max_length=190, blank=True, default="")
    date_of_birth_on_document = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    mrz_line = EncryptedCharField(help_text="Machine-readable zone, encrypted.")

    file_sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    file_size_bytes = models.PositiveBigIntegerField(default=0)
    mime_type = models.CharField(max_length=90, blank=True, default="")
    storage_class = models.CharField(
        max_length=32, default="local_media",
        help_text="Where the bytes live. Production must be encrypted object storage.",
    )

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_documents"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=255, blank=True, default="")

    # --- Retention ---------------------------------------------------------
    # GDPR storage limitation vs. the AMLR five-year duty. `retention_until` is
    # computed from the later of (relationship end + KYC_RETENTION_YEARS) and
    # any active legal hold. Erasure before that date is refused, with reason.
    retention_until = models.DateTimeField(null=True, blank=True, db_index=True)
    legal_hold = models.BooleanField(default=True, help_text="Statutory retention applies. Blocks erasure.")
    legal_hold_reason = models.CharField(
        max_length=255, blank=True, default="AMLR Art. 78: CDD records retained 5 years after relationship ends."
    )
    legal_hold_until = models.DateTimeField(null=True, blank=True)
    purged_at = models.DateTimeField(null=True, blank=True)
    purge_method = models.CharField(max_length=64, blank=True, default="")
    purge_evidence_ref = models.CharField(max_length=190, blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(purged_at__isnull=True) | ~models.Q(status="accepted"),
                name="accepted_document_not_purged",
            ),
        ]
        indexes = [
            models.Index(fields=["case", "document_type"], name="doc_case_type_idx"),
            models.Index(fields=["legal_hold", "retention_until"], name="doc_retention_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.get_document_type_display()} [{self.status}]"

    @property
    def is_erasure_eligible(self) -> bool:
        if self.legal_hold:
            return False
        if self.legal_hold_until and self.legal_hold_until > timezone.now():
            return False
        if self.retention_until and self.retention_until > timezone.now():
            return False
        return True


class LivenessCheckStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PASSED = "passed", "Passed"
    FAILED = "failed", "Failed"
    INCONCLUSIVE = "inconclusive", "Inconclusive - manual review needed"


class LivenessCheck(BaseModel):
    """Selfie + liveness matching against the identity document.

    Biometric matching is special-category data under GDPR Art. 9. The score and
    the outcome are retained; the raw biometric template is **not** stored, and
    the selfie image is purged on the shortest defensible schedule. A
    `ProcessingConsent` row records the Art. 9(2)(a) basis.
    """

    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT, related_name="liveness_checks")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="liveness_checks")
    status = models.CharField(max_length=16, choices=LivenessCheckStatus.choices, default=LivenessCheckStatus.PENDING)

    selfie_image = models.FileField(upload_to="kyc/liveness/%Y/%m/", validators=IMAGE_VALIDATORS, blank=True)
    match_score = models.FloatField(null=True, blank=True, help_text="0-1 document-to-selfie similarity.")
    liveness_score = models.FloatField(null=True, blank=True, help_text="0-1 anti-spoofing confidence.")
    matched_document = models.ForeignKey(
        IdentityDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="liveness_checks"
    )

    provider = models.CharField(max_length=32, default="manual", help_text="manual, sumsub, veriff, persona.")
    provider_reference = models.CharField(max_length=190, blank=True, default="")
    provider_payload = models.JSONField(default=dict, blank=True)

    biometric_template_stored = models.BooleanField(
        default=False,
        help_text="Must remain False. We store the outcome, never the template.",
    )
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    attempts = models.PositiveSmallIntegerField(default=1)
    checked_at = models.DateTimeField(null=True, blank=True)
    retention_until = models.DateTimeField(null=True, blank=True)
    purged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(biometric_template_stored=False),
                name="never_store_biometric_template",
            ),
        ]
        ordering = ("-created_at",)


class SourceOfFunds(BaseModel):
    """Enhanced due diligence: where the deposited crypto came from.

    Required at tier 3 and whenever a deposit pattern trips a risk threshold.
    Crypto is pseudonymous, so an unexplained inflow is the classic money
    laundering typology the operator is expected to catch.
    """

    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT, related_name="source_of_funds")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="source_of_funds")
    status = models.CharField(max_length=12, choices=DocumentStatus.choices, default=DocumentStatus.PENDING)

    declared_occupation = models.CharField(max_length=128, blank=True, default="")
    declared_annual_income_eur = FiatAmountField(null=True, blank=True)
    declared_source = models.CharField(
        max_length=64, blank=True, default="",
        help_text="employment, business_income, investment, mining, inheritance, sale_of_property, other.",
    )
    crypto_origin = models.CharField(
        max_length=64, blank=True, default="",
        help_text="exchange_purchase, self_mined, received_payment, airdrop, other.",
    )
    explanation = models.TextField(blank=True, default="")
    supporting_documents = models.ManyToManyField(IdentityDocument, blank=True, related_name="sof_references")

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="sof_reviews"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ("-created_at",)
        verbose_name_plural = "Source of funds records"


class SanctionsScreen(BaseModel):
    """Screening against sanctions, PEP and adverse-media lists.

    Screening must be repeated, not one-off: a customer who was clean at
    onboarding can appear on a consolidated list later. Each run is a row, so
    the operator can show continuous monitoring.
    """

    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT, related_name="sanctions_screens")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sanctions_screens")

    provider = models.CharField(max_length=32, default="manual", help_text="manual, un_consolidated, eu_fsd, dow_jones.")
    list_version = models.CharField(max_length=64, blank=True, default="", help_text="Which list revision was used.")
    query_name = models.CharField(max_length=190)
    query_dob = models.DateField(null=True, blank=True)
    query_nationality = models.CharField(max_length=2, blank=True, default="")

    hit_count = models.PositiveSmallIntegerField(default=0)
    hits = models.JSONField(default=list, blank=True, help_text="Raw matches, for reviewer adjudication.")
    cleared = models.BooleanField(default=False)
    adjudicated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="sanctions_adjudications"
    )
    adjudicated_at = models.DateTimeField(null=True, blank=True)
    adjudication_notes = models.TextField(blank=True, default="")
    screened_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["cleared", "-screened_at"], name="sanctions_open_idx")]
        ordering = ("-screened_at",)

    def __str__(self) -> str:
        return f"{self.query_name} - {self.hit_count} hits - cleared={self.cleared}"


class ReviewActionType(models.TextChoices):
    ASSIGNED = "assigned", "Assigned to reviewer"
    SUBMITTED = "submitted", "Submitted by customer"
    VIEWED = "viewed", "Opened for review"
    NOTE = "note", "Reviewer note"
    INFO_REQUESTED = "info_requested", "More information requested"
    DOCUMENT_REJECTED = "document_rejected", "Document rejected"
    APPROVED = "approved", "Case approved"
    REJECTED = "rejected", "Case rejected"
    ESCALATED = "escalated", "Escalated"
    EDD_APPROVED = "edd_approved", "Enhanced due diligence signed off"
    REOPENED = "reopened", "Case reopened"


class ReviewAction(BaseModel):
    """Immutable audit trail of every human action on a case.

    This is what an AML audit actually asks for: not just the outcome, but who
    looked at it, when, and what they concluded. Append-only - no edits, no
    deletes, not even by superusers.
    """

    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT, related_name="review_actions")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="kyc_review_actions"
    )
    action = models.CharField(max_length=24, choices=ReviewActionType.choices)
    comment = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    previous_status = models.CharField(max_length=16, blank=True, default="")
    new_status = models.CharField(max_length=16, blank=True, default="")

    class Meta:
        indexes = [models.Index(fields=["case", "created_at"], name="review_action_case_idx")]
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"{self.action} by {self.actor_id or 'system'}"


class ConsentPurpose(models.TextChoices):
    IDENTITY_VERIFICATION = "identity_verification", "Identity verification (Art. 6(1)(c) - legal obligation)"
    BIOMETRIC_MATCHING = "biometric_matching", "Biometric liveness matching (Art. 9(2)(a) - explicit consent)"
    AML_MONITORING = "aml_monitoring", "Ongoing AML monitoring (Art. 6(1)(c))"
    MARKETING = "marketing", "Marketing communications (Art. 6(1)(a) - consent)"
    ANALYTICS = "analytics", "Product analytics (Art. 6(1)(a) - consent)"


class ProcessingConsent(BaseModel):
    """Recorded lawful basis per processing purpose.

    Withdrawal must be as easy as giving consent, and withdrawing it must not
    break the retention duty that applies to AML records - so withdrawal affects
    marketing and analytics immediately, and identity/AML purposes persist with
    their legal-obligation basis recorded.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="consents")
    purpose = models.CharField(max_length=32, choices=ConsentPurpose.choices)
    legal_basis = models.CharField(
        max_length=32, default="consent",
        help_text="consent, contract, legal_obligation, vital_interests, legitimate_interests.",
    )
    policy_version = models.CharField(max_length=32, default="1.0")
    granted = models.BooleanField(default=True)
    granted_at = models.DateTimeField(default=timezone.now)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    granted_ip = models.GenericIPAddressField(null=True, blank=True)
    evidence_ref = models.CharField(max_length=190, blank=True, default="", help_text="Pointer to the consent record.")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "purpose", "policy_version"], name="uniq_consent_user_purpose_version"
            ),
            models.CheckConstraint(
                condition=~models.Q(granted=False, granted_at__isnull=True),
                name="consent_has_timestamp",
            ),
        ]
        ordering = ("purpose", "-granted_at")

    def __str__(self) -> str:
        return f"{self.user_id} {self.purpose} granted={self.granted}"


class KycRefreshPolicy(BaseModel):
    """How often CDD must be refreshed, per risk level.

    Risk-based periodic review is an explicit AMLR requirement: high-risk
    customers are reviewed more often than low-risk ones.
    """

    risk_level = models.CharField(max_length=12, choices=RiskLevel.choices, unique=True)
    refresh_months = models.PositiveSmallIntegerField(default=36)
    requires_new_document = models.BooleanField(default=True)
    requires_new_liveness = models.BooleanField(default=False)
    triggers_on_risk_change = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("risk_level",)
        verbose_name_plural = "KYC refresh policies"

    def __str__(self) -> str:
        return f"{self.risk_level}: every {self.refresh_months} months"
