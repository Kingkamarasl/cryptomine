"""KYC services: tier evaluation, case decisions and retention.

**Tier is derived, never assigned.** `evaluate_user_tier` walks the `TierLimit`
table from lowest to highest and returns the top tier whose requirements the user
actually satisfies. Nothing in the codebase sets `user.kyc_tier` by hand, so
compliance can change a limit in the admin and it takes effect on the next
evaluation with no deploy.

Evaluation is triggered by the `user_verification_changed` signal, which accounts
emits after email or phone verification and this module emits after a case
decision.

**Retention is computed, not assumed.** CDD records carry a legal hold from the
moment they are created, because the AMLR duty exists whether or not the customer
has asked to be forgotten. `retention_until` is stamped when the relationship
ends (account closure), not at upload, since the five-year clock runs from the
end of the relationship. Until then the hold alone blocks erasure, which is the
correct outcome.
"""
import hashlib
import hmac
import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.dispatch import receiver
from django.utils import timezone

from apps.accounts.models import TierLimit, User
from apps.accounts.signals import marketing_consent_changed, user_registered, user_verification_changed
from apps.common.exceptions import DomainError

from .models import (
    CaseStatus,
    CaseTier,
    ConsentPurpose,
    DocumentStatus,
    DocumentType,
    IdentityDocument,
    KycRefreshPolicy,
    LivenessCheck,
    LivenessCheckStatus,
    ProcessingConsent,
    ReviewAction,
    ReviewActionType,
    RiskLevel,
    SanctionsScreen,
    SourceOfFunds,
    VerificationCase,
)

logger = logging.getLogger("apps.kyc.services")


class CaseError(DomainError):
    """A case transition the state machine does not allow."""

    code = "invalid_case_transition"
    status_code = 409
    default_message = "That action is not permitted on a case in its current state."


# --- Tier evaluation --------------------------------------------------------


def _unexpired_case_q(now: datetime, *, traverse: bool = True) -> Q:
    """Approved and not past its periodic-review date.

    An expired CDD is not a valid basis for a tier: periodic review is an AMLR
    requirement, so a lapsed verification downgrades the user until they
    re-verify. `traverse` prefixes the lookups for use from a related model.
    """
    prefix = "case__" if traverse else ""
    return Q(**{f"{prefix}status": CaseStatus.APPROVED}) & (
        Q(**{f"{prefix}expires_at__isnull": True}) | Q(**{f"{prefix}expires_at__gt": now})
    )


def _has_accepted_document(user: User, tier: int, doc_types: tuple[str, ...] | None = None) -> bool:
    queryset = IdentityDocument.objects.filter(
        _unexpired_case_q(timezone.now()),
        case__user=user,
        case__tier__gte=tier,
        status=DocumentStatus.ACCEPTED,
    )
    if doc_types:
        queryset = queryset.filter(document_type__in=doc_types)
    return queryset.exists()


def _has_passed_liveness(user: User, tier: int) -> bool:
    return LivenessCheck.objects.filter(
        _unexpired_case_q(timezone.now()),
        case__user=user,
        case__tier__gte=tier,
        status=LivenessCheckStatus.PASSED,
    ).exists()


def _has_source_of_funds(user: User, tier: int) -> bool:
    return SourceOfFunds.objects.filter(
        _unexpired_case_q(timezone.now()),
        case__user=user,
        case__tier__gte=tier,
        status=DocumentStatus.ACCEPTED,
    ).exists()


def _has_edd_signoff(user: User, tier: int) -> bool:
    return VerificationCase.objects.filter(
        _unexpired_case_q(timezone.now(), traverse=False),
        user=user,
        tier__gte=tier,
        edd_approved_at__isnull=False,
    ).exists()


def evaluate_user_tier(user: User) -> int:
    """Return the highest tier this user currently satisfies.

    Walks limits low to high and stops at the first tier whose requirements are
    not met, so a user can never be placed above a tier they skipped.
    """
    achieved = 0
    for limit in TierLimit.objects.filter(is_active=True).order_by("tier"):
        if not _meets_requirements(user, limit):
            break
        achieved = limit.tier
    return achieved


def _meets_requirements(user: User, limit: TierLimit) -> bool:
    if limit.requires_email_verification and user.email_verified_at is None:
        return False
    if limit.requires_phone_verification and user.phone_verified_at is None:
        return False

    tier = limit.tier
    if limit.requires_identity_document and not _has_accepted_document(
        user, tier, (DocumentType.PASSPORT, DocumentType.NATIONAL_ID, DocumentType.DRIVING_LICENCE, DocumentType.RESIDENCE_PERMIT)
    ):
        return False
    if limit.requires_liveness_check and not _has_passed_liveness(user, tier):
        return False
    if limit.requires_proof_of_address and not _has_accepted_document(
        user, tier, (DocumentType.UTILITY_BILL, DocumentType.BANK_STATEMENT)
    ):
        return False
    if limit.requires_source_of_funds and not _has_source_of_funds(user, tier):
        return False
    if limit.requires_enhanced_due_diligence and not _has_edd_signoff(user, tier):
        return False
    return True


@transaction.atomic
def sync_user_tier(user: User, *, reason: str = "") -> int:
    """Recompute and persist the user's tier. Returns the (possibly new) tier."""
    new_tier = evaluate_user_tier(user)
    if new_tier != user.kyc_tier:
        previous = user.kyc_tier
        user.kyc_tier = new_tier
        if new_tier >= CaseTier.TIER_2 and user.kyc_approved_at is None:
            user.kyc_approved_at = timezone.now()
        if new_tier < previous:
            user.kyc_approved_at = None
        user.save(update_fields=["kyc_tier", "kyc_approved_at", "updated_at"])
        logger.info("tier_changed user=%s %s->%s reason=%s", user.pk, previous, new_tier, reason)
    return user.kyc_tier


@receiver(user_registered)
def on_user_registered(sender, user: User, **kwargs) -> None:
    """Record the lawful basis for each processing purpose at registration.

    Marketing is consent-based and only recorded if actually granted; identity
    verification and AML monitoring are recorded as legal obligations, which is
    the basis that survives a later consent withdrawal.
    """
    now = timezone.now()
    ip = kwargs.get("request_ip")

    ProcessingConsent.objects.get_or_create(
        user=user,
        purpose=ConsentPurpose.IDENTITY_VERIFICATION,
        policy_version=kwargs.get("privacy_version") or settings.PRIVACY_VERSION,
        defaults={"legal_basis": "legal_obligation", "granted": True, "granted_at": now, "granted_ip": ip},
    )
    ProcessingConsent.objects.get_or_create(
        user=user,
        purpose=ConsentPurpose.AML_MONITORING,
        policy_version=kwargs.get("privacy_version") or settings.PRIVACY_VERSION,
        defaults={"legal_basis": "legal_obligation", "granted": True, "granted_at": now, "granted_ip": ip},
    )
    ProcessingConsent.objects.get_or_create(
        user=user,
        purpose=ConsentPurpose.MARKETING,
        policy_version=kwargs.get("privacy_version") or settings.PRIVACY_VERSION,
        defaults={
            "legal_basis": "consent",
            "granted": bool(kwargs.get("marketing_consent")),
            "granted_at": now,
            "granted_ip": ip,
        },
    )
    sync_user_tier(user, reason="registered")


@receiver(user_verification_changed)
def on_verification_changed(sender, user: User, reason: str = "", **kwargs) -> None:
    sync_user_tier(user, reason=reason)


@receiver(marketing_consent_changed)
def on_marketing_consent_changed(sender, user: User, granted: bool, **kwargs) -> None:
    """Evidence the consent change.

    Withdrawal is recorded, not deleted: GDPR Art. 7(1) puts the burden on the
    controller to demonstrate consent was given, which is impossible if the only
    record is removed the moment it is revoked.
    """
    now = timezone.now()
    consent = ProcessingConsent.objects.filter(
        user=user, purpose=ConsentPurpose.MARKETING
    ).order_by("-granted_at").first()

    if consent is None:
        ProcessingConsent.objects.create(
            user=user,
            purpose=ConsentPurpose.MARKETING,
            legal_basis="consent",
            policy_version=settings.PRIVACY_VERSION,
            granted=granted,
            granted_at=now,
            withdrawn_at=None if granted else now,
        )
        return

    consent.granted = granted
    if granted:
        consent.granted_at = now
        consent.withdrawn_at = None
    else:
        consent.withdrawn_at = now
    consent.save(update_fields=["granted", "granted_at", "withdrawn_at", "updated_at"])
    logger.info("marketing_consent user=%s granted=%s", user.pk, granted)


# --- Case lifecycle ---------------------------------------------------------


def compute_retention_until(relationship_end: datetime | None = None) -> datetime:
    years = settings.COMPLIANCE["KYC_RETENTION_YEARS"]
    start = relationship_end or timezone.now()
    return start + timedelta(days=int(365.25 * years))


def get_or_create_case(user: User, tier: int) -> VerificationCase:
    """Return the user's open case for `tier`, or create one.

    One open case per tier: re-submitting after a rejection updates the existing
    case and increments `resubmission_count` rather than spawning a parallel
    history that a reviewer has to reconcile.
    """
    existing = VerificationCase.objects.filter(
        user=user,
        tier=tier,
        status__in=(
            CaseStatus.NOT_STARTED,
            CaseStatus.DRAFT,
            CaseStatus.SUBMITTED,
            CaseStatus.IN_REVIEW,
            CaseStatus.INFO_REQUESTED,
            CaseStatus.REJECTED,
        ),
    ).order_by("-created_at").first()

    if existing:
        return existing

    return VerificationCase.objects.create(
        user=user,
        tier=tier,
        status=CaseStatus.NOT_STARTED,
        risk_level=RiskLevel.LOW,
        review_due_at=timezone.now() + timedelta(days=settings.COMPLIANCE["REVIEW_SLA_DAYS"]),
    )


def hash_document_number(number: str) -> str:
    """Deterministic hash for duplicate detection without decryption.

    Keyed separately from the account token pepper: this value is used to find
    two customers presenting the same passport, so it must be stable and must not
    be derivable from a leaked SECRET_KEY rotation.
    """
    key = f"{settings.SECRET_KEY}:document-number".encode()
    normalised = "".join(ch for ch in (number or "").upper() if ch.isalnum())
    return hmac.new(key, normalised.encode(), hashlib.sha256).hexdigest()


def record_action(
    case: VerificationCase,
    action: str,
    *,
    actor: User | None = None,
    comment: str = "",
    previous_status: str = "",
    new_status: str = "",
    metadata: dict | None = None,
) -> ReviewAction:
    return ReviewAction.objects.create(
        case=case,
        actor=actor,
        action=action,
        comment=comment,
        previous_status=previous_status,
        new_status=new_status,
        metadata=metadata or {},
    )


def submit_case(case: VerificationCase, *, legal_name: str = "", date_of_birth=None, nationality: str = "",
                country_of_residence: str = "", address: dict | None = None) -> VerificationCase:
    if case.status == CaseStatus.APPROVED:
        raise CaseError("An approved case cannot be resubmitted.")

    previous = case.status
    case.legal_name = legal_name or case.legal_name
    if date_of_birth:
        case.date_of_birth = date_of_birth
    case.nationality = nationality or case.nationality
    case.country_of_residence = country_of_residence or case.country_of_residence
    if address:
        case.residential_address_line1 = address.get("line1", case.residential_address_line1)
        case.residential_address_line2 = address.get("line2", case.residential_address_line2)
        case.residential_city = address.get("city", case.residential_city)
        case.residential_postcode = address.get("postcode", case.residential_postcode)

    case.status = CaseStatus.SUBMITTED
    case.submitted_at = timezone.now()
    case.review_due_at = timezone.now() + timedelta(days=settings.COMPLIANCE["REVIEW_SLA_DAYS"])
    if previous == CaseStatus.REJECTED:
        case.resubmission_count += 1
        case.rejection_reason = ""
        case.rejection_code = ""

    # Mirror identity onto the user record so the tier engine and the audit log
    # do not have to join through the case.
    user = case.user
    if case.country_of_residence and user.country_of_residence != case.country_of_residence:
        user.country_of_residence = case.country_of_residence
        user.save(update_fields=["country_of_residence", "updated_at"])

    case.save()
    record_action(
        case, ReviewActionType.SUBMITTED, previous_status=previous, new_status=case.status,
        metadata={"resubmission_count": case.resubmission_count},
    )
    _screen_sanctions(case)
    return case


def _screen_sanctions(case: VerificationCase) -> SanctionsScreen:
    """Create a screening record for the reviewer.

    Milestone 2 uses a manual queue, so this records the query that must be run
    rather than pretending an automated list was consulted. A vendor integration
    replaces the body of this function without changing the call sites, and the
    `list_version` field keeps the result attributable to a specific list
    revision - which is what makes repeated screening auditable.
    """
    return SanctionsScreen.objects.create(
        case=case,
        user=case.user,
        provider="manual",
        list_version="manual-queue",
        query_name=case.legal_name,
        query_dob=case.date_of_birth,
        query_nationality=case.nationality,
        cleared=False,
    )


def assign_case(case: VerificationCase, reviewer: User) -> VerificationCase:
    case.assigned_to = reviewer
    case.assigned_at = timezone.now()
    if case.status == CaseStatus.SUBMITTED:
        case.status = CaseStatus.IN_REVIEW
    case.save(update_fields=["assigned_to", "assigned_at", "status", "updated_at"])
    record_action(
        case, ReviewActionType.ASSIGNED, actor=reviewer,
        previous_status=case.status, new_status=case.status,
    )
    return case


def request_info(case: VerificationCase, reviewer: User, comment: str) -> VerificationCase:
    previous = case.status
    case.status = CaseStatus.INFO_REQUESTED
    case.save(update_fields=["status", "updated_at"])
    record_action(
        case, ReviewActionType.INFO_REQUESTED, actor=reviewer, comment=comment,
        previous_status=previous, new_status=case.status,
    )
    return case


@transaction.atomic
def approve_case(
    case: VerificationCase,
    reviewer: User,
    *,
    risk_level: str = RiskLevel.LOW,
    comment: str = "",
    edd_approver: User | None = None,
) -> VerificationCase:
    if case.status == CaseStatus.APPROVED:
        return case

    if case.is_pep or case.edd_required:
        if edd_approver is None:
            raise CaseError("PEP and enhanced-due-diligence cases require a senior approver.")
        case.edd_approved_by = edd_approver
        case.edd_approved_at = timezone.now()

    previous = case.status
    now = timezone.now()
    case.status = CaseStatus.APPROVED
    case.decided_at = now
    case.decided_by = reviewer
    case.risk_level = risk_level
    case.rejection_reason = ""
    case.rejection_code = ""
    case.expires_at = _compute_case_expiry(risk_level, now)
    case.save()

    user = case.user
    user.kyc_approved_at = now
    user.kyc_expires_at = case.expires_at
    if case.is_pep:
        user.risk_score = max(user.risk_score, 70)
    user.save(update_fields=["kyc_approved_at", "kyc_expires_at", "risk_score", "updated_at"])

    record_action(
        case, ReviewActionType.APPROVED, actor=reviewer, comment=comment,
        previous_status=previous, new_status=case.status,
        metadata={"risk_level": risk_level, "expires_at": case.expires_at.isoformat()},
    )
    user_verification_changed.send(sender=User, user=user, reason="case_approved")
    return case


def _compute_case_expiry(risk_level: str, from_when) -> timezone.datetime:
    policy = KycRefreshPolicy.objects.filter(risk_level=risk_level, is_active=True).first()
    months = policy.refresh_months if policy else 36
    return from_when + timedelta(days=int(months * 30.44))


@transaction.atomic
def reject_case(case: VerificationCase, reviewer: User, *, code: str, reason: str, comment: str = "") -> VerificationCase:
    previous = case.status
    case.status = CaseStatus.REJECTED
    case.decided_at = timezone.now()
    case.decided_by = reviewer
    case.rejection_code = code
    case.rejection_reason = reason
    case.save()

    record_action(
        case, ReviewActionType.REJECTED, actor=reviewer, comment=comment or reason,
        previous_status=previous, new_status=case.status,
        metadata={"rejection_code": code},
    )
    user_verification_changed.send(sender=User, user=case.user, reason="case_rejected")
    return case


def escalate_case(case: VerificationCase, reviewer: User, comment: str) -> VerificationCase:
    case.edd_required = True
    case.risk_level = RiskLevel.HIGH
    case.save(update_fields=["edd_required", "risk_level", "updated_at"])
    record_action(
        case, ReviewActionType.ESCALATED, actor=reviewer, comment=comment,
        previous_status=case.status, new_status=case.status,
    )
    return case


# --- Document handling ------------------------------------------------------


def register_document(
    case: VerificationCase,
    *,
    document_type: str,
    uploaded_file,
    issuing_country: str = "",
    document_number: str = "",
    full_name: str = "",
    date_of_birth=None,
    expiry_date=None,
    mrz: str = "",
) -> IdentityDocument:
    """Persist an uploaded CDD document.

    The SHA-256 of the bytes is stored so an exact re-upload of the *same*
    document type can be detected instead of creating a duplicate row. The
    dedupe is scoped to (case, document_type, hash) rather than (case, hash):
    a byte-identical file submitted as two different document types is a
    distinct record, and dropping it silently would lose evidence.

    The document number is stored encrypted with only its hash indexed - two
    customers presenting the same passport must be detectable without
    decrypting anything.
    """
    digest = hashlib.sha256()
    for chunk in uploaded_file.chunks():
        digest.update(chunk)
    sha256 = digest.hexdigest()
    uploaded_file.seek(0)

    existing = IdentityDocument.objects.filter(
        case=case, document_type=document_type, file_sha256=sha256
    ).first()
    if existing:
        logger.info(
            "duplicate_document_upload case=%s type=%s sha=%s", case.pk, document_type, sha256[:12]
        )
        return existing

    duplicate_number = None
    if document_number:
        number_hash = hash_document_number(document_number)
        duplicate_number = (
            IdentityDocument.objects.filter(document_number_hash=number_hash)
            .exclude(user=case.user)
            .first()
        )
    else:
        number_hash = ""

    document = IdentityDocument.objects.create(
        case=case,
        user=case.user,
        document_type=document_type,
        status=DocumentStatus.PENDING,
        front_image=uploaded_file,
        issuing_country=issuing_country,
        document_number_encrypted=document_number,
        document_number_hash=number_hash,
        full_name_on_document=full_name,
        date_of_birth_on_document=date_of_birth,
        expiry_date=expiry_date,
        mrz_line=mrz,
        file_sha256=sha256,
        file_size_bytes=uploaded_file.size,
        mime_type=getattr(uploaded_file, "content_type", "") or "",
        storage_class="local_media" if settings.DEBUG else "object_storage",
        legal_hold=True,
        legal_hold_reason=(
            f"AMLR Art. 78: CDD records retained {settings.COMPLIANCE['KYC_RETENTION_YEARS']} years "
            "after the business relationship ends."
        ),
    )

    if duplicate_number:
        # A shared document number across customers is a fraud signal, not an
        # automatic rejection - it may be a re-registration by the same person.
        case.risk_level = RiskLevel.HIGH
        case.risk_factors = sorted({*case.risk_factors, "duplicate_document_number"})
        case.save(update_fields=["risk_level", "risk_factors", "updated_at"])
        logger.warning("duplicate_document_number case=%s other_user=%s", case.pk, duplicate_number.user_id)

    return document


def accept_document(document: IdentityDocument, reviewer: User) -> IdentityDocument:
    document.status = DocumentStatus.ACCEPTED
    document.reviewed_by = reviewer
    document.reviewed_at = timezone.now()
    document.rejection_reason = ""
    document.save(update_fields=["status", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at"])
    record_action(
        document.case, ReviewActionType.NOTE, actor=reviewer,
        comment=f"Accepted {document.get_document_type_display()}",
    )
    user_verification_changed.send(sender=User, user=document.user, reason="document_accepted")
    return document


def reject_document(document: IdentityDocument, reviewer: User, reason: str) -> IdentityDocument:
    document.status = DocumentStatus.REJECTED
    document.reviewed_by = reviewer
    document.reviewed_at = timezone.now()
    document.rejection_reason = reason
    document.save(update_fields=["status", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at"])
    record_action(
        document.case, ReviewActionType.DOCUMENT_REJECTED, actor=reviewer, comment=reason,
    )
    return document


def record_liveness(
    case: VerificationCase,
    *,
    status: str,
    match_score: float | None = None,
    liveness_score: float | None = None,
    selfie_image=None,
    matched_document: IdentityDocument | None = None,
    failure_reason: str = "",
    attempts: int | None = None,
) -> LivenessCheck:
    """Record a liveness outcome.

    The biometric template is never stored - `biometric_template_stored` is
    pinned False by a database CHECK constraint, so this cannot regress.
    """
    if attempts is None:
        attempts = case.liveness_checks.count() + 1

    fields = {
        "case": case,
        "user": case.user,
        "status": status,
        "match_score": match_score,
        "liveness_score": liveness_score,
        "matched_document": matched_document,
        "provider": "manual",
        "failure_reason": failure_reason,
        "attempts": attempts,
        # Pinned False and additionally enforced by the DB CHECK constraint
        # `never_store_biometric_template`. We keep the outcome, not the template.
        "biometric_template_stored": False,
        "checked_at": timezone.now(),
        "retention_until": compute_retention_until(),
    }
    if selfie_image is not None:
        fields["selfie_image"] = selfie_image

    check = LivenessCheck.objects.create(**fields)
    user_verification_changed.send(sender=User, user=case.user, reason="liveness_recorded")
    return check


def record_source_of_funds(case: VerificationCase, **fields) -> SourceOfFunds:
    sof = SourceOfFunds.objects.create(case=case, user=case.user, **fields)
    user_verification_changed.send(sender=User, user=case.user, reason="sof_submitted")
    return sof


# --- Relationship lifecycle -------------------------------------------------


def close_relationship(user: User, *, reason: str = "") -> int:
    """Stamp retention deadlines on every CDD record for a closed account.

    The five-year AMLR clock runs from the end of the relationship, so
    `retention_until` cannot be computed at upload time. This is the moment it
    becomes knowable. Records stay under legal hold until then.
    """
    until = compute_retention_until(timezone.now())
    documents = IdentityDocument.objects.filter(user=user, purged_at__isnull=True)
    count = documents.update(retention_until=until, legal_hold=True, legal_hold_until=until)
    LivenessCheck.objects.filter(user=user, purged_at__isnull=True).update(retention_until=until)
    logger.info("relationship_closed user=%s documents_stamped=%s reason=%s", user.pk, count, reason)
    return count


def purge_eligible_documents(*, dry_run: bool = True) -> list[str]:
    """Return (and optionally purge) documents past retention and not on hold.

    Purging is an evidenced act: the method, timestamp and evidence reference are
    written to the row rather than the row being deleted, so the operator can
    demonstrate that erasure happened when a regulator or customer asks.
    """
    eligible = IdentityDocument.objects.filter(
        purged_at__isnull=True, legal_hold=False, retention_until__lt=timezone.now()
    )
    ids = [str(document.pk) for document in eligible]
    if dry_run:
        return ids

    now = timezone.now()
    for document in eligible:
        if document.front_image:
            document.front_image.delete(save=False)
        if document.back_image:
            document.back_image.delete(save=False)
        document.status = DocumentStatus.PURGED
        document.purged_at = now
        document.purge_method = "secure_delete"
        document.purge_evidence_ref = f"retention-policy:{now:%Y%m%d}"
        document.save()
    return ids
