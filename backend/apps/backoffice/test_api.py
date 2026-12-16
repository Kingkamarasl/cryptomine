from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models import Sum
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accrual.models import AccrualEpoch
from apps.backoffice.models import PlatformAnnouncement, PlatformSetting, StaffAction
from apps.fleet.models import Facility, FacilityStatus, MaintenanceWindow, MiningRig, RigStatus, RigTelemetry
from apps.kyc.models import (
    CaseStatus,
    DocumentStatus,
    DocumentType,
    IdentityDocument,
    VerificationCase,
)
from apps.miners.models import (
    MinerEvent,
    MinerEventType,
    MinerRigAllocation,
    MinerRigAllocationStatus,
    MinerSku,
    VirtualMiner,
    VirtualMinerStatus,
)
from apps.pricing.models import Asset

User = get_user_model()
PASSWORD = "Test-password-2026!"


class CpanelApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="customer@example.com", password=PASSWORD)
        self.staff = User.objects.create_user(
            email="staff@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.admin = User.objects.create_superuser(email="admin@example.com", password=PASSWORD)
        self.admin.mfa_enabled = True
        self.admin.save(update_fields=["mfa_enabled"])

        compliance, _ = Group.objects.get_or_create(name="compliance")
        senior_group, _ = Group.objects.get_or_create(name="senior_compliance")
        self.reviewer = User.objects.create_user(
            email="reviewer@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.reviewer.groups.add(compliance)
        self.senior = User.objects.create_user(
            email="senior@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.senior.groups.add(compliance, senior_group)

    def make_case(self, user=None, **overrides):
        values = {
            "user": user or self.user,
            "tier": 2,
            "status": CaseStatus.SUBMITTED,
            "legal_name": "Jane Doe",
            "submitted_at": timezone.now(),
            "review_due_at": timezone.now() + timedelta(days=1),
        }
        values.update(overrides)
        return VerificationCase.objects.create(**values)

    def make_document(self, case, *, with_file: bool = False):
        from django.core.files.uploadedfile import SimpleUploadedFile

        values = {
            "case": case,
            "user": case.user,
            "document_type": DocumentType.PASSPORT,
            "issuing_country": "IE",
            "document_number_encrypted": "P1234567",
            "document_number_hash": "a" * 64,
            "full_name_on_document": "Jane Doe",
        }
        if with_file:
            values["front_image"] = SimpleUploadedFile(
                "passport.jpg",
                b"\xff\xd8\xff\xe0" + b"0" * 128,
                content_type="image/jpeg",
            )
        return IdentityDocument.objects.create(**values)

    def test_kyc_document_file_is_streamed_only_to_compliance_and_audited(self):
        case = self.make_case()
        document = self.make_document(case, with_file=True)
        url = f"/api/v1/backoffice/cpanel/kyc/documents/{document.pk}/file/"

        self.client.force_authenticate(self.staff)
        denied = self.client.get(url)
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(self.reviewer)
        allowed = self.client.get(url)
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed["Cache-Control"], "private, no-store")
        self.assertEqual(allowed["X-Content-Type-Options"], "nosniff")
        self.assertIn("inline", allowed["Content-Disposition"])

        listed = self.client.get(f"/api/v1/backoffice/cpanel/kyc/{case.pk}/documents/")
        row = listed.data["results"][0]
        self.assertEqual(row["image_url"], url)
        self.assertNotIn("media", row["image_url"])
        self.assertTrue(
            StaffAction.objects.filter(action="kyc.document.view", target_id=str(document.pk)).exists()
        )

    def test_non_staff_cannot_access_overview(self):
        self.client.force_authenticate(self.user)
        response = self.client.get("/api/v1/backoffice/cpanel/overview/")
        self.assertEqual(response.status_code, 403)

    def test_staff_can_access_overview(self):
        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/overview/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("counts", response.data)
        self.assertIn("staff", response.data)

    def test_staff_mfa_status(self):
        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/mfa/status/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["mfa_enabled"])

    def test_staff_without_mfa_can_read_but_cannot_mutate(self):
        no_mfa = User.objects.create_user(
            email="no-mfa@example.com", password=PASSWORD, is_staff=True, mfa_enabled=False
        )
        self.client.force_authenticate(no_mfa)

        self.assertEqual(self.client.get("/api/v1/backoffice/cpanel/overview/").status_code, 200)
        blocked = self.client.post(
            "/api/v1/backoffice/cpanel/announcements/",
            {
                "title": "Should fail",
                "body": "No MFA",
                "severity": "info",
                "audience": "all",
                "is_published": True,
            },
            format="json",
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("two-factor", str(blocked.data).lower())
        self.assertFalse(PlatformAnnouncement.objects.filter(title="Should fail").exists())

    def test_admin_mfa_middleware_redirects_unenrolled_staff(self):
        no_mfa = User.objects.create_superuser(email="admin-no-mfa@example.com", password=PASSWORD)
        self.client.force_login(no_mfa)

        blocked = self.client.get("/django-admin/")
        self.assertEqual(blocked.status_code, 302)
        self.assertIn("/cpanel?mfa=required", blocked["Location"])

        no_mfa.mfa_enabled = True
        no_mfa.save(update_fields=["mfa_enabled"])
        allowed = self.client.get("/django-admin/")
        self.assertEqual(allowed.status_code, 200)

    def test_superuser_cannot_demote_self(self):
        self.client.force_authenticate(self.admin)
        self_url = f"/api/v1/backoffice/cpanel/users/{self.admin.pk}/role/"

        self_demotion = self.client.patch(self_url, {"is_superuser": False, "reason": "test"}, format="json")
        self.assertEqual(self_demotion.status_code, 409)
        self.assertEqual(self_demotion.data["error"]["code"], "self_demotion_forbidden")

        self_staff_removal = self.client.patch(self_url, {"is_staff": False, "reason": "test"}, format="json")
        self.assertEqual(self_staff_removal.status_code, 409)

    def test_superuser_can_demote_a_different_superuser(self):
        other = User.objects.create_superuser(email="other-admin@example.com", password=PASSWORD)
        self.client.force_authenticate(self.admin)

        response = self.client.patch(
            f"/api/v1/backoffice/cpanel/users/{other.pk}/role/",
            {"is_superuser": False, "reason": "Reverted elevated access"},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        other.refresh_from_db()
        self.assertFalse(other.is_superuser)

    def test_non_superuser_cannot_view_config(self):
        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/config/")
        self.assertEqual(response.status_code, 403)

    def test_non_compliance_staff_cannot_list_kyc(self):
        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/kyc/")
        self.assertEqual(response.status_code, 403)

    def test_superuser_can_view_redacted_config_status(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/v1/backoffice/cpanel/config/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("email", response.data)
        self.assertIn("custody", response.data)

    def test_staff_role_change_requires_superuser_and_audits(self):
        self.client.force_authenticate(self.staff)
        denied = self.client.patch(
            f"/api/v1/backoffice/cpanel/users/{self.user.pk}/role/",
            {"is_staff": True, "reason": "Promote to support"},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f"/api/v1/backoffice/cpanel/users/{self.user.pk}/role/",
            {"is_staff": True, "group": "compliance", "reason": "Promote to compliance reviewer"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_staff)
        self.assertIn("compliance", self.user.groups.values_list("name", flat=True))
        self.assertTrue(StaffAction.objects.filter(action="staff.role_change", target_id=str(self.user.pk)).exists())

    def test_staff_can_create_announcement(self):
        self.client.force_authenticate(self.staff)
        response = self.client.post(
            "/api/v1/backoffice/cpanel/announcements/",
            {
                "title": "Scheduled maintenance",
                "body": "Deposits pause briefly during maintenance.",
                "severity": "warning",
                "audience": "all",
                "publish_from": timezone.now().isoformat(),
                "is_published": True,
                "pinned": True,
                "requires_acknowledgement": False,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(PlatformAnnouncement.objects.filter(title="Scheduled maintenance", created_by=self.staff).exists())

        announcement = PlatformAnnouncement.objects.get(title="Scheduled maintenance")
        updated = self.client.patch(
            f"/api/v1/backoffice/cpanel/announcements/{announcement.pk}/",
            {"title": "Maintenance complete", "body": "All systems are operating normally.", "is_published": True},
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        announcement.refresh_from_db()
        self.assertEqual(announcement.title, "Maintenance complete")
        self.assertEqual(announcement.body, "All systems are operating normally.")
        self.assertTrue(
            StaffAction.objects.filter(action="announcement.update", target_id=str(announcement.pk)).exists()
        )

        archived = self.client.delete(f"/api/v1/backoffice/cpanel/announcements/{announcement.pk}/")
        self.assertEqual(archived.status_code, 200, archived.content)
        announcement.refresh_from_db()
        self.assertFalse(announcement.is_published)
        self.assertFalse(announcement.pinned)
        self.assertTrue(
            StaffAction.objects.filter(action="announcement.archive", target_id=str(announcement.pk)).exists()
        )

    def test_dual_authorisation_setting_requires_a_different_approver(self):
        setting = PlatformSetting.objects.create(
            key="mining.test_ceiling",
            value="1",
            value_type="integer",
            requires_dual_authorisation=True,
        )
        self.client.force_authenticate(self.admin)
        requested = self.client.patch(
            f"/api/v1/backoffice/cpanel/settings/{setting.key}/",
            {"value": "2", "reason": "Raise operational ceiling"},
            format="json",
        )
        self.assertEqual(requested.status_code, 200, requested.content)
        setting.refresh_from_db()
        self.assertEqual(setting.value, "1")
        self.assertEqual(setting.pending_value, "2")

        same_approver = self.client.post(
            f"/api/v1/backoffice/cpanel/settings/{setting.key}/approve/",
            {"reason": "Approving my own change"},
            format="json",
        )
        self.assertEqual(same_approver.status_code, 409)
        self.assertEqual(same_approver.data["error"]["code"], "second_approver_required")

        second = User.objects.create_superuser(email="second-admin@example.com", password=PASSWORD)
        second.mfa_enabled = True
        second.save(update_fields=["mfa_enabled"])
        self.client.force_authenticate(second)
        approved = self.client.post(
            f"/api/v1/backoffice/cpanel/settings/{setting.key}/approve/",
            {"reason": "Independently reviewed"},
            format="json",
        )
        self.assertEqual(approved.status_code, 200, approved.content)
        setting.refresh_from_db()
        self.assertEqual(setting.value, "2")
        self.assertFalse(setting.pending_value)
        self.assertTrue(
            StaffAction.objects.filter(action="setting.approve", target_id=str(setting.pk)).exists()
        )

    def test_compliance_reviewer_can_review_kyc_documents(self):
        case = self.make_case()
        document = self.make_document(case)
        self.client.force_authenticate(self.reviewer)

        listed = self.client.get(f"/api/v1/backoffice/cpanel/kyc/{case.pk}/documents/")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.data["results"]), 1)

        denied = self.client.post(
            f"/api/v1/backoffice/cpanel/kyc/documents/{document.pk}/reject/",
            {"reason": ""},
            format="json",
        )
        self.assertEqual(denied.status_code, 400)

        accepted = self.client.post(
            f"/api/v1/backoffice/cpanel/kyc/documents/{document.pk}/accept/",
            {"reason": ""},
            format="json",
        )
        self.assertEqual(accepted.status_code, 200, accepted.content)
        document.refresh_from_db()
        self.assertEqual(document.status, DocumentStatus.ACCEPTED)
        self.assertEqual(document.reviewed_by, self.reviewer)
        self.assertTrue(StaffAction.objects.filter(action="kyc.document.accept", target_id=str(document.pk)).exists())

    def test_edd_approval_requires_senior_compliance(self):
        case = self.make_case(edd_required=True, risk_level="high")

        self.client.force_authenticate(self.reviewer)
        denied = self.client.post(
            f"/api/v1/backoffice/cpanel/kyc/{case.pk}/approve/",
            {"reason": "Documents look complete", "risk_level": "high"},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.data["error"]["code"], "senior_approval_required")
        case.refresh_from_db()
        self.assertEqual(case.status, CaseStatus.SUBMITTED)

        self.client.force_authenticate(self.senior)
        approved = self.client.post(
            f"/api/v1/backoffice/cpanel/kyc/{case.pk}/approve/",
            {"reason": "EDD evidence reviewed", "risk_level": "high"},
            format="json",
        )
        self.assertEqual(approved.status_code, 200, approved.content)
        case.refresh_from_db()
        self.assertEqual(case.status, CaseStatus.APPROVED)
        self.assertEqual(case.edd_approved_by, self.senior)


    def test_overview_queues_count_pending_withdrawals_and_overdue_kyc(self):
        from apps.wallets.models import WebhookEvent, Withdrawal, WithdrawalStatus

        asset = Asset.objects.get(slug="bitcoin-btc")

        def make_withdrawal(key, **overrides):
            values = {
                "user": self.user,
                "asset": asset,
                "destination_address": "bc1qexampleaddress",
                "address_type": "segyw",
                "amount": Decimal("0.5"),
                "total_debited": Decimal("0.5"),
                "eur_value": Decimal("100"),
                "status": WithdrawalStatus.PENDING_APPROVAL,
                "requested_at": timezone.now(),
                "idempotency_key": key,
            }
            values.update(overrides)
            return Withdrawal.objects.create(**values)

        oldest_at = timezone.now() - timedelta(hours=2)
        make_withdrawal("queue-first", requested_at=oldest_at)
        make_withdrawal(
            "queue-second",
            approved_by=self.staff,
            approved_at=timezone.now() - timedelta(hours=1),
            requested_at=timezone.now() - timedelta(hours=1),
        )
        make_withdrawal(
            "queue-both-approved",
            approved_by=self.staff,
            second_approved_by=self.reviewer,
            requested_at=timezone.now() - timedelta(minutes=30),
        )
        make_withdrawal(
            "queue-confirmed",
            status=WithdrawalStatus.CONFIRMED,
            requested_at=timezone.now() - timedelta(hours=3),
        )

        self.make_case(review_due_at=timezone.now() - timedelta(hours=1))  # submitted, overdue
        self.make_case(status=CaseStatus.IN_REVIEW, review_due_at=timezone.now() + timedelta(days=1))
        self.make_case(
            status=CaseStatus.APPROVED,
            review_due_at=timezone.now() - timedelta(days=1),
            decided_at=timezone.now(),
        )

        recent = WebhookEvent.objects.create(event_id="wh-recent", event_type="deposit.received", status="failed")
        processed = WebhookEvent.objects.create(event_id="wh-ok", event_type="deposit.received", status="processed")
        old = WebhookEvent.objects.create(event_id="wh-old", event_type="deposit.received", status="failed")
        old_at = timezone.now() - timedelta(hours=48)
        WebhookEvent.objects.filter(pk=old.pk).update(created_at=old_at, received_at=old_at)
        for event in (recent, processed, old):
            event.refresh_from_db()

        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/overview/")
        self.assertEqual(response.status_code, 200, response.content)
        queues = response.data["queues"]
        self.assertEqual(queues["withdrawals_awaiting_first"], 1)
        self.assertEqual(queues["withdrawals_awaiting_second"], 1)
        self.assertEqual(queues["withdrawals_oldest_pending_at"], oldest_at.isoformat())
        self.assertEqual(queues["kyc_open"], 2)
        self.assertEqual(queues["kyc_overdue"], 1)
        self.assertEqual(queues["failed_webhooks_24h"], 1)
        # Existing counts/risk are untouched.
        self.assertEqual(response.data["counts"]["withdrawals_pending"], 3)
        self.assertEqual(response.data["counts"]["kyc_open"], 2)
        self.assertEqual(response.data["counts"]["failed_webhooks"], 2)
        self.assertIn("custody_api_failures_24h", response.data["risk"])

    def test_users_list_filters(self):
        User.objects.create_user(
            email="filter-active@example.com", password=PASSWORD, status="active", kyc_tier=2
        )
        User.objects.create_user(
            email="filter-suspended@example.com", password=PASSWORD, status="suspended", kyc_tier=0
        )
        self.client.force_authenticate(self.staff)

        by_tier_status = self.client.get("/api/v1/backoffice/cpanel/users/?status=active&kyc_tier=2")
        self.assertEqual(by_tier_status.status_code, 200, by_tier_status.content)
        self.assertEqual([row["email"] for row in by_tier_status.data["results"]], ["filter-active@example.com"])

        staff_only = self.client.get("/api/v1/backoffice/cpanel/users/?is_staff=true")
        staff_emails = {row["email"] for row in staff_only.data["results"]}
        self.assertIn("staff@example.com", staff_emails)
        self.assertNotIn("customer@example.com", staff_emails)

        non_staff_active_tier0 = self.client.get(
            "/api/v1/backoffice/cpanel/users/?is_staff=false&status=pending&kyc_tier=0&search=customer@"
        )
        self.assertEqual(
            [row["email"] for row in non_staff_active_tier0.data["results"]], ["customer@example.com"]
        )

        combined_no_match = self.client.get(
            "/api/v1/backoffice/cpanel/users/?search=filter-active&status=suspended"
        )
        self.assertEqual(combined_no_match.data["count"], 0)

    def test_withdrawals_list_status_and_search_filters(self):
        from apps.wallets.models import Withdrawal, WithdrawalStatus

        asset = Asset.objects.get(slug="bitcoin-btc")
        other = User.objects.create_user(email="bob-withdraw@example.com", password=PASSWORD)

        def make_withdrawal(key, user, status):
            return Withdrawal.objects.create(
                user=user,
                asset=asset,
                destination_address="bc1qexampleaddress",
                address_type="segyw",
                amount=Decimal("0.5"),
                total_debited=Decimal("0.5"),
                eur_value=Decimal("100"),
                status=status,
                idempotency_key=key,
            )

        pending_mine = make_withdrawal("filter-pending-mine", self.user, WithdrawalStatus.PENDING_APPROVAL)
        confirmed_mine = make_withdrawal("filter-confirmed-mine", self.user, WithdrawalStatus.CONFIRMED)
        pending_bob = make_withdrawal("filter-pending-bob", other, WithdrawalStatus.PENDING_APPROVAL)

        self.client.force_authenticate(self.staff)
        by_status = self.client.get("/api/v1/backoffice/cpanel/withdrawals/?status=pending_approval")
        self.assertEqual(
            {row["id"] for row in by_status.data["results"]},
            {str(pending_mine.pk), str(pending_bob.pk)},
        )

        by_search = self.client.get("/api/v1/backoffice/cpanel/withdrawals/?search=bob-withdraw@")
        self.assertEqual([row["id"] for row in by_search.data["results"]], [str(pending_bob.pk)])

        combined = self.client.get(
            "/api/v1/backoffice/cpanel/withdrawals/?status=confirmed&search=customer@"
        )
        self.assertEqual([row["id"] for row in combined.data["results"]], [str(confirmed_mine.pk)])

    def test_kyc_list_risk_level_and_overdue_filters(self):
        overdue_low = self.make_case(risk_level="low", review_due_at=timezone.now() - timedelta(hours=1))
        fresh_high = self.make_case(risk_level="high", review_due_at=timezone.now() + timedelta(days=1))
        overdue_medium = self.make_case(
            status=CaseStatus.IN_REVIEW,
            risk_level="medium",
            review_due_at=timezone.now() - timedelta(hours=2),
        )
        decided_low = self.make_case(
            status=CaseStatus.APPROVED,
            risk_level="low",
            review_due_at=timezone.now() - timedelta(days=1),
            decided_at=timezone.now(),
        )

        self.client.force_authenticate(self.reviewer)

        def listed_ids(query):
            response = self.client.get(f"/api/v1/backoffice/cpanel/kyc/?{query}")
            self.assertEqual(response.status_code, 200, response.content)
            return {row["id"] for row in response.data["results"]}

        self.assertEqual(listed_ids("risk_level=high"), {str(fresh_high.pk)})
        self.assertEqual(listed_ids("overdue=true"), {str(overdue_low.pk), str(overdue_medium.pk)})
        self.assertEqual(listed_ids("overdue=true&risk_level=low"), {str(overdue_low.pk)})
        self.assertEqual(
            listed_ids("status=submitted"),
            {str(overdue_low.pk), str(fresh_high.pk)},
        )
        # overdue only filters when exactly "true"; other values are ignored.
        self.assertEqual(
            listed_ids("overdue=false"),
            {str(overdue_low.pk), str(fresh_high.pk), str(overdue_medium.pk), str(decided_low.pk)},
        )

    def test_audit_list_filters(self):
        base = timezone.now() - timedelta(days=3)
        withdrawal_row = StaffAction.objects.create(
            actor=self.staff, category="custody", action="withdrawal.approve", description="Approved"
        )
        miner_row = StaffAction.objects.create(
            actor=self.staff, category="fleet", action="miner.update", description="Updated"
        )
        status_row = StaffAction.objects.create(
            actor=self.reviewer, category="account", action="user.status_change", description="Changed"
        )
        for row, offset in ((withdrawal_row, 0), (miner_row, 1), (status_row, 2)):
            StaffAction.objects.filter(pk=row.pk).update(performed_at=base + timedelta(days=offset))

        self.client.force_authenticate(self.staff)

        def listed_ids(query):
            response = self.client.get(f"/api/v1/backoffice/cpanel/audit/?{query}")
            self.assertEqual(response.status_code, 200, response.content)
            return {row["id"] for row in response.data["results"]}

        self.assertEqual(listed_ids("action=WITHDRAWAL"), {str(withdrawal_row.pk)})
        self.assertEqual(listed_ids("actor=reviewer@"), {str(status_row.pk)})
        self.assertEqual(listed_ids("category=fleet"), {str(miner_row.pk)})

        from urllib.parse import urlencode

        window_query = urlencode({
            "from": (base + timedelta(days=1)).isoformat(),
            "to": (base + timedelta(days=1, hours=1)).isoformat(),
        })
        self.assertEqual(
            listed_ids(window_query),
            {str(miner_row.pk)},
        )
        # Invalid datetimes are ignored rather than erroring.
        self.assertEqual(
            listed_ids("from=not-a-date&to=also-not-a-date"),
            {str(withdrawal_row.pk), str(miner_row.pk), str(status_row.pk)},
        )


class CpanelMinerAdminApiTests(APITestCase):
    """Catalogue and virtual-miner provisioning through the control panel."""

    def setUp(self):
        self.customer = User.objects.create_user(email="miner-customer@example.com", password=PASSWORD)
        self.staff = User.objects.create_user(
            email="fleet-staff@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.no_mfa = User.objects.create_user(
            email="fleet-no-mfa@example.com", password=PASSWORD, is_staff=True, mfa_enabled=False
        )
        self.sku_url = "/api/v1/backoffice/cpanel/miner-skus/"
        self.miners_url = "/api/v1/backoffice/cpanel/miners/"

    def sku_payload(self, **overrides):
        payload = {
            "name": "ASIC · S21 class",
            "slug": "asic-s21-test",
            "tier_name": "ASIC",
            "hardware_class": "asic",
            "reference_hardware": "Bitmain Antminer S21",
            "algorithm": "sha256",
            "reward_asset": "bitcoin-btc",
            "rental_asset": "usdt-tron",
            "base_hashrate_ths": "200",
            "base_power_w": "3500",
            "rental_price": "250",
            "billing_period": "month",
            "min_term_periods": 1,
            "max_term_periods": 12,
            "platform_fee_bps": 1000,
            "meter_electricity": True,
            "total_supply": 25,
            "requires_kyc_tier": 1,
            "is_featured": True,
            "is_active": True,
            "sort_order": 10,
            "specs": {"manufacturer": "Bitmain", "cooling": "air"},
            "reason": "Initial catalogue entry",
        }
        payload.update(overrides)
        return payload

    def make_sku(self, **overrides):
        payload = self.sku_payload(**overrides)
        payload.pop("reason")
        payload["reward_asset"] = Asset.objects.get(slug=payload["reward_asset"])
        payload["rental_asset"] = Asset.objects.get(slug=payload["rental_asset"])
        sku = MinerSku.objects.create(**payload)
        sku.refresh_from_db()
        return sku

    def make_miner(self, sku=None):
        sku = sku or self.make_sku()
        return VirtualMiner.objects.create(
            user=self.customer,
            sku=sku,
            algorithm=sku.algorithm,
            reward_asset=sku.reward_asset,
            base_hashrate_ths=sku.base_hashrate_ths,
            effective_hashrate_ths=sku.base_hashrate_ths,
            base_power_w=sku.base_power_w,
            effective_power_w=sku.base_power_w,
            effective_efficiency_jth=sku.base_efficiency_jth,
            status=VirtualMinerStatus.ACTIVE,
            started_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=30),
        )

    def test_staff_can_create_list_and_update_asic_gpu_cpu_skus(self):
        self.client.force_authenticate(self.staff)

        asic = self.client.post(self.sku_url, self.sku_payload(), format="json")
        self.assertEqual(asic.status_code, 201, asic.content)
        self.assertEqual(Decimal(asic.data["base_efficiency_jth"]), Decimal("17.5"))

        gpu = self.client.post(
            self.sku_url,
            self.sku_payload(
                name="GPU · 8× RTX 4090 rig class",
                slug="gpu-8x4090-test",
                tier_name="GPU",
                hardware_class="gpu",
                reference_hardware="8× NVIDIA RTX 4090 rig",
                algorithm="ethash",
                reward_asset="ether-evm",
                base_hashrate_ths="0.12",
                base_power_w="3600",
                rental_price="80",
                total_supply=10,
                sort_order=20,
            ),
            format="json",
        )
        self.assertEqual(gpu.status_code, 201, gpu.content)
        self.assertEqual(Decimal(gpu.data["base_efficiency_jth"]), Decimal("30000"))

        cpu = self.client.post(
            self.sku_url,
            self.sku_payload(
                name="CPU · EPYC 7742 node",
                slug="cpu-epyc-test",
                tier_name="CPU",
                hardware_class="cpu",
                reference_hardware="AMD EPYC 7742 node",
                algorithm="randomx",
                reward_asset="ether-evm",
                base_hashrate_ths="0.002",
                base_power_w="300",
                rental_price="20",
                total_supply=10,
                is_active=False,
                sort_order=30,
            ),
            format="json",
        )
        self.assertEqual(cpu.status_code, 201, cpu.content)
        self.assertEqual(Decimal(cpu.data["base_efficiency_jth"]), Decimal("150000"))

        self.assertTrue(
            StaffAction.objects.filter(
                category="fleet", action="miner_sku.create", target_id=str(asic.data["id"])
            ).exists()
        )

        updated = self.client.patch(
            f"{self.sku_url}{asic.data['id']}/",
            {"name": "ASIC · S21 class (revised)", "rental_price": "260", "reason": "Catalogue price review"},
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        self.assertEqual(updated.data["name"], "ASIC · S21 class (revised)")
        self.assertEqual(Decimal(updated.data["rental_price"]), Decimal("260"))
        sku = MinerSku.objects.get(pk=asic.data["id"])
        self.assertEqual(Decimal(sku.base_efficiency_jth), Decimal("17.5"))

        update_audit = StaffAction.objects.get(
            action="miner_sku.update", target_id=str(asic.data["id"])
        )
        self.assertEqual(update_audit.before_state["name"], "ASIC · S21 class")
        self.assertEqual(update_audit.after_state["name"], "ASIC · S21 class (revised)")
        self.assertEqual(update_audit.reason, "Catalogue price review")

        listed = self.client.get(self.sku_url)
        self.assertEqual(listed.status_code, 200, listed.content)
        slugs = {row["slug"] for row in listed.data}
        self.assertEqual(slugs, {"asic-s21-test", "gpu-8x4090-test", "cpu-epyc-test"})
        retired = next(row for row in listed.data if row["slug"] == "cpu-epyc-test")
        self.assertFalse(retired["is_active"])

    def test_sku_slug_validation_and_reason_are_enforced(self):
        self.client.force_authenticate(self.staff)

        self.assertEqual(self.client.post(self.sku_url, self.sku_payload(), format="json").status_code, 201)

        duplicate = self.client.post(self.sku_url, self.sku_payload(name="Duplicate"), format="json")
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn("slug", duplicate.data["error"]["details"])

        invalid_slug = self.client.post(
            self.sku_url, self.sku_payload(name="Invalid slug", slug="Not A Slug!"), format="json"
        )
        self.assertEqual(invalid_slug.status_code, 400)
        self.assertIn("slug", invalid_slug.data["error"]["details"])

        missing_reason = self.sku_payload(name="No reason", slug="no-reason-test")
        missing_reason.pop("reason")
        denied = self.client.post(self.sku_url, missing_reason, format="json")
        self.assertEqual(denied.status_code, 400)
        self.assertIn("reason", denied.data["error"]["details"])

        created = MinerSku.objects.get(slug="asic-s21-test")
        missing_update_reason = self.client.patch(
            f"{self.sku_url}{created.pk}/", {"name": "No reason update"}, format="json"
        )
        self.assertEqual(missing_update_reason.status_code, 400)
        self.assertIn("reason", missing_update_reason.data["error"]["details"])

    def test_staff_without_mfa_or_customer_cannot_mutate_catalogue(self):
        self.client.force_authenticate(self.no_mfa)
        no_mfa = self.client.post(self.sku_url, self.sku_payload(), format="json")
        self.assertEqual(no_mfa.status_code, 403)
        self.assertIn("two-factor", str(no_mfa.data).lower())

        self.client.force_authenticate(self.customer)
        customer = self.client.post(self.sku_url, self.sku_payload(), format="json")
        self.assertEqual(customer.status_code, 403)
        self.assertFalse(MinerSku.objects.filter(slug="asic-s21-test").exists())

    def test_staff_can_provision_and_update_a_customer_miner(self):
        sku = self.make_sku()
        self.client.force_authenticate(self.staff)
        expires_at = timezone.now() + timedelta(days=90)

        active_payload = {
            "user_email": self.customer.email,
            "sku": sku.slug,
            "name": "Customer contract",
            "status": "active",
            "term_periods": 3,
            "billing_period": "month",
            "auto_renew": True,
            "started_at": timezone.now().isoformat(),
            "expires_at": expires_at.isoformat(),
            "notes": "Provisioned from a support request",
            "allocation_note": "Rack A",
            "is_sandbox": False,
            "reason": "Customer completed a support-assisted purchase",
        }
        blocked_active = self.client.post(self.miners_url, active_payload, format="json")
        self.assertEqual(blocked_active.status_code, 409, blocked_active.content)
        self.assertEqual(blocked_active.data["error"]["code"], "physical_capacity_required")
        self.assertFalse(VirtualMiner.objects.exists())

        active_payload["status"] = "provisioning"
        active_payload.pop("started_at")
        response = self.client.post(self.miners_url, active_payload, format="json")
        self.assertEqual(response.status_code, 201, response.content)

        miner = VirtualMiner.objects.get(pk=response.data["id"])
        self.assertEqual(miner.user, self.customer)
        self.assertEqual(miner.algorithm, sku.algorithm)
        self.assertEqual(miner.reward_asset_id, sku.reward_asset_id)
        self.assertEqual(miner.base_hashrate_ths, sku.base_hashrate_ths)
        self.assertEqual(miner.bonus_hashrate_ths, Decimal("0"))
        self.assertEqual(miner.effective_hashrate_ths, sku.base_hashrate_ths)
        self.assertEqual(miner.base_power_w, sku.base_power_w)
        self.assertEqual(miner.effective_power_w, sku.base_power_w)
        self.assertEqual(miner.effective_efficiency_jth, sku.base_efficiency_jth)
        self.assertEqual(miner.billing_period, "month")
        self.assertIsNotNone(miner.provisioned_at)
        self.assertIsNone(miner.started_at)
        self.assertFalse(miner.is_sandbox)

        event = MinerEvent.objects.get(miner=miner, event_type=MinerEventType.PROVISIONED)
        self.assertEqual(event.actor, self.staff)
        audit = StaffAction.objects.get(action="miner.provision", target_id=str(miner.pk))
        self.assertEqual(audit.category, "fleet")
        self.assertEqual(audit.target_user, self.customer)
        self.assertEqual(audit.after_state["sku"], sku.slug)
        self.assertEqual(audit.reason, "Customer completed a support-assisted purchase")

        updated = self.client.patch(
            f"{self.miners_url}{miner.pk}/",
            {
                "name": "Customer contract (renamed)",
                "status": "suspended",
                "term_periods": 2,
                "billing_period": "week",
                "auto_renew": False,
                "uptime_pct": "98.765",
                "expires_at": (timezone.now() + timedelta(days=30)).isoformat(),
                "notes": "Suspended at customer request",
                "allocation_note": "Rack B",
                "reason": "Customer requested a temporary pause",
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        miner.refresh_from_db()
        self.assertEqual(miner.name, "Customer contract (renamed)")
        self.assertEqual(miner.status, VirtualMinerStatus.SUSPENDED)
        self.assertEqual(miner.term_periods, 2)
        self.assertEqual(miner.billing_period, "week")
        self.assertFalse(miner.auto_renew)
        self.assertEqual(miner.uptime_pct, Decimal("98.765"))
        self.assertEqual(miner.allocation_note, "Rack B")
        self.assertIsNotNone(miner.paused_at)
        self.assertTrue(
            MinerEvent.objects.filter(miner=miner, event_type=MinerEventType.SUSPENDED).exists()
        )
        update_audit = StaffAction.objects.get(action="miner.update", target_id=str(miner.pk))
        self.assertEqual(update_audit.reason, "Customer requested a temporary pause")
        self.assertEqual(update_audit.before_state["status"], "provisioning")
        self.assertEqual(update_audit.after_state["status"], "suspended")

    def test_active_miner_requires_expiry_and_contract_fields_cannot_be_overwritten(self):
        sku = self.make_sku()
        self.client.force_authenticate(self.staff)

        missing_expiry = self.client.post(
            self.miners_url,
            {
                "user_email": self.customer.email,
                "sku": sku.slug,
                "status": "active",
                "reason": "Provision without expiry",
            },
            format="json",
        )
        self.assertEqual(missing_expiry.status_code, 400)
        self.assertIn("expires_at", missing_expiry.data["error"]["details"])
        self.assertFalse(VirtualMiner.objects.exists())

        miner = self.make_miner(sku)
        cleared = self.client.patch(
            f"{self.miners_url}{miner.pk}/",
            {"status": "active", "expires_at": None, "reason": "Attempt to clear expiry"},
            format="json",
        )
        self.assertEqual(cleared.status_code, 400)
        self.assertIn("expires_at", cleared.data["error"]["details"])

        immutable = self.client.patch(
            f"{self.miners_url}{miner.pk}/",
            {"effective_hashrate_ths": "999", "reason": "Attempt to overwrite hashrate"},
            format="json",
        )
        self.assertEqual(immutable.status_code, 400)
        self.assertIn("effective_hashrate_ths", immutable.data["error"]["details"])
        miner.refresh_from_db()
        self.assertEqual(miner.effective_hashrate_ths, sku.base_hashrate_ths)

    def test_customer_and_staff_without_mfa_cannot_provision_or_update_miners(self):
        sku = self.make_sku()
        miner = self.make_miner(sku)
        payload = {
            "user_email": self.customer.email,
            "sku": sku.slug,
            "status": "provisioning",
            "reason": "Unauthorised attempt",
        }

        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.post(self.miners_url, payload, format="json").status_code, 403)
        self.assertEqual(
            self.client.patch(
                f"{self.miners_url}{miner.pk}/",
                {"notes": "Unauthorised", "reason": "Unauthorised attempt"},
                format="json",
            ).status_code,
            403,
        )

        self.client.force_authenticate(self.no_mfa)
        blocked = self.client.post(self.miners_url, payload, format="json")
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("two-factor", str(blocked.data).lower())
        self.assertEqual(VirtualMiner.objects.count(), 1)

    def test_existing_status_only_miner_patch_still_works(self):
        miner = self.make_miner()
        self.client.force_authenticate(self.staff)

        response = self.client.patch(
            f"{self.miners_url}{miner.pk}/",
            {"status": "paused", "reason": "Customer requested a pause"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["id"], str(miner.pk))
        self.assertEqual(response.data["status"], "paused")

        miner.refresh_from_db()
        self.assertEqual(miner.status, VirtualMinerStatus.PAUSED)
        self.assertTrue(
            StaffAction.objects.filter(
                action="miner.status_change",
                target_id=str(miner.pk),
                category="fleet",
                reason="Customer requested a pause",
            ).exists()
        )
        self.assertTrue(
            MinerEvent.objects.filter(miner=miner, event_type=MinerEventType.PAUSED).exists()
        )

    def test_staff_cannot_provision_for_own_account(self):
        sku = self.make_sku()
        self.client.force_authenticate(self.staff)

        response = self.client.post(
            self.miners_url,
            {"user_email": self.staff.email, "sku": sku.slug, "reason": "self test"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(VirtualMiner.objects.count(), 0)

    def test_provision_respects_sku_capacity(self):
        sku = self.make_sku(total_supply=1)
        self.client.force_authenticate(self.staff)
        payload = {"user_email": self.customer.email, "sku": sku.slug, "reason": "capacity test"}

        first = self.client.post(self.miners_url, payload, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(self.miners_url, payload, format="json")
        self.assertEqual(second.status_code, 409, second.content)
        self.assertEqual(VirtualMiner.objects.count(), 1)
        sku.refresh_from_db()
        self.assertEqual(sku.sold_count, 1)

    def test_miners_list_hardware_class_and_status_filters(self):
        asic_sku = self.make_sku()
        gpu_sku = self.make_sku(
            name="GPU · 8× RTX 4090 rig class",
            slug="gpu-8x4090-filter-test",
            tier_name="GPU",
            hardware_class="gpu",
            reference_hardware="8× NVIDIA RTX 4090 rig",
            algorithm="ethash",
            reward_asset="ether-evm",
            base_hashrate_ths="0.12",
            sort_order=20,
        )
        asic_active = self.make_miner(asic_sku)
        asic_paused = self.make_miner(asic_sku)
        asic_paused.status = VirtualMinerStatus.PAUSED
        asic_paused.save(update_fields=["status", "updated_at"])
        gpu_active = self.make_miner(gpu_sku)

        self.client.force_authenticate(self.staff)

        def listed_ids(query):
            response = self.client.get(f"{self.miners_url}?{query}")
            self.assertEqual(response.status_code, 200, response.content)
            return {row["id"] for row in response.data["results"]}

        self.assertEqual(
            listed_ids("hardware_class=asic"),
            {str(asic_active.pk), str(asic_paused.pk)},
        )
        self.assertEqual(listed_ids("hardware_class=gpu"), {str(gpu_active.pk)})
        self.assertEqual(listed_ids("status=paused"), {str(asic_paused.pk)})
        self.assertEqual(
            listed_ids("hardware_class=asic&status=active"),
            {str(asic_active.pk)},
        )

    def test_user_status_change_requires_compliance_role(self):
        # fleet-staff is staff but not in the compliance group and not a
        # superuser: freezing/unfreezing accounts is a compliance action.
        self.client.force_authenticate(self.staff)
        response = self.client.patch(
            f"/api/v1/backoffice/cpanel/users/{self.customer.pk}/",
            {"status": "suspended", "reason": "staff attempt"},
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.customer.refresh_from_db()
        self.assertNotEqual(self.customer.status, "suspended")


class CpanelRuntimeSettingsTests(APITestCase):
    """Seeded PlatformSetting controls actually govern runtime behaviour."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.superuser = User.objects.create_superuser(email="root@example.com", password=PASSWORD)
        self.superuser.mfa_enabled = True
        self.superuser.save(update_fields=["mfa_enabled", "updated_at"])
        self.superuser2 = User.objects.create_superuser(email="root2@example.com", password=PASSWORD)
        self.superuser2.mfa_enabled = True
        self.superuser2.save(update_fields=["mfa_enabled", "updated_at"])
        self.staff = User.objects.create_user(
            email="ops-staff@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.client.force_authenticate(self.superuser)

    def tearDown(self):
        from django.core.cache import cache

        from apps.accounts.sms import reset_backend

        cache.clear()
        reset_backend()

    def _set_setting(self, key, value, reason="test change"):
        return self.client.patch(
            f"/api/v1/backoffice/cpanel/settings/{key}/",
            {"value": value, "reason": reason},
            format="json",
        )

    def test_maintenance_mode_blocks_registration(self):
        from django.conf import settings as dj_settings

        from apps.accounts.services import RegistrationClosedError, register_user

        response = self._set_setting("maintenance_mode", "true")
        self.assertEqual(response.status_code, 200, response.content)

        with self.assertRaises(RegistrationClosedError):
            register_user(
                email="blocked@example.com",
                password=PASSWORD,
                country_of_residence="IE",
                tos_version=dj_settings.TOS_VERSION,
                privacy_version=dj_settings.PRIVACY_VERSION,
            )

    def test_travel_threshold_change_needs_dual_approval_then_applies(self):
        from django.core.cache import cache

        cache.clear()
        response = self._set_setting("travel_rule_threshold_eur", "500", reason="align with policy")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.data["pending"])

        cache.clear()
        meta = self.client.get("/api/v1/meta/")
        self.assertEqual(meta.data["compliance"]["travel_rule_threshold_eur"], 1000)

        self.client.force_authenticate(self.superuser2)
        approve = self.client.post(
            "/api/v1/backoffice/cpanel/settings/travel_rule_threshold_eur/approve/",
            {"reason": "reviewed"},
            format="json",
        )
        self.assertEqual(approve.status_code, 200, approve.content)

        cache.clear()
        meta = self.client.get("/api/v1/meta/")
        self.assertEqual(meta.data["compliance"]["travel_rule_threshold_eur"], 500)

    def test_invalid_email_backend_value_is_rejected(self):
        response = self._set_setting("email.backend", "carrier-pigeon")
        self.assertEqual(response.status_code, 400, response.content)

    def test_email_test_send_requires_superuser_and_delivers(self):
        from django.core import mail

        self.client.force_authenticate(self.staff)
        denied = self.client.post(
            "/api/v1/backoffice/cpanel/email/test/",
            {"to": "ops@example.com", "reason": "config check"},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(self.superuser)
        sent = self.client.post(
            "/api/v1/backoffice/cpanel/email/test/",
            {"to": "ops@example.com", "reason": "config check"},
            format="json",
        )
        self.assertEqual(sent.status_code, 200, sent.content)
        self.assertTrue(sent.data["sent"])
        self.assertEqual(mail.outbox[-1].to, ["ops@example.com"])

    def test_sms_test_uses_panel_dummy_override(self):
        from apps.accounts.sms import DummySmsBackend, reset_backend
        from apps.common.platform_settings import invalidate_platform_setting

        PlatformSetting.objects.update_or_create(
            key="sms.backend", defaults={"value": "dummy", "value_type": "string"}
        )
        invalidate_platform_setting("sms.backend")
        reset_backend()

        response = self.client.post(
            "/api/v1/backoffice/cpanel/sms/test/",
            {"phone": "+353851234567", "reason": "config check"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(DummySmsBackend.sent[-1]["to"], "+353851234567")


class CpanelProviderConfigTests(APITestCase):
    """Panel-managed SMTP/Twilio credentials: encrypted, masked, actually used."""

    url = "/api/v1/backoffice/cpanel/providers/"

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.superuser = User.objects.create_superuser(email="prov-root@example.com", password=PASSWORD)
        self.superuser.mfa_enabled = True
        self.superuser.save(update_fields=["mfa_enabled", "updated_at"])
        self.staff = User.objects.create_user(
            email="prov-staff@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.client.force_authenticate(self.superuser)

    def tearDown(self):
        from django.core.cache import cache

        from apps.accounts.sms import reset_backend

        cache.clear()
        reset_backend()

    def _patch(self, payload):
        return self.client.patch(self.url, payload, format="json")

    def test_get_requires_superuser_and_never_returns_secrets(self):
        saved = self._patch({
            "reason": "initial setup",
            "smtp_host": "smtp.example.com",
            "smtp_port": 2525,
            "smtp_username": "mailer@example.com",
            "smtp_password": "smtp-secret-pass",
            "sms_provider": "twilio",
            "sms_account_id": "AC1234567890",
            "sms_auth_secret": "twilio-secret-token",
            "sms_from_number": "+15551234567",
        })
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertTrue(saved.data["smtp_password_configured"])
        self.assertTrue(saved.data["sms_secret_configured"])
        self.assertNotIn(b"smtp-secret-pass", saved.content)
        self.assertNotIn(b"twilio-secret-token", saved.content)

        self.client.force_authenticate(self.staff)
        denied = self.client.get(self.url)
        self.assertEqual(denied.status_code, 403)

    def test_secrets_are_encrypted_at_rest_and_blank_keeps_saved_value(self):
        from django.db import connection

        created = self._patch({"reason": "setup", "smtp_password": "smtp-secret-pass", "sms_auth_secret": "twilio-secret-token"})
        self.assertEqual(created.status_code, 200, created.content)

        with connection.cursor() as cursor:
            cursor.execute("SELECT smtp_password, sms_auth_secret FROM backoffice_providerconfig")
            raw_password, raw_secret = cursor.fetchone()
        self.assertNotIn("smtp-secret-pass", raw_password)
        self.assertNotIn("twilio-secret-token", raw_secret)

        # Blank/absent secret fields keep the saved credentials.
        updated = self._patch({"reason": "port tweak", "smtp_port": 465, "smtp_password": ""})
        self.assertEqual(updated.status_code, 200, updated.content)
        self.assertTrue(updated.data["smtp_password_configured"])
        self.assertTrue(updated.data["sms_secret_configured"])

        # Decrypted in memory only, for the mailer/SMS senders.
        from apps.backoffice.models import ProviderConfig

        cfg = ProviderConfig.get_solo()
        self.assertEqual(cfg.smtp_password, "smtp-secret-pass")
        self.assertEqual(cfg.sms_auth_secret, "twilio-secret-token")

    def test_clear_flags_wipe_secrets(self):
        self._patch({"reason": "setup", "smtp_password": "smtp-secret-pass"})
        cleared = self._patch({"reason": "rotate out", "clear_smtp_password": True})
        self.assertEqual(cleared.status_code, 200, cleared.content)
        self.assertFalse(cleared.data["smtp_password_configured"])

    def test_invalid_port_and_provider_are_rejected(self):
        self.assertEqual(self._patch({"reason": "x", "smtp_port": 70000}).status_code, 400)
        self.assertEqual(self._patch({"reason": "x", "sms_provider": "pigeon"}).status_code, 400)
        self.assertEqual(self._patch({"smtp_host": "smtp.example.com"}).status_code, 400)  # reason required

    def test_mailer_uses_panel_smtp_settings(self):
        from apps.backoffice.models import PlatformSetting
        from apps.common.mailer import effective_from_email, get_connection
        from apps.common.platform_settings import invalidate_platform_setting

        PlatformSetting.objects.update_or_create(
            key="email.backend", defaults={"value": "smtp", "value_type": "string"}
        )
        invalidate_platform_setting("email.backend")
        saved = self._patch({
            "reason": "smtp setup",
            "smtp_host": "smtp.example.com",
            "smtp_port": 2525,
            "smtp_username": "mailer@example.com",
            "smtp_password": "smtp-secret-pass",
            "smtp_use_tls": True,
            "email_from_address": "hello@example.com",
        })
        self.assertEqual(saved.status_code, 200, saved.content)

        connection = get_connection()
        self.assertEqual(connection.host, "smtp.example.com")
        self.assertEqual(connection.port, 2525)
        self.assertEqual(connection.username, "mailer@example.com")
        self.assertEqual(connection.password, "smtp-secret-pass")
        self.assertTrue(connection.use_tls)
        self.assertEqual(effective_from_email(), "hello@example.com")

    def test_twilio_backend_sends_with_panel_credentials(self):
        import json
        from unittest.mock import patch

        from apps.accounts.sms import TwilioSmsBackend, send_sms

        saved = self._patch({
            "reason": "twilio setup",
            "sms_provider": "twilio",
            "sms_account_id": "ACtest123",
            "sms_auth_secret": "twilio-secret-token",
            "sms_from_number": "+15551234567",
        })
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertTrue(TwilioSmsBackend().is_configured())

        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"sid": "SM123", "status": "queued"}).encode()

        def fake_urlopen(request, timeout=10):
            captured["url"] = request.full_url
            captured["authorization"] = request.get_header("Authorization")
            captured["body"] = request.data.decode()
            return FakeResponse()

        with patch("apps.accounts.sms.urlopen", side_effect=fake_urlopen):
            result = send_sms("+353851234567", "hello")
        self.assertTrue(result["delivered"])
        self.assertEqual(result["sid"], "SM123")
        self.assertIn("ACtest123", captured["url"])
        self.assertTrue(captured["authorization"].startswith("Basic "))
        self.assertIn("Body=hello", captured["body"])

    def test_fystack_settings_encrypted_masked_and_used_by_client(self):
        import uuid

        from django.db import connection

        treasury_id = str(uuid.uuid4())
        saved = self._patch({
            "reason": "fystack setup",
            "fystack_base_url": "https://custody.example.test/api/v1",
            "fystack_api_key": "fy-key-secret-1",
            "fystack_api_secret": "fy-secret-pass-2",
            "fystack_webhook_public_key": "ab" * 32,
            "fystack_treasury_wallet_id": treasury_id,
            "fystack_user_wallet_type": "standard",
        })
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertTrue(saved.data["fystack_api_key_configured"])
        self.assertTrue(saved.data["fystack_api_secret_configured"])
        self.assertEqual(saved.data["fystack_treasury_wallet_id"], treasury_id)
        self.assertNotIn(b"fy-key-secret-1", saved.content)
        self.assertNotIn(b"fy-secret-pass-2", saved.content)

        with connection.cursor() as cursor:
            cursor.execute("SELECT fystack_api_key, fystack_api_secret FROM backoffice_providerconfig")
            raw_key, raw_secret = cursor.fetchone()
        self.assertNotIn("fy-key-secret-1", raw_key)
        self.assertNotIn("fy-secret-pass-2", raw_secret)

        from apps.wallets.fystack import FystackClient, effective_fystack_config

        effective = effective_fystack_config()
        self.assertEqual(effective["API_KEY"], "fy-key-secret-1")
        self.assertEqual(effective["API_SECRET"], "fy-secret-pass-2")
        self.assertEqual(effective["TREASURY_WALLET_ID"], treasury_id)
        client = FystackClient()
        self.assertTrue(client.configured)
        self.assertEqual(client.base_url, "https://custody.example.test/api/v1")

    def test_fystack_invalid_values_rejected_and_clear_wipes_secrets(self):
        self.assertEqual(self._patch({"reason": "x", "fystack_base_url": "ftp://x"}).status_code, 400)
        self.assertEqual(self._patch({"reason": "x", "fystack_treasury_wallet_id": "not-a-uuid"}).status_code, 400)
        self.assertEqual(self._patch({"reason": "x", "fystack_webhook_public_key": "xyz"}).status_code, 400)

        saved = self._patch({"reason": "setup", "fystack_api_key": "fy-key-secret-1"})
        self.assertEqual(saved.status_code, 200, saved.content)
        cleared = self._patch({"reason": "rotate out", "clear_fystack_api_key": True})
        self.assertEqual(cleared.status_code, 200, cleared.content)
        self.assertFalse(cleared.data["fystack_api_key_configured"])


class CpanelDashboardAndSearchTests(APITestCase):
    """Overview ``dashboard`` payload and the global staff search endpoint."""

    def setUp(self):
        from django.core.cache import cache

        from apps.accounts.sms import reset_backend

        cache.clear()
        reset_backend()
        self.customer = User.objects.create_user(email="dashboard-customer@example.com", password=PASSWORD)
        self.staff = User.objects.create_user(
            email="dashboard-staff@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )

    def tearDown(self):
        from django.core.cache import cache

        from apps.accounts.sms import reset_backend

        cache.clear()
        reset_backend()

    def make_sku(self, *, name="Dashboard SKU", slug="dashboard-sku-search", hardware_class="asic"):
        return MinerSku.objects.create(
            name=name,
            slug=slug,
            tier_name="ASIC",
            hardware_class=hardware_class,
            reference_hardware="Bitmain Antminer S21",
            algorithm="sha256",
            reward_asset=Asset.objects.get(slug="bitcoin-btc"),
            rental_asset=Asset.objects.get(slug="usdt-tron"),
            base_hashrate_ths=Decimal("200"),
            base_power_w=Decimal("3500"),
            rental_price=Decimal("250"),
            billing_period="month",
            total_supply=25,
        )

    def make_miner(self, user=None, sku=None, *, name="Dashboard contract"):
        sku = sku or self.make_sku()
        return VirtualMiner.objects.create(
            user=user or self.customer,
            sku=sku,
            name=name,
            algorithm=sku.algorithm,
            reward_asset=sku.reward_asset,
            base_hashrate_ths=sku.base_hashrate_ths,
            effective_hashrate_ths=sku.base_hashrate_ths,
            base_power_w=sku.base_power_w,
            effective_power_w=sku.base_power_w,
            effective_efficiency_jth=sku.base_efficiency_jth,
            status=VirtualMinerStatus.ACTIVE,
            started_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=30),
        )

    def make_withdrawal(self, user, key):
        from apps.wallets.models import Withdrawal, WithdrawalStatus

        return Withdrawal.objects.create(
            user=user,
            asset=Asset.objects.get(slug="bitcoin-btc"),
            destination_address="bc1qexampleaddress",
            address_type="segyw",
            amount=Decimal("0.5"),
            total_debited=Decimal("0.5"),
            eur_value=Decimal("100"),
            status=WithdrawalStatus.PENDING_APPROVAL,
            idempotency_key=key,
        )

    def make_case(self, user):
        return VerificationCase.objects.create(
            user=user,
            tier=2,
            status=CaseStatus.SUBMITTED,
            legal_name="Jane Doe",
            submitted_at=timezone.now(),
            review_due_at=timezone.now() + timedelta(days=1),
        )

    def get_overview_dashboard(self):
        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/overview/")
        self.assertEqual(response.status_code, 200, response.content)
        return response

    def test_overview_dashboard_shape_and_provider_health(self):
        response = self.get_overview_dashboard()
        # Existing keys are untouched.
        for key in ("staff", "counts", "queues", "risk"):
            self.assertIn(key, response.data)
        dashboard = response.data["dashboard"]
        self.assertEqual(set(dashboard), {"series", "last_epoch", "recent_audit", "provider_health"})
        self.assertEqual(set(dashboard["series"]), {"signups", "withdrawals", "kyc_cases"})
        health = dashboard["provider_health"]
        self.assertEqual(
            set(health),
            {
                "email_backend",
                "email_configured",
                "sms_backend",
                "sms_configured",
                "custody_configured",
                "field_encryption_configured",
            },
        )
        self.assertIsInstance(health["email_backend"], str)
        self.assertIsInstance(health["sms_backend"], str)
        for key in ("email_configured", "sms_configured", "custody_configured", "field_encryption_configured"):
            self.assertIsInstance(health[key], bool)
        # config.settings.test pins locmem mail and a test encryption/custody config.
        self.assertEqual(health["email_backend"], "django.core.mail.backends.locmem.EmailBackend")
        self.assertFalse(health["email_configured"])
        self.assertTrue(health["field_encryption_configured"])
        self.assertTrue(health["custody_configured"])

    def test_overview_dashboard_series_zero_filled_ending_today(self):
        from apps.wallets.models import Withdrawal

        today = timezone.localdate()
        start = today - timedelta(days=13)

        old_user = User.objects.create_user(email="dashboard-old@example.com", password=PASSWORD)
        User.objects.filter(pk=old_user.pk).update(created_at=timezone.now() - timedelta(days=3))
        withdrawal = self.make_withdrawal(self.customer, "dashboard-series-withdrawal")
        Withdrawal.objects.filter(pk=withdrawal.pk).update(created_at=timezone.now() - timedelta(days=2))
        case = self.make_case(self.customer)
        VerificationCase.objects.filter(pk=case.pk).update(created_at=timezone.now() - timedelta(days=5))

        dashboard = self.get_overview_dashboard().data["dashboard"]
        expected_dates = [(start + timedelta(days=offset)).isoformat() for offset in range(14)]
        by_date = {}
        for series_name in ("signups", "withdrawals", "kyc_cases"):
            series = dashboard["series"][series_name]
            self.assertEqual(len(series), 14)
            self.assertEqual([point["date"] for point in series], expected_dates)
            for point in series:
                self.assertEqual(set(point), {"date", "count"})
                self.assertIsInstance(point["count"], int)
            by_date[series_name] = {point["date"]: point["count"] for point in series}
            # Nothing was created 13 days ago: the series is zero-filled there.
            self.assertEqual(series[0]["count"], 0)

        self.assertGreaterEqual(by_date["signups"][(today - timedelta(days=3)).isoformat()], 1)
        self.assertGreaterEqual(by_date["signups"][today.isoformat()], 2)
        self.assertGreaterEqual(by_date["withdrawals"][(today - timedelta(days=2)).isoformat()], 1)
        self.assertGreaterEqual(by_date["kyc_cases"][(today - timedelta(days=5)).isoformat()], 1)

    def test_overview_dashboard_last_epoch_null_then_present(self):
        before = self.get_overview_dashboard().data["dashboard"]
        self.assertIsNone(before["last_epoch"])
        self.assertEqual(before["recent_audit"], [])

        older_end = timezone.now() - timedelta(days=2)
        newer_end = timezone.now() - timedelta(hours=1)
        AccrualEpoch.objects.create(
            algorithm="sha256",
            reward_asset=Asset.objects.get(slug="bitcoin-btc"),
            period_start=older_end - timedelta(days=1),
            period_end=older_end,
            status="settled",
            distributable_amount=Decimal("1"),
            total_distributed=Decimal("0.5"),
        )
        epoch = AccrualEpoch.objects.create(
            algorithm="sha256",
            reward_asset=Asset.objects.get(slug="bitcoin-btc"),
            period_start=newer_end - timedelta(days=1),
            period_end=newer_end,
            status="settled",
            distributable_amount=Decimal("1.5"),
            total_distributed=Decimal("1.25"),
        )
        epoch.refresh_from_db()

        dashboard = self.get_overview_dashboard().data["dashboard"]
        self.assertEqual(
            dashboard["last_epoch"],
            {
                "id": str(epoch.pk),
                "algorithm": "sha256",
                "status": "settled",
                "period_end": epoch.period_end.isoformat(),
                "distributable_amount": str(epoch.distributable_amount),
                "total_distributed": str(epoch.total_distributed),
            },
        )

    def test_overview_dashboard_recent_audit_ordering(self):
        base = timezone.now()
        oldest = StaffAction.objects.create(
            actor=self.staff, category="account", action="user.status_change", description="Oldest", reason="first"
        )
        middle = StaffAction.objects.create(
            actor=self.staff, category="fleet", action="miner.update", description="Middle", reason="second"
        )
        newest = StaffAction.objects.create(
            actor=self.staff, category="custody", action="withdrawal.approve", description="Newest", reason="third"
        )
        for row, offset in ((oldest, -2), (middle, -1), (newest, 0)):
            StaffAction.objects.filter(pk=row.pk).update(performed_at=base + timedelta(days=offset))
        newest.refresh_from_db()

        recent = self.get_overview_dashboard().data["dashboard"]["recent_audit"]
        self.assertEqual([row["action"] for row in recent], ["withdrawal.approve", "miner.update", "user.status_change"])
        self.assertEqual([row["id"] for row in recent], [str(newest.pk), str(middle.pk), str(oldest.pk)])
        self.assertEqual(set(recent[0]), {"id", "action", "actor_email", "performed_at", "reason"})
        self.assertEqual(recent[0]["actor_email"], self.staff.email)
        self.assertEqual(recent[0]["reason"], "third")
        self.assertEqual(recent[0]["performed_at"], newest.performed_at.isoformat())

    def test_search_short_query_returns_empty_groups(self):
        self.make_case(self.customer)
        self.client.force_authenticate(self.staff)

        stripped = self.client.get("/api/v1/backoffice/cpanel/search/?q=%20a%20")
        self.assertEqual(stripped.status_code, 200, stripped.content)
        self.assertEqual(
            stripped.data,
            {"query": "a", "users": [], "miners": [], "withdrawals": [], "kyc": []},
        )

        missing = self.client.get("/api/v1/backoffice/cpanel/search/")
        self.assertEqual(missing.status_code, 200, missing.content)
        self.assertEqual(missing.data["query"], "")
        self.assertEqual(missing.data["users"], [])

    def test_search_email_matches_all_groups(self):
        target = User.objects.create_user(email="search-target@example.com", password=PASSWORD, kyc_tier=2)
        miner = self.make_miner(target)
        withdrawal = self.make_withdrawal(target, "search-by-email")
        case = self.make_case(target)

        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/search/?q=search-target@")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["query"], "search-target@")

        self.assertEqual([row["id"] for row in response.data["users"]], [str(target.pk)])
        self.assertEqual(set(response.data["users"][0]), {"id", "email", "status", "kyc_tier", "is_staff"})
        self.assertEqual(response.data["users"][0]["email"], "search-target@example.com")
        self.assertEqual(response.data["users"][0]["kyc_tier"], 2)
        self.assertFalse(response.data["users"][0]["is_staff"])

        self.assertEqual([row["id"] for row in response.data["miners"]], [str(miner.pk)])
        self.assertEqual(set(response.data["miners"][0]), {"id", "name", "user_email", "status", "hardware_class"})
        self.assertEqual(response.data["miners"][0]["user_email"], "search-target@example.com")
        self.assertEqual(response.data["miners"][0]["hardware_class"], "asic")

        self.assertEqual([row["id"] for row in response.data["withdrawals"]], [str(withdrawal.pk)])
        self.assertEqual(set(response.data["withdrawals"][0]), {"id", "user_email", "asset", "amount", "status"})
        self.assertEqual(response.data["withdrawals"][0]["asset"], Asset.objects.get(slug="bitcoin-btc").symbol)
        withdrawal.refresh_from_db()
        self.assertEqual(response.data["withdrawals"][0]["amount"], str(withdrawal.amount))

        self.assertEqual([row["id"] for row in response.data["kyc"]], [str(case.pk)])
        self.assertEqual(set(response.data["kyc"][0]), {"id", "user_email", "tier", "status"})
        self.assertEqual(response.data["kyc"][0]["tier"], 2)

    def test_search_miner_by_sku_name(self):
        sku = self.make_sku(name="Unobtainium ASIC Z9", slug="unobtainium-z9-search", hardware_class="asic")
        miner = self.make_miner(self.customer, sku, name="Plain contract")

        self.client.force_authenticate(self.staff)
        response = self.client.get("/api/v1/backoffice/cpanel/search/?q=Unobtainium")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([row["id"] for row in response.data["miners"]], [str(miner.pk)])
        self.assertEqual(response.data["miners"][0]["name"], "Plain contract")
        self.assertEqual(response.data["miners"][0]["hardware_class"], "asic")
        self.assertEqual(response.data["users"], [])

    def test_search_withdrawal_by_email_and_uuid(self):
        target = User.objects.create_user(email="withdraw-search@example.com", password=PASSWORD)
        withdrawal = self.make_withdrawal(target, "search-withdrawal-by-email")

        self.client.force_authenticate(self.staff)
        by_email = self.client.get("/api/v1/backoffice/cpanel/search/?q=withdraw-search@")
        self.assertEqual(by_email.status_code, 200, by_email.content)
        self.assertEqual([row["id"] for row in by_email.data["withdrawals"]], [str(withdrawal.pk)])

        by_uuid = self.client.get(f"/api/v1/backoffice/cpanel/search/?q={withdrawal.pk}")
        self.assertEqual(by_uuid.status_code, 200, by_uuid.content)
        self.assertEqual([row["id"] for row in by_uuid.data["withdrawals"]], [str(withdrawal.pk)])
        self.assertEqual(by_uuid.data["users"], [])

    def test_search_requires_staff(self):
        self.client.force_authenticate(self.customer)
        response = self.client.get("/api/v1/backoffice/cpanel/search/?q=dashboard@")
        self.assertEqual(response.status_code, 403)


class CpanelRigApiTests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(email="rig-customer@example.com", password=PASSWORD)
        self.staff = User.objects.create_user(
            email="rig-staff@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.facility = Facility.objects.create(name="Rig Hall One", code="RIG-01", country="IS")
        self.sku = MinerSku.objects.create(
            name="Rig SKU", slug="rig-sku", algorithm="sha256",
            reward_asset=self.asset, rental_asset=self.asset,
            base_hashrate_ths=Decimal("100"), base_power_w=Decimal("3000"),
            rental_price=Decimal("10"),
        )
        self.miner = VirtualMiner.objects.create(
            user=self.customer, sku=self.sku, algorithm="sha256", reward_asset=self.asset,
            base_hashrate_ths=Decimal("100"), effective_hashrate_ths=Decimal("100"),
            status=VirtualMinerStatus.ACTIVE,
            expires_at=timezone.now() + timedelta(days=30),
        )
        self.rig = MiningRig.objects.create(
            facility=self.facility, name="Rig Alpha", serial_number="sn-rig-alpha",
            algorithm="sha256", nominal_hashrate_ths=Decimal("200"),
            measured_hashrate_ths=Decimal("180"), sellable_hashrate_ths=Decimal("150"),
            power_draw_w=Decimal("3200"), efficiency_jth=Decimal("16"),
            status=RigStatus.ONLINE,
        )
        self.miner.allocated_rigs.add(self.rig)
        self.rigs_url = "/api/v1/backoffice/cpanel/rigs/"
        self.detail_url = f"/api/v1/backoffice/cpanel/rigs/{self.rig.pk}/"

    def test_list_rigs_requires_staff(self):
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.get(self.rigs_url).status_code, 403)

    def test_staff_lists_rigs_with_allocated_count(self):
        self.client.force_authenticate(self.staff)
        response = self.client.get(self.rigs_url)
        self.assertEqual(response.status_code, 200, response.content)
        row = [r for r in response.data if r["id"] == str(self.rig.pk)][0]
        self.assertEqual(row["facility_code"], "RIG-01")
        self.assertEqual(row["allocated_miner_count"], 1)
        self.assertEqual(row["operating_mode"], "normal")

    def test_patch_controls_updates_rig_audits_and_events_allocated_miner(self):
        self.client.force_authenticate(self.staff)
        response = self.client.patch(
            self.detail_url,
            {"operating_mode": "turbo", "fan_mode": "max", "temp_limit_c": 95,
             "reason": "Heat wave prep"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["operating_mode"], "turbo")
        self.assertEqual(response.data["fan_mode"], "max")

        self.rig.refresh_from_db()
        self.assertEqual(self.rig.operating_mode, "turbo")
        self.assertTrue(StaffAction.objects.filter(
            action="rig.controls_update", target_id=str(self.rig.pk)
        ).exists())
        event = MinerEvent.objects.get(miner=self.miner, event_type=MinerEventType.HASHRATE_CHANGED)
        self.assertEqual(event.data["rig_id"], str(self.rig.pk))
        self.assertIn("operating_mode", event.data["changed"])

    def test_patch_controls_requires_reason(self):
        self.client.force_authenticate(self.staff)
        response = self.client.patch(
            self.detail_url, {"operating_mode": "eco"}, format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_fault_inject_and_clear_are_audited(self):
        self.client.force_authenticate(self.staff)
        injected = self.client.post(
            self.detail_url,
            {"fault_state": "board", "fault_board": 1,
             "fault_details": "Hashboard 02 fan failure", "reason": "Drill"},
            format="json",
        )
        self.assertEqual(injected.status_code, 200, injected.content)
        self.rig.refresh_from_db()
        self.assertEqual(self.rig.fault_state, "board")
        self.assertEqual(self.rig.fault_board, 1)
        self.assertIsNotNone(self.rig.fault_injected_at)
        self.assertTrue(StaffAction.objects.filter(
            action="rig.fault_inject", target_id=str(self.rig.pk)
        ).exists())

        cleared = self.client.post(
            self.detail_url,
            {"fault_state": "none", "reason": "Repaired"},
            format="json",
        )
        self.assertEqual(cleared.status_code, 200, cleared.content)
        self.rig.refresh_from_db()
        self.assertEqual(self.rig.fault_state, "none")
        self.assertIsNone(self.rig.fault_board)
        self.assertIsNone(self.rig.fault_injected_at)
        self.assertTrue(StaffAction.objects.filter(
            action="rig.fault_clear", target_id=str(self.rig.pk)
        ).exists())



class CpanelLegacyAllocationReconciliationTests(APITestCase):
    """Manual, audited backing assignment for existing unlinked contracts."""

    def setUp(self):
        self.customer = User.objects.create_user(email="legacy-customer@example.com", password=PASSWORD)
        self.staff = User.objects.create_user(
            email="legacy-fleet-staff@example.com",
            password=PASSWORD,
            is_staff=True,
            mfa_enabled=True,
        )
        self.no_mfa = User.objects.create_user(
            email="legacy-no-mfa@example.com",
            password=PASSWORD,
            is_staff=True,
            mfa_enabled=False,
        )
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.sku = MinerSku.objects.create(
            name="Legacy SHA256 Contract",
            slug="legacy-sha256-contract",
            algorithm="sha256",
            reward_asset=self.asset,
            rental_asset=self.asset,
            base_hashrate_ths=Decimal("100"),
            base_power_w=Decimal("3000"),
            rental_price=Decimal("10"),
        )
        self.miner = VirtualMiner.objects.create(
            user=self.customer,
            sku=self.sku,
            name="Legacy customer miner",
            algorithm="sha256",
            reward_asset=self.asset,
            base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            status=VirtualMinerStatus.ACTIVE,
            started_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=30),
        )
        self.facility = Facility.objects.create(
            name="Legacy Allocation Facility",
            code="LEG-01",
            country="IS",
            status=FacilityStatus.OPERATIONAL,
        )
        self.rig = self.make_rig(
            name="Legacy Rig A",
            serial_number="LEG-RIG-A",
            sellable="120",
            measured="120",
        )
        self.list_url = "/api/v1/backoffice/cpanel/allocations/reconciliation/"
        self.detail_url = f"{self.list_url}{self.miner.pk}/"

    def make_rig(self, *, name, serial_number, sellable, measured, algorithm="sha256", status_value=RigStatus.ONLINE):
        rig = MiningRig.objects.create(
            facility=self.facility,
            name=name,
            serial_number=serial_number,
            make="Test",
            model="SHA256 ASIC",
            algorithm=algorithm,
            nominal_hashrate_ths=Decimal(measured),
            measured_hashrate_ths=Decimal(measured),
            sellable_hashrate_ths=Decimal(sellable),
            power_draw_w=Decimal("3000"),
            efficiency_jth=Decimal("3"),
            status=status_value,
            is_sellable=True,
        )
        RigTelemetry.objects.create(
            rig=rig,
            hashrate_ths=Decimal(measured),
            power_actual_w=Decimal("3000"),
            uptime_seconds=900,
            is_mining=True,
            source="rig_agent",
        )
        return rig

    def test_staff_can_list_unbacked_contract_and_fresh_eligible_rigs(self):
        self.client.force_authenticate(self.staff)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.data["unbacked_miners"]), 1)
        self.assertEqual(response.data["unbacked_miners"][0]["id"], str(self.miner.pk))

        candidates = self.client.get(f"{self.list_url}?miner_id={self.miner.pk}")
        self.assertEqual(candidates.status_code, 200, candidates.content)
        self.assertEqual(len(candidates.data["eligible_rigs"]), 1)
        self.assertEqual(candidates.data["eligible_rigs"][0]["id"], str(self.rig.pk))
        self.assertEqual(
            Decimal(candidates.data["eligible_rigs"][0]["available_hashrate_ths"]),
            Decimal("120"),
        )

    def test_reconciliation_supports_multiple_rigs_and_writes_audit_and_timeline(self):
        second = self.make_rig(
            name="Legacy Rig B",
            serial_number="LEG-RIG-B",
            sellable="50",
            measured="50",
        )
        self.client.force_authenticate(self.staff)
        response = self.client.post(
            self.detail_url,
            {
                "allocations": [
                    {"rig_id": str(self.rig.pk), "hashrate_ths": "60"},
                    {"rig_id": str(second.pk), "hashrate_ths": "40"},
                ],
                "reason": "Verified physical serial numbers and collector feeds",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

        self.miner.refresh_from_db()
        self.assertEqual(self.miner.status, VirtualMinerStatus.ACTIVE)
        self.assertEqual(self.miner.effective_hashrate_ths, Decimal("100"))
        self.assertEqual(set(self.miner.allocated_rigs.values_list("pk", flat=True)), {self.rig.pk, second.pk})
        allocations = list(MinerRigAllocation.objects.filter(miner=self.miner, status=MinerRigAllocationStatus.ACTIVE))
        self.assertEqual(len(allocations), 2)
        self.assertEqual(
            sum((row.reserved_hashrate_ths for row in allocations), Decimal("0")),
            Decimal("100"),
        )
        self.assertTrue(MinerEvent.objects.filter(
            miner=self.miner,
            event_type=MinerEventType.RIG_REALLOCATED,
            actor=self.staff,
        ).exists())
        audit_row = StaffAction.objects.get(
            action="miner.physical_allocation_reconciled",
            target_id=str(self.miner.pk),
        )
        self.assertEqual(audit_row.actor, self.staff)
        self.assertEqual(audit_row.target_user, self.customer)
        self.assertEqual(audit_row.reason, "Verified physical serial numbers and collector feeds")

        remaining = self.client.get(self.list_url)
        self.assertEqual(remaining.status_code, 200)
        self.assertEqual(remaining.data["unbacked_miners"], [])

    def test_reconciliation_requires_exact_hashrate_and_is_atomic(self):
        self.client.force_authenticate(self.staff)
        response = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(self.rig.pk), "hashrate_ths": "99"}],
                "reason": "Attempted incomplete mapping",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertFalse(MinerRigAllocation.objects.filter(miner=self.miner).exists())
        self.assertFalse(self.miner.allocated_rigs.exists())
        self.assertFalse(StaffAction.objects.filter(action="miner.physical_allocation_reconciled").exists())

    def test_reconciliation_rejects_mismatched_algorithm_or_insufficient_capacity(self):
        other_algorithm = self.make_rig(
            name="Scrypt Rig",
            serial_number="LEG-RIG-SCRYPT",
            sellable="200",
            measured="200",
            algorithm="scrypt",
        )
        self.client.force_authenticate(self.staff)
        mismatch = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(other_algorithm.pk), "hashrate_ths": "100"}],
                "reason": "Wrong algorithm test",
            },
            format="json",
        )
        self.assertEqual(mismatch.status_code, 409, mismatch.content)
        too_much = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(self.rig.pk), "hashrate_ths": "130"}],
                "reason": "Above capacity test",
            },
            format="json",
        )
        self.assertEqual(too_much.status_code, 409, too_much.content)
        self.assertFalse(MinerRigAllocation.objects.filter(miner=self.miner).exists())

    def test_simulator_only_and_stale_telemetry_are_not_reconciliation_candidates(self):
        RigTelemetry.objects.filter(rig=self.rig).delete()
        RigTelemetry.objects.create(
            rig=self.rig,
            recorded_at=timezone.now() - timedelta(minutes=16),
            hashrate_ths=Decimal("120"),
            power_actual_w=Decimal("3000"),
            uptime_seconds=900,
            is_mining=True,
            source="simulator",
        )
        self.client.force_authenticate(self.staff)
        response = self.client.get(f"{self.list_url}?miner_id={self.miner.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["eligible_rigs"], [])

    def test_maintenance_and_offline_rigs_are_not_candidates(self):
        MaintenanceWindow.objects.create(
            rig=self.rig,
            reason="Scheduled maintenance",
            category="planned",
            started_at=timezone.now() - timedelta(minutes=1),
        )
        self.make_rig(
            name="Offline Rig",
            serial_number="LEG-RIG-OFFLINE",
            sellable="200",
            measured="200",
            status_value=RigStatus.OFFLINE,
        )
        self.client.force_authenticate(self.staff)
        response = self.client.get(f"{self.list_url}?miner_id={self.miner.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["eligible_rigs"], [])

    def test_m2m_only_legacy_mapping_can_be_reconciled_and_backfilled(self):
        self.miner.allocated_rigs.add(self.rig)
        self.client.force_authenticate(self.staff)
        response = self.client.get(f"{self.list_url}?miner_id={self.miner.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        miner_row = response.data["unbacked_miners"][0]
        self.assertEqual(miner_row["id"], str(self.miner.pk))
        self.assertEqual(len(miner_row["current_rigs"]), 1)
        self.assertTrue(miner_row["current_rigs"][0]["conservative_legacy_claim"])

        post = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(self.rig.pk), "hashrate_ths": "100"}],
                "reason": "Verified prior rig serial and collector evidence",
            },
            format="json",
        )
        self.assertEqual(post.status_code, 200, post.content)
        self.assertEqual(MinerRigAllocation.objects.filter(
            miner=self.miner, rig=self.rig, status=MinerRigAllocationStatus.ACTIVE
        ).count(), 1)
        self.assertEqual(set(self.miner.allocated_rigs.values_list("pk", flat=True)), {self.rig.pk})
        self.assertEqual(self.client.get(self.list_url).data["unbacked_miners"], [])

    def test_existing_active_allocations_can_be_replaced_and_old_claims_are_released(self):
        old = MinerRigAllocation.objects.create(
            order=None,
            rig=self.rig,
            miner=self.miner,
            unit_index=0,
            reserved_hashrate_ths=Decimal("100"),
            status=MinerRigAllocationStatus.ACTIVE,
            reserved_until=self.miner.expires_at,
            activated_at=timezone.now(),
        )
        self.miner.allocated_rigs.add(self.rig)
        replacement = self.make_rig(
            name="Legacy Rig Replacement",
            serial_number="LEG-RIG-REPLACEMENT",
            sellable="150",
            measured="150",
        )
        self.client.force_authenticate(self.staff)
        response = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(replacement.pk), "hashrate_ths": "100"}],
                "reason": "Replaced an unhealthy physical mapping",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

        old.refresh_from_db()
        self.assertEqual(old.status, MinerRigAllocationStatus.RELEASED)
        self.assertIn("Replaced by cpanel reconciliation", old.release_reason)
        current = MinerRigAllocation.objects.get(
            miner=self.miner, rig=replacement, status=MinerRigAllocationStatus.ACTIVE
        )
        self.assertEqual(current.reserved_hashrate_ths, Decimal("100"))
        self.assertEqual(set(self.miner.allocated_rigs.values_list("pk", flat=True)), {replacement.pk})
        event = MinerEvent.objects.get(
            miner=self.miner,
            event_type=MinerEventType.RIG_REALLOCATED,
            actor=self.staff,
        )
        self.assertEqual(event.data["released_allocation_rows"][0]["allocation_id"], str(old.pk))
        audit_row = StaffAction.objects.get(
            action="miner.physical_allocation_reconciled",
            target_id=str(self.miner.pk),
        )
        self.assertEqual(audit_row.before_state["physical_allocations"][0]["rig_id"], str(self.rig.pk))
        self.assertEqual(audit_row.after_state["released_allocation_rows"][0]["allocation_id"], str(old.pk))

    def test_reassignment_credits_only_own_prior_capacity_not_other_customers_claim(self):
        other = VirtualMiner.objects.create(
            user=self.customer,
            sku=self.sku,
            name="Other contract",
            algorithm="sha256",
            reward_asset=self.asset,
            base_hashrate_ths=Decimal("30"),
            effective_hashrate_ths=Decimal("30"),
            status=VirtualMinerStatus.ACTIVE,
            started_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=30),
        )
        self.rig.sellable_hashrate_ths = Decimal("120")
        self.rig.nominal_hashrate_ths = Decimal("120")
        self.rig.save(update_fields=["sellable_hashrate_ths", "nominal_hashrate_ths", "updated_at"])
        self.miner.effective_hashrate_ths = Decimal("110")
        self.miner.save(update_fields=["effective_hashrate_ths", "updated_at"])
        other_allocation = MinerRigAllocation.objects.create(
            order=None,
            rig=self.rig,
            miner=other,
            unit_index=0,
            reserved_hashrate_ths=Decimal("30"),
            status=MinerRigAllocationStatus.ACTIVE,
            reserved_until=other.expires_at,
            activated_at=timezone.now(),
        )
        other.allocated_rigs.add(self.rig)
        old = MinerRigAllocation.objects.create(
            order=None,
            rig=self.rig,
            miner=self.miner,
            unit_index=0,
            reserved_hashrate_ths=Decimal("100"),
            status=MinerRigAllocationStatus.ACTIVE,
            reserved_until=self.miner.expires_at,
            activated_at=timezone.now(),
        )
        self.miner.allocated_rigs.add(self.rig)
        spare = self.make_rig(
            name="Legacy Rig Spare",
            serial_number="LEG-RIG-SPARE",
            sellable="20",
            measured="20",
        )
        self.client.force_authenticate(self.staff)

        candidates = self.client.get(f"{self.list_url}?miner_id={self.miner.pk}")
        self.assertEqual(candidates.status_code, 200, candidates.content)
        by_id = {row["id"]: row for row in candidates.data["eligible_rigs"]}
        self.assertEqual(
            Decimal(by_id[str(self.rig.pk)]["available_hashrate_ths"]),
            Decimal("90"),
        )

        response = self.client.post(
            self.detail_url,
            {
                "allocations": [
                    {"rig_id": str(self.rig.pk), "hashrate_ths": "90"},
                    {"rig_id": str(spare.pk), "hashrate_ths": "20"},
                ],
                "reason": "Reassign while preserving another customer's physical claim",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        old.refresh_from_db()
        other_allocation.refresh_from_db()
        self.assertEqual(old.status, MinerRigAllocationStatus.RELEASED)
        self.assertEqual(other_allocation.status, MinerRigAllocationStatus.ACTIVE)
        self.assertEqual(other_allocation.reserved_hashrate_ths, Decimal("30"))
        self.assertEqual(
            MinerRigAllocation.objects.filter(miner=self.miner, status=MinerRigAllocationStatus.ACTIVE)
            .aggregate(total=Sum("reserved_hashrate_ths"))["total"],
            Decimal("110"),
        )
        self.assertEqual(
            MinerRigAllocation.objects.filter(
                miner=self.miner,
                rig=self.rig,
                status=MinerRigAllocationStatus.ACTIVE,
            ).aggregate(total=Sum("reserved_hashrate_ths"))["total"],
            Decimal("90"),
        )
        self.assertEqual(
            MinerRigAllocation.objects.filter(
                rig=self.rig,
                status=MinerRigAllocationStatus.ACTIVE,
            ).aggregate(total=Sum("reserved_hashrate_ths"))["total"],
            Decimal("120"),
        )

    def test_reassignment_to_offline_previous_rig_is_blocked_but_replacement_can_be_selected(self):
        old = MinerRigAllocation.objects.create(
            order=None,
            rig=self.rig,
            miner=self.miner,
            unit_index=0,
            reserved_hashrate_ths=Decimal("100"),
            status=MinerRigAllocationStatus.ACTIVE,
            reserved_until=self.miner.expires_at,
            activated_at=timezone.now(),
        )
        self.miner.allocated_rigs.add(self.rig)
        self.rig.status = RigStatus.OFFLINE
        self.rig.save(update_fields=["status", "updated_at"])
        replacement = self.make_rig(
            name="Online Replacement",
            serial_number="LEG-RIG-ONLINE-REPLACEMENT",
            sellable="150",
            measured="150",
        )
        self.client.force_authenticate(self.staff)
        candidates = self.client.get(f"{self.list_url}?miner_id={self.miner.pk}")
        self.assertEqual(candidates.status_code, 200, candidates.content)
        self.assertEqual([row["id"] for row in candidates.data["eligible_rigs"]], [str(replacement.pk)])

        response = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(replacement.pk), "hashrate_ths": "100"}],
                "reason": "Move contract off an offline rig",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        old.refresh_from_db()
        self.assertEqual(old.status, MinerRigAllocationStatus.RELEASED)

    def test_failed_reassignment_keeps_previous_active_mapping_intact(self):
        old = MinerRigAllocation.objects.create(
            order=None,
            rig=self.rig,
            miner=self.miner,
            unit_index=0,
            reserved_hashrate_ths=Decimal("100"),
            status=MinerRigAllocationStatus.ACTIVE,
            reserved_until=self.miner.expires_at,
            activated_at=timezone.now(),
        )
        self.miner.allocated_rigs.add(self.rig)
        too_small = self.make_rig(
            name="Too Small Replacement",
            serial_number="LEG-RIG-TOO-SMALL",
            sellable="50",
            measured="50",
        )
        self.client.force_authenticate(self.staff)
        response = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(too_small.pk), "hashrate_ths": "100"}],
                "reason": "Attempted replacement without enough measured capacity",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 409, response.content)
        old.refresh_from_db()
        self.assertEqual(old.status, MinerRigAllocationStatus.ACTIVE)
        self.assertEqual(set(self.miner.allocated_rigs.values_list("pk", flat=True)), {self.rig.pk})
        self.assertFalse(MinerRigAllocation.objects.filter(
            miner=self.miner, rig=too_small, status=MinerRigAllocationStatus.ACTIVE
        ).exists())
        self.assertFalse(StaffAction.objects.filter(
            action="miner.physical_allocation_reconciled",
            target_id=str(self.miner.pk),
        ).exists())

    def test_pending_reservations_require_source_order_resolution_before_reassignment(self):
        pending = MinerRigAllocation.objects.create(
            order_id=None,
            rig=self.rig,
            miner=self.miner,
            unit_index=0,
            reserved_hashrate_ths=Decimal("100"),
            status=MinerRigAllocationStatus.RESERVED,
            reserved_until=timezone.now() + timedelta(hours=1),
        )
        self.client.force_authenticate(self.staff)
        queue = self.client.get(self.list_url)
        self.assertEqual(queue.status_code, 200, queue.content)
        self.assertEqual(queue.data["unbacked_miners"], [])
        self.assertEqual(queue.data["manual_review_required"], 1)
        response = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(self.rig.pk), "hashrate_ths": "100"}],
                "reason": "Pending reservation cannot be replaced",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 409, response.content)
        pending.refresh_from_db()
        self.assertEqual(pending.status, MinerRigAllocationStatus.RESERVED)

    def test_staff_without_mfa_cannot_apply_reconciliation(self):
        self.client.force_authenticate(self.no_mfa)
        response = self.client.post(
            self.detail_url,
            {
                "allocations": [{"rig_id": str(self.rig.pk), "hashrate_ths": "100"}],
                "reason": "No MFA test",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(MinerRigAllocation.objects.filter(miner=self.miner).exists())



class CpanelPhysicalAllocationLedgerTests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(email="ledger-customer@example.com", password=PASSWORD)
        self.staff = User.objects.create_user(
            email="ledger-staff@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.sku = MinerSku.objects.create(
            name="Ledger SHA256 Contract",
            slug="ledger-sha256-contract",
            algorithm="sha256",
            reward_asset=self.asset,
            rental_asset=self.asset,
            base_hashrate_ths=Decimal("100"),
            base_power_w=Decimal("3000"),
            rental_price=Decimal("10"),
        )
        self.miner = VirtualMiner.objects.create(
            user=self.customer,
            sku=self.sku,
            name="Ledger customer miner",
            algorithm="sha256",
            reward_asset=self.asset,
            base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            status=VirtualMinerStatus.ACTIVE,
            started_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=30),
        )
        self.facility = Facility.objects.create(
            name="Allocation Ledger Facility",
            code="AL-01",
            country="IS",
            status=FacilityStatus.OPERATIONAL,
        )
        self.rig = MiningRig.objects.create(
            facility=self.facility,
            name="Ledger Rig",
            serial_number="LEDGER-RIG-01",
            make="Test",
            model="SHA256 ASIC",
            algorithm="sha256",
            nominal_hashrate_ths=Decimal("120"),
            measured_hashrate_ths=Decimal("120"),
            sellable_hashrate_ths=Decimal("120"),
            power_draw_w=Decimal("3000"),
            efficiency_jth=Decimal("3"),
        )
        self.url = "/api/v1/backoffice/cpanel/allocations/"

    def make_allocation(self, status_value, *, reason=""):
        now = timezone.now()
        return MinerRigAllocation.objects.create(
            order=None,
            rig=self.rig,
            miner=self.miner,
            unit_index=0,
            reserved_hashrate_ths=Decimal("100"),
            status=status_value,
            reserved_until=now + timedelta(days=30),
            activated_at=now if status_value == MinerRigAllocationStatus.ACTIVE else None,
            released_at=now if status_value == MinerRigAllocationStatus.RELEASED else None,
            release_reason=reason,
        )

    def test_staff_can_filter_allocation_ledger_and_see_release_history(self):
        self.make_allocation(MinerRigAllocationStatus.ACTIVE)
        released = self.make_allocation(
            MinerRigAllocationStatus.RELEASED,
            reason="Reassigned to a replacement rig",
        )
        self.client.force_authenticate(self.staff)

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["count"], 2)
        row = next(item for item in response.data["results"] if item["id"] == str(released.pk))
        self.assertEqual(row["rig_name"], self.rig.name)
        self.assertEqual(row["facility_code"], self.facility.code)
        self.assertEqual(row["miner_id"], str(self.miner.pk))
        self.assertEqual(row["user_email"], self.customer.email)
        self.assertEqual(row["hashrate_ths"], "100.000000000000000000")
        self.assertEqual(row["release_reason"], "Reassigned to a replacement rig")

        filtered = self.client.get(self.url, {"status": MinerRigAllocationStatus.ACTIVE})
        self.assertEqual(filtered.status_code, 200, filtered.content)
        self.assertEqual(filtered.data["count"], 1)
        self.assertEqual(filtered.data["results"][0]["status"], MinerRigAllocationStatus.ACTIVE)

        searched = self.client.get(self.url, {"search": "LEDGER-RIG-01"})
        self.assertEqual(searched.status_code, 200, searched.content)
        self.assertEqual(searched.data["count"], 2)

    def test_invalid_status_and_non_staff_are_rejected(self):
        self.client.force_authenticate(self.staff)
        invalid = self.client.get(self.url, {"status": "unknown"})
        self.assertEqual(invalid.status_code, 400)

        self.client.force_authenticate(self.customer)
        denied = self.client.get(self.url)
        self.assertEqual(denied.status_code, 403)


class CpanelFleetOperationsHealthTests(APITestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            email="fleet-health-staff@example.com",
            password=PASSWORD,
            is_staff=True,
            mfa_enabled=True,
        )
        self.customer = User.objects.create_user(email="fleet-health-customer@example.com", password=PASSWORD)
        self.facility = Facility.objects.create(
            name="Fleet Health Facility",
            code="FH-01",
            country="IS",
            status=FacilityStatus.OPERATIONAL,
        )
        self.url = "/api/v1/backoffice/cpanel/fleet/operations/"

    def make_rig(self, *, name, serial, source, recorded_at=None, collector_status="ok"):
        rig = MiningRig.objects.create(
            facility=self.facility,
            name=name,
            serial_number=serial,
            make="Test",
            model="SHA256 ASIC",
            algorithm="sha256",
            nominal_hashrate_ths=Decimal("100"),
            measured_hashrate_ths=Decimal("90"),
            sellable_hashrate_ths=Decimal("80"),
            power_draw_w=Decimal("3000"),
            efficiency_jth=Decimal("3"),
            status=RigStatus.ONLINE,
            last_collector_status=collector_status,
            last_collector_at=timezone.now(),
            last_collector_error="Collector timeout" if collector_status == "error" else "",
        )
        RigTelemetry.objects.create(
            rig=rig,
            recorded_at=recorded_at or timezone.now(),
            hashrate_ths=Decimal("90"),
            power_actual_w=Decimal("3000"),
            uptime_seconds=900,
            is_mining=True,
            source=source,
        )
        return rig

    def test_health_distinguishes_real_simulated_stale_and_collector_failure(self):
        real = self.make_rig(name="Real rig", serial="FH-REAL", source="rig_agent")
        self.make_rig(name="Sim rig", serial="FH-SIM", source="simulator")
        self.make_rig(
            name="Stale rig",
            serial="FH-STALE",
            source="rig_http",
            recorded_at=timezone.now() - timedelta(minutes=30),
            collector_status="error",
        )
        MaintenanceWindow.objects.create(
            rig=real,
            reason="Planned inspection",
            category="planned",
            started_at=timezone.now() - timedelta(minutes=5),
        )

        self.client.force_authenticate(self.staff)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["totals"]["rigs"], 3)
        self.assertEqual(response.data["totals"]["real_telemetry_fresh"], 1)
        self.assertEqual(response.data["totals"]["simulator_latest"], 1)
        self.assertEqual(response.data["totals"]["telemetry_stale_or_missing"], 1)
        self.assertEqual(response.data["totals"]["collector_errors"], 1)

        facility = response.data["facilities"][0]
        real_row = next(row for row in facility["rigs"] if row["id"] == str(real.pk))
        self.assertTrue(real_row["real_telemetry_fresh"])
        self.assertTrue(real_row["active_maintenance"])
        stale_row = next(row for row in facility["rigs"] if row["serial_number"] == "FH-STALE")
        self.assertEqual(stale_row["telemetry_source"], "rig_http")
        self.assertFalse(stale_row["real_telemetry_fresh"])
        self.assertEqual(stale_row["collector_error"], "Collector timeout")

    def test_non_staff_cannot_access_fleet_operations_health(self):
        self.client.force_authenticate(self.customer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)
