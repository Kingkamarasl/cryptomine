"""API and service tests for the KYC flow.

The properties that matter here are the compliance ones: a customer can only see
their own case, tier promotion follows the approved evidence rather than the
request, PEP cases cannot be bulk-approved, and the things that must never be
serialised to a customer (reviewer notes, sanctions hits, encrypted document
numbers) never are.
"""
from datetime import date, timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import KycTier, User, UserStatus
from apps.kyc import services
from apps.kyc.models import (
    CaseStatus,
    CaseTier,
    ConsentPurpose,
    DocumentStatus,
    DocumentType,
    IdentityDocument,
    LivenessCheck,
    LivenessCheckStatus,
    ProcessingConsent,
    RiskLevel,
    SanctionsScreen,
    VerificationCase,
)
from apps.kyc.tasks import flag_expired_documents

PASSWORD = "a-strong-test-password-99"


def _jpeg(name: str = "passport.jpg", size: int = 1024) -> SimpleUploadedFile:
    # Bytes vary by name so two differently-named fixtures are not
    # byte-identical, which would otherwise trip the re-upload dedupe.
    return SimpleUploadedFile(name, b"\xff\xd8\xff" + name.encode() + b"0" * size, content_type="image/jpeg")


def _submit_payload(**overrides) -> dict:
    data = {
        "tier": 2,
        "legal_name": "Jane Doe",
        "date_of_birth": "1990-04-12",
        "nationality": "IE",
        "country_of_residence": "IE",
        "address_line1": "12 Example Street",
        "city": "Dublin",
        "postcode": "D01 ABCD",
    }
    data.update(overrides)
    return data


class KycApiTestCase(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="kyc@example.com", password=PASSWORD, status=UserStatus.ACTIVE, kyc_tier=KycTier.TIER_1
        )
        self.user.email_verified_at = timezone.now()
        self.user.phone_verified_at = timezone.now()
        self.user.save()
        self.client.force_authenticate(user=self.user)
        self.reviewer = User.objects.create_user(
            email="reviewer@example.com", password=PASSWORD, is_staff=True, status=UserStatus.ACTIVE
        )


class VerificationStatusTests(KycApiTestCase):
    def test_status_reports_tier_and_next_requirements(self):
        response = self.client.get("/api/v1/kyc/status/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["tier"], 1)
        self.assertTrue(response.data["email_verified"])
        self.assertTrue(response.data["phone_verified"])
        self.assertIsNone(response.data["active_case"])
        self.assertEqual(response.data["next_tier"], 2)
        self.assertIn("identity_document", response.data["next_tier_requirements"])
        self.assertIn("liveness_check", response.data["next_tier_requirements"])
        self.assertFalse(response.data["can_withdraw"])

    def test_status_exposes_retention_and_travel_rule_facts(self):
        """Disclosed before submission, not after the customer asks."""
        response = self.client.get("/api/v1/kyc/status/")
        self.assertEqual(response.data["retention_years"], 5)
        self.assertEqual(response.data["travel_rule_threshold_eur"], 1000)

    def test_status_requires_authentication(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get("/api/v1/kyc/status/").status_code, 401)


class CaseSubmissionTests(KycApiTestCase):
    def test_submitting_a_case_moves_it_to_submitted(self):
        response = self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["status"], CaseStatus.SUBMITTED)
        self.assertIsNotNone(response.data["review_due_at"])

    def test_submission_creates_a_sanctions_screening_record(self):
        """Continuous monitoring evidence: the query that must be run is recorded."""
        self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        case = VerificationCase.objects.get(user=self.user)
        screen = SanctionsScreen.objects.get(case=case)
        self.assertEqual(screen.query_name, "Jane Doe")
        self.assertFalse(screen.cleared)
        self.assertEqual(screen.provider, "manual")

    def test_resubmission_after_rejection_reuses_the_same_case(self):
        self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        case = VerificationCase.objects.get(user=self.user)
        services.reject_case(case, self.reviewer, code="blurry_document", reason="Document is unreadable")

        response = self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(VerificationCase.objects.filter(user=self.user).count(), 1)
        self.assertEqual(response.data["resubmission_count"], 1)
        self.assertEqual(response.data["rejection_code"], "")

    def test_under_18_is_rejected(self):
        young = (timezone.now().date() - timedelta(days=17 * 365)).isoformat()
        response = self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(date_of_birth=young), format="json")
        self.assertEqual(response.status_code, 400)

    def test_cannot_submit_a_tier_already_approved(self):
        case = services.get_or_create_case(self.user, 2)
        services.approve_case(case, self.reviewer)

        response = self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(tier=2), format="json")
        self.assertEqual(response.status_code, 400)

    def test_another_users_case_is_not_visible(self):
        other = User.objects.create_user(email="other@example.com", password=PASSWORD, status=UserStatus.ACTIVE)
        other_case = services.get_or_create_case(other, 2)

        response = self.client.get(f"/api/v1/kyc/cases/{other_case.pk}/")
        self.assertEqual(response.status_code, 404, "Cross-tenant access must 404, not 403")

        upload = self.client.post(
            f"/api/v1/kyc/cases/{other_case.pk}/documents/",
            {"document_type": DocumentType.PASSPORT, "file": _jpeg()},
            format="multipart",
        )
        self.assertEqual(upload.status_code, 404)


class DocumentUploadTests(KycApiTestCase):
    def setUp(self):
        super().setUp()
        self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        self.case = VerificationCase.objects.get(user=self.user)

    def _upload(self, **overrides):
        data = {"document_type": DocumentType.PASSPORT, "file": _jpeg()}
        data.update(overrides)
        return self.client.post(f"/api/v1/kyc/cases/{self.case.pk}/documents/", data, format="multipart")

    def test_upload_creates_a_document_under_legal_hold(self):
        response = self._upload(issuing_country="IE", document_number="P1234567", full_name_on_document="Jane Doe")
        self.assertEqual(response.status_code, 201, response.content)

        document = IdentityDocument.objects.get(case=self.case)
        self.assertEqual(document.status, DocumentStatus.PENDING)
        self.assertTrue(document.legal_hold)
        self.assertIn("AMLR", document.legal_hold_reason)
        self.assertFalse(document.is_erasure_eligible)
        self.assertEqual(len(document.file_sha256), 64)

    def test_document_number_is_hashed_for_duplicate_detection(self):
        self._upload(document_number="P1234567")
        document = IdentityDocument.objects.get(case=self.case)
        self.assertEqual(document.document_number_hash, services.hash_document_number("P1234567"))
        self.assertEqual(document.document_number_hash, services.hash_document_number("p 1234567"))

    def test_reuploading_identical_bytes_does_not_duplicate(self):
        payload = _jpeg()
        self._upload(file=payload)
        payload.seek(0)
        self._upload(file=payload)
        self.assertEqual(IdentityDocument.objects.filter(case=self.case).count(), 1)

    def test_identical_bytes_as_a_different_document_type_are_kept(self):
        """Dedupe is scoped to (case, type, hash), not (case, hash).

        Dropping a byte-identical upload of a *different* document type would
        silently lose evidence the reviewer asked for.
        """
        blob = b"\xff\xd8\xff" + b"identical-bytes"
        self._upload(file=SimpleUploadedFile("a.jpg", blob, content_type="image/jpeg"))
        self._upload(
            document_type=DocumentType.UTILITY_BILL,
            file=SimpleUploadedFile("b.jpg", blob, content_type="image/jpeg"),
        )
        self.assertEqual(IdentityDocument.objects.filter(case=self.case).count(), 2)

    def test_shared_document_number_across_customers_raises_risk(self):
        self._upload(document_number="SHARED123")

        other = User.objects.create_user(email="twin@example.com", password=PASSWORD, status=UserStatus.ACTIVE)
        other_case = services.get_or_create_case(other, 2)
        services.submit_case(other_case, legal_name="John Smith", date_of_birth=date(1985, 1, 1))
        self.client.force_authenticate(user=other)
        self.client.post(
            f"/api/v1/kyc/cases/{other_case.pk}/documents/",
            {"document_type": DocumentType.PASSPORT, "file": _jpeg("other.jpg"), "document_number": "SHARED123"},
            format="multipart",
        )

        other_case.refresh_from_db()
        self.assertEqual(other_case.risk_level, RiskLevel.HIGH)
        self.assertIn("duplicate_document_number", other_case.risk_factors)

    def test_unsupported_file_type_is_rejected(self):
        response = self._upload(file=SimpleUploadedFile("doc.exe", b"MZ", content_type="application/octet-stream"))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(IdentityDocument.objects.filter(case=self.case).exists())

    def test_oversized_file_is_rejected(self):
        with mock.patch("apps.kyc.serializers.MAX_UPLOAD_BYTES", 16):
            response = self._upload()
        self.assertEqual(response.status_code, 400)

    def test_customer_cannot_see_the_stored_document_number(self):
        self._upload(document_number="P1234567", issuing_country="IE")
        response = self.client.get(f"/api/v1/kyc/cases/{self.case.pk}/")
        body = response.content.decode()
        self.assertNotIn("P1234567", body)
        self.assertNotIn("document_number", body)

    def test_reviewer_notes_are_never_serialised_to_the_customer(self):
        self._upload()
        services.record_action(self.case, "note", actor=self.reviewer, comment="SUSPICIOUS: possible forged hologram")
        response = self.client.get(f"/api/v1/kyc/cases/{self.case.pk}/")
        self.assertNotIn("SUSPICIOUS", response.content.decode())
        self.assertNotIn("reviewer_notes", response.content.decode())

    def test_sanctions_hits_are_never_serialised(self):
        self._upload()
        screen = SanctionsScreen.objects.get(case=self.case)
        screen.hits = [{"matched_name": "Jane Doe", "list": "EU-FSD", "third_party": "Unrelated Person"}]
        screen.save(update_fields=["hits"])

        response = self.client.get(f"/api/v1/kyc/cases/{self.case.pk}/")
        self.assertNotIn("Unrelated Person", response.content.decode())
        self.assertNotIn("hits", response.content.decode())


class LivenessTests(KycApiTestCase):
    def setUp(self):
        super().setUp()
        self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        self.case = VerificationCase.objects.get(user=self.user)

    def test_selfie_upload_creates_a_pending_check(self):
        response = self.client.post(
            f"/api/v1/kyc/cases/{self.case.pk}/selfie/", {"file": _jpeg("selfie.jpg")}, format="multipart"
        )
        self.assertEqual(response.status_code, 201, response.content)

        check = LivenessCheck.objects.get(case=self.case)
        self.assertEqual(check.status, LivenessCheckStatus.PENDING)
        self.assertEqual(check.attempts, 1)
        self.assertFalse(check.biometric_template_stored)

    def test_attempt_count_increments(self):
        for _ in range(3):
            self.client.post(
                f"/api/v1/kyc/cases/{self.case.pk}/selfie/", {"file": _jpeg("selfie.jpg")}, format="multipart"
            )
        self.assertEqual(
            list(LivenessCheck.objects.filter(case=self.case).order_by("attempts").values_list("attempts", flat=True)),
            [1, 2, 3],
        )

    def test_pdf_is_rejected_as_a_selfie(self):
        response = self.client.post(
            f"/api/v1/kyc/cases/{self.case.pk}/selfie/",
            {"file": SimpleUploadedFile("selfie.pdf", b"%PDF", content_type="application/pdf")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)


class TierPromotionTests(KycApiTestCase):
    """Approval must promote the tier via the TierLimit table, not by assignment."""

    def _approve_tier_two(self) -> VerificationCase:
        self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        case = VerificationCase.objects.get(user=self.user)
        services.register_document(
            case, document_type=DocumentType.PASSPORT, uploaded_file=_jpeg(), issuing_country="IE"
        )
        services.record_liveness(case, status=LivenessCheckStatus.PASSED, match_score=0.97, liveness_score=0.99)

        document = IdentityDocument.objects.get(case=case)
        services.accept_document(document, self.reviewer)
        return services.approve_case(case, self.reviewer)

    def test_approval_promotes_to_tier_two_and_unlocks_withdrawals(self):
        case = self._approve_tier_two()
        self.user.refresh_from_db()

        self.assertEqual(case.status, CaseStatus.APPROVED)
        self.assertEqual(self.user.kyc_tier, KycTier.TIER_2)
        self.assertTrue(self.user.can_withdraw)
        self.assertIsNotNone(self.user.kyc_approved_at)
        self.assertIsNotNone(case.expires_at)

    def test_expiry_is_set_from_the_risk_based_refresh_policy(self):
        case = self._approve_tier_two()
        low_risk_months = 36
        self.assertGreater(case.expires_at, timezone.now() + timedelta(days=low_risk_months * 28))

    def test_high_risk_approval_expires_sooner_than_low_risk(self):
        low = self._approve_tier_two()
        self.user.kyc_tier = KycTier.TIER_0
        self.user.save(update_fields=["kyc_tier"])
        low.status = CaseStatus.EXPIRED
        low.save(update_fields=["status"])

        other = User.objects.create_user(
            email="high@example.com", password=PASSWORD, status=UserStatus.ACTIVE,
            email_verified_at=timezone.now(), phone_verified_at=timezone.now(),
        )
        high_case = services.get_or_create_case(other, 2)
        services.submit_case(high_case, legal_name="Sam Risk", date_of_birth=date(1980, 1, 1))
        services.register_document(high_case, document_type=DocumentType.PASSPORT, uploaded_file=_jpeg())
        services.record_liveness(high_case, status=LivenessCheckStatus.PASSED)
        services.accept_document(IdentityDocument.objects.get(case=high_case), self.reviewer)
        high = services.approve_case(high_case, self.reviewer, risk_level=RiskLevel.HIGH)

        self.assertLess(high.expires_at, low.expires_at)

    def test_pep_case_cannot_be_approved_without_a_senior_signoff(self):
        self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        case = VerificationCase.objects.get(user=self.user)
        case.is_pep = True
        case.edd_required = True
        case.save(update_fields=["is_pep", "edd_required"])

        with self.assertRaises(services.CaseError):
            services.approve_case(case, self.reviewer)

        senior = User.objects.create_user(email="senior@example.com", password=PASSWORD, is_staff=True)
        approved = services.approve_case(case, self.reviewer, edd_approver=senior)
        self.assertEqual(approved.status, CaseStatus.APPROVED)
        self.assertEqual(approved.edd_approved_by_id, senior.pk)

    def test_rejection_does_not_promote(self):
        self.client.post("/api/v1/kyc/cases/submit/", _submit_payload(), format="json")
        case = VerificationCase.objects.get(user=self.user)
        services.reject_case(case, self.reviewer, code="document_expired", reason="Document has expired")

        self.user.refresh_from_db()
        self.assertEqual(self.user.kyc_tier, KycTier.TIER_1)
        self.assertFalse(self.user.can_withdraw)

    def test_expired_cdd_downgrades_the_tier(self):
        """Periodic review is an AMLR duty, so a lapsed CDD must reduce privilege."""
        self._approve_tier_two()
        self.user.refresh_from_db()
        self.assertEqual(self.user.kyc_tier, KycTier.TIER_2)

        case = VerificationCase.objects.get(user=self.user)
        case.expires_at = timezone.now() - timedelta(days=1)
        case.save(update_fields=["expires_at"])

        result = flag_expired_documents()
        self.user.refresh_from_db()
        case.refresh_from_db()

        self.assertEqual(result["cases_expired"], 1)
        self.assertEqual(case.status, CaseStatus.EXPIRED)
        self.assertEqual(self.user.kyc_tier, KycTier.TIER_1)
        self.assertFalse(self.user.can_withdraw)

    def test_status_endpoint_reflects_the_approved_case(self):
        self._approve_tier_two()
        # `force_authenticate` pins this exact object onto the request, so it
        # must be refreshed before the view reads it - in production the user is
        # loaded fresh per request and this cannot go stale.
        self.user.refresh_from_db()
        self.client.force_authenticate(user=self.user)

        response = self.client.get("/api/v1/kyc/status/")
        self.assertEqual(response.data["tier"], 2)
        self.assertTrue(response.data["can_withdraw"])
        self.assertEqual(response.data["approved_case"]["status"], CaseStatus.APPROVED)


class ConsentTests(KycApiTestCase):
    def setUp(self):
        super().setUp()
        ProcessingConsent.objects.create(
            user=self.user, purpose=ConsentPurpose.MARKETING, legal_basis="consent", granted=True
        )
        ProcessingConsent.objects.create(
            user=self.user, purpose=ConsentPurpose.AML_MONITORING, legal_basis="legal_obligation", granted=True
        )

    def test_consent_list_is_scoped_to_the_user(self):
        other = User.objects.create_user(email="c2@example.com", password=PASSWORD)
        ProcessingConsent.objects.create(user=other, purpose=ConsentPurpose.MARKETING, legal_basis="consent")

        response = self.client.get("/api/v1/kyc/consents/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 2)

    def test_marketing_consent_can_be_withdrawn(self):
        response = self.client.post(f"/api/v1/kyc/consents/{ConsentPurpose.MARKETING}/withdraw/")
        self.assertEqual(response.status_code, 200, response.content)

        consent = ProcessingConsent.objects.get(user=self.user, purpose=ConsentPurpose.MARKETING)
        self.assertFalse(consent.granted)
        self.assertIsNotNone(consent.withdrawn_at)
        self.user.refresh_from_db()
        self.assertFalse(self.user.marketing_consent)

    def test_aml_consent_cannot_be_withdrawn_and_says_why(self):
        response = self.client.post(f"/api/v1/kyc/consents/{ConsentPurpose.AML_MONITORING}/withdraw/")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["error"]["code"], "consent_not_withdrawable")
        self.assertIn("legal obligation", response.data["error"]["message"])

        consent = ProcessingConsent.objects.get(user=self.user, purpose=ConsentPurpose.AML_MONITORING)
        self.assertTrue(consent.granted, "AML monitoring must survive a consent-withdrawal attempt")

    def test_withdrawal_is_recorded_not_deleted(self):
        self.client.post(f"/api/v1/kyc/consents/{ConsentPurpose.MARKETING}/withdraw/")
        self.assertEqual(
            ProcessingConsent.objects.filter(user=self.user, purpose=ConsentPurpose.MARKETING).count(), 1
        )


class RetentionServiceTests(KycApiTestCase):
    def test_held_document_blocks_erasure(self):
        case = services.get_or_create_case(self.user, 2)
        document = services.register_document(
            case, document_type=DocumentType.PASSPORT, uploaded_file=_jpeg()
        )
        self.assertFalse(document.is_erasure_eligible)

    def test_closing_the_relationship_stamps_retention(self):
        case = services.get_or_create_case(self.user, 2)
        services.register_document(case, document_type=DocumentType.PASSPORT, uploaded_file=_jpeg())

        count = services.close_relationship(self.user, reason="customer_closure")
        self.assertEqual(count, 1)

        document = IdentityDocument.objects.get(case=case)
        self.assertIsNotNone(document.retention_until)
        self.assertFalse(document.is_erasure_eligible, "Still under hold for the statutory period")
        self.assertGreater(document.retention_until, timezone.now() + timedelta(days=365 * 4))

    def test_purge_is_dry_run_by_default(self):
        case = services.get_or_create_case(self.user, 2)
        document = services.register_document(
            case, document_type=DocumentType.PASSPORT, uploaded_file=_jpeg()
        )
        document.legal_hold = False
        document.retention_until = timezone.now() - timedelta(days=1)
        document.save(update_fields=["legal_hold", "retention_until"])

        from apps.kyc.services import purge_eligible_documents

        self.assertEqual(len(purge_eligible_documents(dry_run=True)), 1)
        document.refresh_from_db()
        self.assertIsNone(document.purged_at)

        purge_eligible_documents(dry_run=False)
        document.refresh_from_db()
        self.assertIsNotNone(document.purged_at)
        self.assertEqual(document.status, DocumentStatus.PURGED)
        self.assertTrue(document.purge_evidence_ref)


class CaseTierThreeTests(KycApiTestCase):
    def test_tier_three_requires_source_of_funds_and_proof_of_address(self):
        case = services.get_or_create_case(self.user, CaseTier.TIER_3)
        services.submit_case(case, legal_name="Jane Doe", date_of_birth=date(1990, 4, 12))

        services.register_document(case, document_type=DocumentType.PASSPORT, uploaded_file=_jpeg())
        services.register_document(case, document_type=DocumentType.UTILITY_BILL, uploaded_file=_jpeg("bill.jpg"))
        services.record_liveness(case, status=LivenessCheckStatus.PASSED)
        services.record_source_of_funds(case, declared_source="employment", crypto_origin="exchange_purchase")

        for document in IdentityDocument.objects.filter(case=case):
            services.accept_document(document, self.reviewer)
        sof = case.source_of_funds.first()
        sof.status = DocumentStatus.ACCEPTED
        sof.save(update_fields=["status"])

        # EDD must be flagged *before* approval: that is what makes the senior
        # sign-off mandatory and stamps edd_approved_at.
        case.edd_required = True
        case.save(update_fields=["edd_required", "updated_at"])
        services.approve_case(case, self.reviewer, edd_approver=self.reviewer)

        self.user.refresh_from_db()
        self.assertEqual(services.evaluate_user_tier(self.user), KycTier.TIER_3)

    def test_incomplete_tier_three_does_not_promote(self):
        """A tier-3 case with no source of funds must not grant tier 3."""
        case = services.get_or_create_case(self.user, CaseTier.TIER_3)
        services.submit_case(case, legal_name="Jane Doe", date_of_birth=date(1990, 4, 12))
        services.register_document(case, document_type=DocumentType.PASSPORT, uploaded_file=_jpeg())
        services.record_liveness(case, status=LivenessCheckStatus.PASSED)
        services.accept_document(IdentityDocument.objects.get(case=case, document_type=DocumentType.PASSPORT), self.reviewer)
        services.approve_case(case, self.reviewer, edd_approver=self.reviewer)

        self.user.refresh_from_db()
        self.assertLess(services.evaluate_user_tier(self.user), KycTier.TIER_3)
