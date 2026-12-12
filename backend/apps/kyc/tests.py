"""Tests for the GDPR erasure vs. AMLR retention conflict.

The rule being asserted: a customer can ask to be forgotten, and the platform
must honour it for everything it is allowed to delete - but CDD records under a
five-year statutory retention duty are refused, with the reason recorded rather
than silently dropped.
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import ErasureRequest, ErasureRequestStatus, User
from apps.kyc.models import (
    CaseStatus,
    CaseTier,
    DocumentType,
    IdentityDocument,
    KycRefreshPolicy,
    LivenessCheck,
    ProcessingConsent,
    VerificationCase,
)


class KycTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="verified@example.com", password="test-password-123")
        self.case = VerificationCase.objects.create(
            user=self.user,
            tier=CaseTier.TIER_2,
            status=CaseStatus.SUBMITTED,
            legal_name="Jane Doe",
            submitted_at=timezone.now(),
            review_due_at=timezone.now() + timedelta(days=2),
        )
        self.document = IdentityDocument.objects.create(
            case=self.case,
            user=self.user,
            document_type=DocumentType.PASSPORT,
            issuing_country="IE",
            document_number_encrypted="enc:abcd1234",
            document_number_hash="h" * 64,
        )


class RetentionTests(KycTestCase):
    def test_new_document_is_under_legal_hold_by_default(self):
        """AMLR retention applies from the moment CDD is performed, not later."""
        self.assertTrue(self.document.legal_hold)
        self.assertIn("AMLR", self.document.legal_hold_reason)

    def test_held_document_is_not_erasure_eligible(self):
        self.assertFalse(self.document.is_erasure_eligible)

    def test_unheld_document_past_retention_is_erasure_eligible(self):
        self.document.legal_hold = False
        self.document.legal_hold_until = None
        self.document.retention_until = timezone.now() - timedelta(days=1)
        self.assertTrue(self.document.is_erasure_eligible)

    def test_unheld_document_within_retention_is_still_not_eligible(self):
        self.document.legal_hold = False
        self.document.retention_until = timezone.now() + timedelta(days=100)
        self.assertFalse(self.document.is_erasure_eligible)

    def test_erasure_request_records_the_refusal_reason(self):
        request = ErasureRequest.objects.create(
            user=self.user,
            status=ErasureRequestStatus.PARTIALLY_GRANTED,
            identity_verified=True,
            scope=["profile", "kyc_documents", "marketing"],
            granted_categories=["profile", "marketing"],
            refused_categories=["kyc_documents"],
            legal_hold_reasons=[
                {
                    "category": "kyc_documents",
                    "basis": "AMLR Art. 78 - CDD records retained 5 years after relationship ends",
                    "retention_until": (timezone.now() + timedelta(days=365 * 5)).isoformat(),
                }
            ],
            response_due_at=timezone.now() + timedelta(days=30),
        )
        self.assertEqual(request.refused_categories, ["kyc_documents"])
        self.assertEqual(request.status, ErasureRequestStatus.PARTIALLY_GRANTED)
        self.assertEqual(
            request.legal_hold_reasons[0]["basis"].split(" - ")[0],
            "AMLR Art. 78",
        )

    def test_marketing_consent_can_be_withdrawn_independently(self):
        ProcessingConsent.objects.create(
            user=self.user, purpose="marketing", legal_basis="consent", policy_version="1.0"
        )
        ProcessingConsent.objects.create(
            user=self.user, purpose="aml_monitoring", legal_basis="legal_obligation", policy_version="1.0"
        )

        marketing = ProcessingConsent.objects.get(user=self.user, purpose="marketing")
        marketing.granted = False
        marketing.withdrawn_at = timezone.now()
        marketing.save()

        aml = ProcessingConsent.objects.get(user=self.user, purpose="aml_monitoring")
        self.assertTrue(aml.granted, "Withdrawing marketing consent must not disable AML monitoring")
        self.assertEqual(aml.legal_basis, "legal_obligation")


class BiometricTests(KycTestCase):
    def test_biometric_template_storage_is_forbidden_at_the_database(self):
        """GDPR Art. 9: we keep the match outcome, never the template."""
        from django.db import transaction
        from django.db.utils import IntegrityError

        check = LivenessCheck(
            case=self.case,
            user=self.user,
            status="passed",
            match_score=0.97,
            liveness_score=0.99,
            biometric_template_stored=True,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            check.save()

    def test_liveness_outcome_can_be_stored(self):
        check = LivenessCheck.objects.create(
            case=self.case,
            user=self.user,
            status="passed",
            match_score=0.97,
            liveness_score=0.99,
            provider="manual",
            checked_at=timezone.now(),
        )
        self.assertFalse(check.biometric_template_stored)
        self.assertGreater(check.match_score, 0.9)


class CaseWorkflowTests(KycTestCase):
    def test_approved_case_requires_a_decision_timestamp(self):
        from django.db import transaction
        from django.db.utils import IntegrityError

        self.case.status = CaseStatus.APPROVED
        self.case.decided_at = None
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.case.save()

    def test_submitted_case_is_open(self):
        self.assertTrue(self.case.is_open)

    def test_overdue_detection(self):
        self.case.review_due_at = timezone.now() - timedelta(hours=1)
        self.assertTrue(self.case.is_overdue)

    def test_decided_case_is_not_overdue(self):
        self.case.review_due_at = timezone.now() - timedelta(hours=1)
        self.case.status = CaseStatus.APPROVED
        self.case.decided_at = timezone.now()
        self.case.save()
        self.assertFalse(self.case.is_overdue)

    def test_review_actions_form_an_ordered_trail(self):
        from apps.kyc.models import ReviewAction, ReviewActionType

        ReviewAction.objects.create(
            case=self.case, actor=self.user, action=ReviewActionType.VIEWED, comment="Opened"
        )
        ReviewAction.objects.create(
            case=self.case,
            actor=self.user,
            action=ReviewActionType.APPROVED,
            previous_status=CaseStatus.SUBMITTED,
            new_status=CaseStatus.APPROVED,
        )
        actions = list(self.case.review_actions.order_by("created_at").values_list("action", flat=True))
        self.assertEqual(actions, [ReviewActionType.VIEWED, ReviewActionType.APPROVED])

    def test_documents_survive_case_status_changes(self):
        """PROTECT on the case FK: a CDD record cannot be cascade-deleted."""
        from django.db.models import ProtectedError

        self.case.status = CaseStatus.REJECTED
        self.case.save()
        with self.assertRaises(ProtectedError):
            self.case.delete()


class RefreshPolicyTests(TestCase):
    def test_policies_are_seeded_for_every_risk_level(self):
        self.assertEqual(KycRefreshPolicy.objects.count(), 4)

    def test_high_risk_is_reviewed_more_often_than_low(self):
        low = KycRefreshPolicy.objects.get(risk_level="low")
        high = KycRefreshPolicy.objects.get(risk_level="high")
        self.assertLess(high.refresh_months, low.refresh_months)
