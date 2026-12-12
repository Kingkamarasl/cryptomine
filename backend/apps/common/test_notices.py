"""Audience visibility and acknowledgement for customer notices (apps.common)."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.backoffice.models import AcknowledgedAnnouncement, PlatformAnnouncement
from apps.miners.models import MinerSku, VirtualMiner
from apps.pricing.models import Asset

User = get_user_model()
PASSWORD = "Test-password-2026!"


class NoticeTests(APITestCase):
    def setUp(self):
        self.btc = Asset.objects.get(slug="bitcoin-btc")
        self.usdt = Asset.objects.get(slug="usdt-tron")
        self.sku = MinerSku.objects.create(
            name="Starter 10 TH/s",
            slug="notice-starter-10",
            algorithm="sha256",
            reward_asset=self.btc,
            rental_asset=self.usdt,
            base_hashrate_ths=Decimal("10"),
            base_power_w=Decimal("3000"),
            rental_price=Decimal("50"),
            billing_period="month",
            reward_mode="pro_rata_actual",
        )

    def make_user(self, email, kyc_tier=0):
        return User.objects.create_user(email=email, password=PASSWORD, kyc_tier=kyc_tier)

    def make_miner(self, user, algorithm="sha256"):
        return VirtualMiner.objects.create(
            user=user,
            sku=self.sku,
            algorithm=algorithm,
            reward_asset=self.btc,
            base_hashrate_ths=Decimal("10"),
            effective_hashrate_ths=Decimal("10"),
        )

    def make_announcement(self, title, audience="all", **overrides):
        values = {
            "title": title,
            "body": f"Body for {title}",
            "severity": "info",
            "audience": audience,
            "is_published": True,
            "publish_from": timezone.now() - timedelta(hours=1),
        }
        values.update(overrides)
        return PlatformAnnouncement.objects.create(**values)

    def listed_titles(self, user):
        self.client.force_authenticate(user)
        response = self.client.get("/api/v1/notices/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("results", response.data)
        return response.data["results"]

    def test_audience_rules(self):
        self.make_announcement("For everyone", audience="all")
        self.make_announcement("Tier zero only", audience="tier0")
        self.make_announcement("Verified only", audience="verified")
        self.make_announcement("Renters only", audience="renters")
        self.make_announcement("Sha256 affected", audience="affected_by_epoch", affected_algorithm="sha256")
        self.make_announcement("Scrypt affected", audience="affected_by_epoch", affected_algorithm="scrypt")
        self.make_announcement("Any affected renter", audience="affected_by_epoch", affected_algorithm="")
        self.make_announcement("Unknown audience", audience="unknown")
        self.make_announcement("Draft notice", audience="all", is_published=False)
        self.make_announcement(
            "Future notice",
            audience="all",
            publish_from=timezone.now() + timedelta(days=1),
        )
        self.make_announcement(
            "Expired notice",
            audience="all",
            publish_until=timezone.now() - timedelta(hours=1),
        )

        tier0_user = self.make_user("tier0@example.com", kyc_tier=0)
        tier0_titles = {row["title"] for row in self.listed_titles(tier0_user)}
        self.assertEqual(tier0_titles, {"For everyone", "Tier zero only"})

        tier1_user = self.make_user("tier1@example.com", kyc_tier=1)
        tier1_titles = {row["title"] for row in self.listed_titles(tier1_user)}
        self.assertEqual(tier1_titles, {"For everyone"})

        verified_user = self.make_user("verified@example.com", kyc_tier=2)
        verified_titles = {row["title"] for row in self.listed_titles(verified_user)}
        self.assertEqual(verified_titles, {"For everyone", "Verified only"})

        sha_renter = self.make_user("sha-renter@example.com", kyc_tier=0)
        self.make_miner(sha_renter, algorithm="sha256")
        sha_titles = {row["title"] for row in self.listed_titles(sha_renter)}
        self.assertEqual(
            sha_titles,
            {"For everyone", "Tier zero only", "Renters only", "Sha256 affected", "Any affected renter"},
        )

        scrypt_renter = self.make_user("scrypt-renter@example.com", kyc_tier=2)
        self.make_miner(scrypt_renter, algorithm="scrypt")
        scrypt_titles = {row["title"] for row in self.listed_titles(scrypt_renter)}
        self.assertEqual(
            scrypt_titles,
            {"For everyone", "Verified only", "Renters only", "Scrypt affected", "Any affected renter"},
        )

    def test_notice_fields_and_ordering(self):
        pinned_old = self.make_announcement(
            "Pinned old",
            pinned=True,
            publish_from=timezone.now() - timedelta(days=2),
        )
        self.make_announcement("Newer", publish_from=timezone.now() - timedelta(hours=1))
        self.make_announcement("Older", publish_from=timezone.now() - timedelta(days=1))

        user = self.make_user("fields@example.com")
        rows = self.listed_titles(user)
        self.assertEqual([row["title"] for row in rows], ["Pinned old", "Newer", "Older"])

        pinned_row = rows[0]
        self.assertEqual(pinned_row["id"], str(pinned_old.pk))
        self.assertEqual(pinned_row["body"], "Body for Pinned old")
        self.assertEqual(pinned_row["severity"], "info")
        self.assertTrue(pinned_row["pinned"])
        self.assertFalse(pinned_row["requires_acknowledgement"])
        self.assertEqual(
            pinned_row["publish_from"],
            pinned_old.publish_from.isoformat().replace("+00:00", "Z"),
        )
        self.assertFalse(pinned_row["acknowledged"])

    def test_acknowledge_is_idempotent_and_updates_listing(self):
        notice = self.make_announcement("Please acknowledge", requires_acknowledgement=True)
        other_notice = self.make_announcement("Everyone else")
        user = self.make_user("acker@example.com")
        other_user = self.make_user("bystander@example.com")
        url = f"/api/v1/notices/{notice.pk}/acknowledge/"

        self.client.force_authenticate(user)
        first = self.client.post(url)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.data, {"id": str(notice.pk), "acknowledged": True})

        second = self.client.post(url)
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.data, {"id": str(notice.pk), "acknowledged": True})
        self.assertEqual(
            AcknowledgedAnnouncement.objects.filter(announcement=notice, user=user).count(),
            1,
        )

        rows = {row["title"]: row for row in self.listed_titles(user)}
        self.assertTrue(rows["Please acknowledge"]["acknowledged"])
        self.assertFalse(rows["Everyone else"]["acknowledged"])
        self.assertEqual(other_notice.audience, "all")

        other_rows = {row["title"]: row for row in self.listed_titles(other_user)}
        self.assertFalse(other_rows["Please acknowledge"]["acknowledged"])

    def test_acknowledge_not_visible_or_not_live_returns_404(self):
        verified_only = self.make_announcement("Verified only", audience="verified")
        unpublished = self.make_announcement("Hidden draft", is_published=False)
        unknown_audience = self.make_announcement("Mystery audience", audience="unknown")

        tier0_user = self.make_user("tier0-acker@example.com", kyc_tier=0)
        self.client.force_authenticate(tier0_user)

        for notice in (verified_only, unpublished, unknown_audience):
            response = self.client.post(f"/api/v1/notices/{notice.pk}/acknowledge/")
            self.assertEqual(response.status_code, 404, response.content)
        self.assertFalse(AcknowledgedAnnouncement.objects.filter(user=tier0_user).exists())

        missing = self.client.post(f"/api/v1/notices/{uuid.uuid4()}/acknowledge/")
        self.assertEqual(missing.status_code, 404, missing.content)

    def test_notices_require_authentication(self):
        self.make_announcement("For everyone")
        response = self.client.get("/api/v1/notices/")
        self.assertIn(response.status_code, (401, 403))
        denied_ack = self.client.post(f"/api/v1/notices/{uuid.uuid4()}/acknowledge/")
        self.assertIn(denied_ack.status_code, (401, 403))
