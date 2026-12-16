"""Tests for the reward-distribution ceiling.

The single most important property of this platform: it cannot distribute more
than the fleet actually mined. These tests assert that the database enforces it,
not merely that application code intends to.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.utils import IntegrityError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.accrual.models import (
    AccrualEpoch,
    EpochRewardPool,
    EpochStatus,
    ShortfallEvent,
    ShortfallReason,
    ShortfallResolution,
    UserAccrual,
)
from apps.miners.models import MinerSku, VirtualMiner
from apps.pricing.models import Asset


class AccrualTestCase(TestCase):
    def setUp(self):
        self.btc = Asset.objects.get(slug="bitcoin-btc")
        self.usdt = Asset.objects.get(slug="usdt-tron")
        self.user = User.objects.create_user(email="miner@example.com", password="test-password-123")
        self.sku = MinerSku.objects.create(
            name="Starter 10 TH/s",
            slug="starter-10",
            algorithm="sha256",
            reward_asset=self.btc,
            rental_asset=self.usdt,
            base_hashrate_ths=Decimal("10"),
            base_power_w=Decimal("3000"),
            rental_price=Decimal("50"),
            billing_period="month",
            reward_mode="pro_rata_actual",
        )
        self.miner = VirtualMiner.objects.create(
            user=self.user,
            sku=self.sku,
            algorithm="sha256",
            reward_asset=self.btc,
            base_hashrate_ths=Decimal("10"),
            effective_hashrate_ths=Decimal("10"),
        )
        now = timezone.now()
        self.epoch = AccrualEpoch.objects.create(
            algorithm="sha256",
            reward_asset=self.btc,
            period_start=now - timedelta(days=1),
            period_end=now,
            gross_pool_payout=Decimal("0.05"),
            electricity_cost=Decimal("120.00"),
            distributable_amount=Decimal("0.04"),
        )

    def test_epoch_accepts_distribution_within_the_ceiling(self):
        self.epoch.total_distributed = Decimal("0.04")
        self.epoch.save()
        self.epoch.refresh_from_db()
        self.assertEqual(self.epoch.total_distributed, self.epoch.distributable_amount)

    def test_epoch_rejects_over_distribution(self):
        """Enforced by the database, so a buggy task cannot overpay customers."""
        self.epoch.total_distributed = Decimal("0.05")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.epoch.save()

    def test_reward_pool_rejects_over_distribution(self):
        pool = EpochRewardPool.objects.create(
            epoch=self.epoch, asset=self.btc, amount_available=Decimal("0.04"), is_primary=True
        )
        pool.amount_distributed = Decimal("0.0401")
        with self.assertRaises(IntegrityError), transaction.atomic():
            pool.save()

    def test_one_accrual_per_miner_per_epoch(self):
        UserAccrual.objects.create(
            epoch=self.epoch,
            user=self.user,
            miner=self.miner,
            asset=self.btc,
            gross_amount=Decimal("0.04"),
            net_amount=Decimal("0.036"),
            idempotency_key="accrual-1",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserAccrual.objects.create(
                epoch=self.epoch,
                user=self.user,
                miner=self.miner,
                asset=self.btc,
                net_amount=Decimal("0.036"),
                idempotency_key="accrual-2",
            )

    def test_unit_rate_is_derivable_for_customer_explanations(self):
        self.epoch.hashrate_seconds_total = Decimal("864000")  # 10 TH/s for a day
        self.epoch.save(update_fields=["hashrate_seconds_total"])
        rate = self.epoch.reward_per_ths_per_second
        self.assertGreater(rate, Decimal("0"))

    def test_shortfall_requires_an_amount_when_covered_from_treasury(self):
        shortfall = ShortfallEvent(
            epoch=self.epoch,
            asset=self.btc,
            expected_distributable=Decimal("0.05"),
            actual_distributable=Decimal("0.04"),
            shortfall_amount=Decimal("0.01"),
            reason=ShortfallReason.FLEET_UNDERPERFORMANCE,
            resolution=ShortfallResolution.COVERED_FROM_TREASURY,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            shortfall.save()

    def test_shortfall_can_be_recorded_open_without_a_cover(self):
        shortfall = ShortfallEvent.objects.create(
            epoch=self.epoch,
            asset=self.btc,
            expected_distributable=Decimal("0.05"),
            actual_distributable=Decimal("0.04"),
            shortfall_amount=Decimal("0.01"),
            shortfall_eur=Decimal("600"),
            reason=ShortfallReason.DIFFICULTY_INCREASE,
            resolution=ShortfallResolution.OPEN,
            detail="Network difficulty rose 8% mid-epoch.",
        )
        self.assertEqual(shortfall.resolution, ShortfallResolution.OPEN)
        self.assertFalse(shortfall.customer_disclosure_published)

    def test_epoch_window_must_be_ordered(self):
        now = timezone.now()
        bad = AccrualEpoch(
            algorithm="sha256",
            reward_asset=self.btc,
            period_start=now,
            period_end=now - timedelta(hours=1),
            distributable_amount=Decimal("0"),
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            bad.save()

    def test_open_epoch_defaults_are_safe(self):
        """A freshly opened epoch must not look settled or payable."""
        now = timezone.now()
        fresh = AccrualEpoch.objects.create(
            algorithm="scrypt",
            reward_asset=self.btc,
            period_start=now,
            period_end=now + timedelta(days=1),
        )
        self.assertEqual(fresh.status, EpochStatus.OPEN)
        self.assertEqual(fresh.distributable_amount, Decimal("0"))
        self.assertFalse(fresh.is_settled)


class EpochListFilterTests(TestCase):
    def setUp(self):
        self.btc = Asset.objects.get(slug="bitcoin-btc")
        now = timezone.now()
        self.sha_open = AccrualEpoch.objects.create(
            algorithm="sha256",
            reward_asset=self.btc,
            period_start=now - timedelta(days=1),
            period_end=now,
            status=EpochStatus.OPEN,
        )
        self.sha_settled = AccrualEpoch.objects.create(
            algorithm="sha256",
            reward_asset=self.btc,
            period_start=now - timedelta(days=2),
            period_end=now - timedelta(days=1),
            status=EpochStatus.SETTLED,
        )
        self.scrypt_open = AccrualEpoch.objects.create(
            algorithm="scrypt",
            reward_asset=self.btc,
            period_start=now - timedelta(days=1),
            period_end=now,
            status=EpochStatus.OPEN,
        )

    def listed_ids(self, query):
        response = self.client.get(f"/api/v1/accrual/epochs/?{query}")
        self.assertEqual(response.status_code, 200, response.content)
        return {row["id"] for row in response.data["results"]}

    def test_epochs_filter_by_status(self):
        self.assertEqual(
            self.listed_ids("status=open"),
            {str(self.sha_open.pk), str(self.scrypt_open.pk)},
        )
        self.assertEqual(self.listed_ids("status=settled"), {str(self.sha_settled.pk)})

    def test_epochs_filter_by_algorithm(self):
        self.assertEqual(
            self.listed_ids("algorithm=sha256"),
            {str(self.sha_open.pk), str(self.sha_settled.pk)},
        )
        self.assertEqual(self.listed_ids("algorithm=scrypt"), {str(self.scrypt_open.pk)})

    def test_epochs_filter_combined(self):
        self.assertEqual(
            self.listed_ids("status=open&algorithm=sha256"),
            {str(self.sha_open.pk)},
        )
        self.assertEqual(self.listed_ids("algorithm=unknown"), set())
