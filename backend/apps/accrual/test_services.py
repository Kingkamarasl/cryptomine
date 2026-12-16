"""Functional tests for accrual calculation, settlement, read models and API isolation."""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.fleet.models import MiningPool, PoolPayout
from apps.ledger.codes import reward_pool_code, treasury_code, user_account_code
from apps.ledger.models import Account, EntryType, JournalEntry
from apps.miners.models import MinerSku, VirtualMiner, VirtualMinerStatus
from apps.pricing.models import Asset

from .models import AccrualEpoch, AccrualStatus, EarningsDailySummary, RewardProjection, ShortfallEvent, UserAccrual
from .services import (
    close_epoch,
    post_pool_payout,
    rebuild_earnings_summaries,
    rebuild_reward_projections,
)


class AccrualCloseTests(TestCase):
    def setUp(self):
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.asset.last_known_rate = Decimal("60000")
        self.asset.save(update_fields=["last_known_rate"])
        self.rental_asset = Asset.objects.get(slug="usdt-tron")
        self.user = User.objects.create_user(email="miner@example.com", password="test-password-123")
        self.other_user = User.objects.create_user(email="other@example.com", password="test-password-123")
        self.now = timezone.now().replace(microsecond=0)
        self.period_start = self.now - timedelta(days=1)
        self.period_end = self.now
        self.sku = MinerSku.objects.create(
            name="Pro",
            slug="pro-accrual",
            algorithm="sha256",
            reward_asset=self.asset,
            rental_asset=self.rental_asset,
            base_hashrate_ths=Decimal("100"),
            base_power_w=Decimal("3000"),
            rental_price=Decimal("100"),
            billing_period="month",
            reward_mode="pro_rata_actual",
            platform_fee_bps=0,
        )
        self.miner = VirtualMiner.objects.create(
            user=self.user,
            sku=self.sku,
            algorithm="sha256",
            reward_asset=self.asset,
            base_hashrate_ths=Decimal("100"),
            effective_hashrate_ths=Decimal("100"),
            status=VirtualMinerStatus.ACTIVE,
            started_at=self.period_start,
            expires_at=self.period_end,
        )
        self.pool = MiningPool.objects.create(
            name="Pool",
            algorithm="sha256",
            stratum_host="stratum.test",
            payout_asset=self.asset,
            fee_bps=0,
        )

    def epoch(self, **overrides):
        values = {
            "algorithm": "sha256",
            "reward_asset": self.asset,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "duration_seconds": int((self.period_end - self.period_start).total_seconds()),
        }
        values.update(overrides)
        return AccrualEpoch.objects.create(**values)

    def payout(self, amount, *, pool=None, asset=None, received_at=None):
        return PoolPayout.objects.create(
            pool=pool or self.pool,
            asset=asset or self.asset,
            amount=Decimal(amount),
            received_at=received_at or self.period_start + timedelta(hours=1),
            tx_hash=uuid4().hex,
        )

    def test_pro_rata_epoch_posts_real_balanced_reward_and_is_retry_safe(self):
        epoch = self.epoch()
        self.payout("1")

        result = close_epoch(epoch, triggered_by="scheduler")

        epoch.refresh_from_db()
        self.assertEqual(result["status"], "settled")
        self.assertEqual(epoch.distributable_amount, Decimal("1.000000000000000000"))
        self.assertEqual(epoch.total_distributed, Decimal("1.000000000000000000"))
        self.assertEqual(epoch.total_distributed + epoch.undistributed_residual, epoch.distributable_amount)

        accrual = UserAccrual.objects.get(epoch=epoch, miner=self.miner)
        self.assertEqual(accrual.status, AccrualStatus.POSTED)
        self.assertEqual(accrual.hashrate_share, Decimal("1.0000000000000000"))
        self.assertEqual(accrual.net_amount, Decimal("1.000000000000000000"))
        self.assertTrue(accrual.calculation_trace["ceiling_enforced"])
        self.assertIsNotNone(accrual.ledger_entry_id)

        entry = accrual.ledger_entry
        self.assertEqual(entry.entry_type, EntryType.MINING_REWARD)
        self.assertEqual(list(entry.lines.values_list("amount", flat=True)).count(Decimal("1.000000000000000000")), 1)
        self.assertTrue(entry.imbalance_by_asset() == {})
        self.assertEqual(JournalEntry.objects.filter(idempotency_key=f"mining-reward:{accrual.idempotency_key}").count(), 1)

        user_account = Account.objects.get(code=user_account_code(self.user.id, self.asset.slug))
        reward_pool = Account.objects.get(code=reward_pool_code(self.asset.slug))
        self.assertEqual(user_account.balance_cached, Decimal("1.000000000000000000"))
        self.assertEqual(reward_pool.balance_cached, Decimal("1.000000000000000000"))

        close_epoch(epoch, triggered_by="scheduler")
        self.assertEqual(JournalEntry.objects.filter(idempotency_key=f"mining-reward:{accrual.idempotency_key}").count(), 1)
        user_account.refresh_from_db()
        self.assertEqual(user_account.balance_cached, Decimal("1.000000000000000000"))

    def test_pool_payout_is_posted_once_and_funds_distribution(self):
        payout = self.payout("1")

        entry = post_pool_payout(payout.pk)

        payout.refresh_from_db()
        self.assertEqual(entry.entry_type, EntryType.POOL_PAYOUT)
        self.assertEqual(entry.imbalance_by_asset(), {})
        self.assertTrue(payout.reconciled)
        self.assertEqual(payout.ledger_entry_id, entry.id)
        self.assertEqual(
            Account.objects.get(code=treasury_code(self.asset.slug)).balance_cached,
            Decimal("1.000000000000000000"),
        )
        self.assertEqual(
            Account.objects.get(code=reward_pool_code(self.asset.slug)).balance_cached,
            Decimal("-1.000000000000000000"),
        )

        # Idempotent: a redelivered payout never posts twice.
        self.assertEqual(post_pool_payout(payout.pk).id, entry.id)
        self.assertEqual(JournalEntry.objects.filter(idempotency_key=f"pool-payout:{payout.pk}").count(), 1)

        epoch = self.epoch()
        close_epoch(epoch)
        self.assertEqual(
            Account.objects.get(code=reward_pool_code(self.asset.slug)).balance_cached,
            Decimal("0E-18"),
            "A fully distributed payout must leave the reward clearing account at zero.",
        )

    def test_payouts_and_telemetry_from_other_algorithms_are_excluded(self):
        epoch = self.epoch()
        self.payout("1")
        other_pool = MiningPool.objects.create(
            name="Other", algorithm="scrypt", stratum_host="stratum.test", payout_asset=self.asset, fee_bps=0
        )
        self.payout("9", pool=other_pool)

        close_epoch(epoch)

        epoch.refresh_from_db()
        self.assertEqual(epoch.gross_pool_payout, Decimal("1.000000000000000000"))
        self.assertEqual(epoch.total_distributed, Decimal("1.000000000000000000"))

    def test_fixed_rate_shortfall_is_disclosed_but_not_funded(self):
        self.sku.reward_mode = "fixed_rate"
        self.sku.fixed_daily_reward = Decimal("1")
        self.sku.save(update_fields=["reward_mode", "fixed_daily_reward", "updated_at"])
        epoch = self.epoch()
        self.payout("0.25")

        result = close_epoch(epoch)

        epoch.refresh_from_db()
        shortfall = ShortfallEvent.objects.get(epoch=epoch)
        self.assertTrue(result["shortfall"])
        self.assertEqual(epoch.status, "shortfall")
        self.assertLess(epoch.total_distributed, shortfall.expected_distributable)
        self.assertGreater(shortfall.shortfall_amount, Decimal("0"))
        self.assertEqual(shortfall.expected_distributable, Decimal("100.000000000000000000"))
        self.assertIn("reduced, disclosed amount", shortfall.detail)

    def test_projection_and_daily_summary_rebuild_from_posted_accruals_only(self):
        epoch = self.epoch()
        self.payout("1")
        close_epoch(epoch)
        accrual = UserAccrual.objects.get(epoch=epoch, miner=self.miner)

        summary_count = rebuild_earnings_summaries()
        projection_count = rebuild_reward_projections(str(self.sku.pk), window=7)

        self.assertEqual(summary_count, 1)
        self.assertEqual(projection_count, 1)
        summary = EarningsDailySummary.objects.get(user=self.user, asset=self.asset)
        self.assertEqual(summary.net_amount, accrual.net_amount)
        self.assertEqual(summary.epochs_settled, 1)
        projection = RewardProjection.objects.get(sku=self.sku, asset=self.asset)
        self.assertEqual(projection.hashrate_ths, Decimal("100.0000000000000000"))
        self.assertEqual(projection.projected_daily_net, Decimal("1.000000000000000000"))
        self.assertIn("not a guaranteed yield", projection.assumptions["note"])


class AccrualApiIsolationTests(TestCase):
    def test_earnings_are_scoped_to_request_user(self):
        asset = Asset.objects.get(slug="bitcoin-btc")
        user = User.objects.create_user(email="user@example.com", password="test-password-123")
        other = User.objects.create_user(email="other@example.com", password="test-password-123")
        epoch = AccrualEpoch.objects.create(
            algorithm="sha256",
            reward_asset=asset,
            period_start=timezone.now() - timedelta(days=1),
            period_end=timezone.now(),
            distributable_amount=Decimal("1"),
            total_distributed=Decimal("1"),
            status="settled",
        )
        miner_sku = MinerSku.objects.create(
            name="S", slug="s-isolation", algorithm="sha256", reward_asset=asset, rental_asset=asset,
            base_hashrate_ths=1, base_power_w=1, rental_price=1,
        )
        miner = VirtualMiner.objects.create(user=user, sku=miner_sku, algorithm="sha256", reward_asset=asset, base_hashrate_ths=1, effective_hashrate_ths=1)
        UserAccrual.objects.create(
            epoch=epoch, user=user, miner=miner, asset=asset, net_amount=Decimal("1"), status=AccrualStatus.POSTED,
            idempotency_key="user-accrual-isolation",
        )
        day = epoch.period_end.date()
        EarningsDailySummary.objects.create(user=user, day=day, asset=asset, net_amount=Decimal("1"))
        EarningsDailySummary.objects.create(user=other, day=day, asset=asset, net_amount=Decimal("999"))

        client = APIClient()
        client.force_authenticate(user)
        response = client.get("/api/v1/accrual/earnings/")

        self.assertEqual(response.status_code, 200)
        rows = response.json()["results"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(Decimal(rows[0]["net_amount"]), Decimal("1"))
        self.assertNotIn("999", response.content.decode())
        self.assertNotIn(other.email, response.content.decode())
