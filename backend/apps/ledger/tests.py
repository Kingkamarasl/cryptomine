"""Tests for the ledger's core invariants.

These are the tests that matter most in the whole project. If the ledger can
post an unbalanced entry, drive a customer balance negative, or credit the same
deposit twice, nothing built on top of it is trustworthy.
"""
from decimal import Decimal

from django.db import transaction
from django.db.utils import IntegrityError
from django.test import TestCase

from apps.accounts.models import User
from apps.common.exceptions import InsufficientBalanceError, LedgerImbalanceError
from apps.ledger.codes import user_account_code
from apps.ledger.models import (
    Account,
    AccountType,
    EntryLine,
    EntryStatus,
    EntryType,
    JournalEntry,
    NormalBalance,
    OwnerType,
)
from apps.pricing.models import Asset

Q = Decimal("0.00000001")


class LedgerTestCase(TestCase):
    def setUp(self):
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.treasury = Account.objects.get(code=f"platform:treasury:{self.asset.slug}")
        self.user = User.objects.create_user(email="renter@example.com", password="test-password-123")
        self.user_account = Account.objects.create(
            code=user_account_code(self.user.id, self.asset.slug),
            name=f"{self.user.email} BTC",
            account_type=AccountType.LIABILITY,
            owner_type=OwnerType.USER,
            normal_balance=NormalBalance.CREDIT,
            owner_user=self.user,
            asset=self.asset,
            enforce_non_negative=True,
        )

    def _make_entry(self, key, *, debit_account, credit_account, amount, asset=None):
        """Build a two-legged entry: `amount` moves from credit_account to debit_account."""
        entry = JournalEntry.objects.create(
            entry_type=EntryType.DEPOSIT,
            idempotency_key=key,
            description="test entry",
        )
        EntryLine.objects.create(entry=entry, account=debit_account, asset=asset or self.asset, amount=amount, sequence=0)
        EntryLine.objects.create(
            entry=entry, account=credit_account, asset=asset or self.asset, amount=-amount, sequence=1
        )
        return entry


class TestBalancedPosting(LedgerTestCase):
    def test_balanced_entry_posts_and_updates_both_balances(self):
        """A deposit debits treasury and credits the customer liability account.

        Both balances must end up positive and equal: treasury holds the asset,
        the platform owes the customer the same amount.
        """
        amount = Decimal("0.25")
        entry = self._make_entry(
            "deposit-1", debit_account=self.treasury, credit_account=self.user_account, amount=amount
        )
        entry.post()

        entry.refresh_from_db()
        self.treasury.refresh_from_db()
        self.user_account.refresh_from_db()

        self.assertEqual(entry.status, EntryStatus.POSTED)
        self.assertIsNotNone(entry.posted_at)
        self.assertEqual(self.treasury.balance_cached, amount)
        self.assertEqual(self.user_account.balance_cached, amount)

    def test_credit_normal_account_increases_on_negative_line(self):
        """The sign convention: a credit line raises a liability balance."""
        self._make_entry(
            "deposit-sign", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("1")
        ).post()
        self.user_account.refresh_from_db()
        self.assertGreater(self.user_account.balance_cached, Decimal("0"))

    def test_refresh_balance_matches_cached_balance(self):
        """The cached balance must agree with the sum of posted lines."""
        self._make_entry(
            "deposit-refresh", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("0.5")
        ).post()

        self.user_account.refresh_from_db()
        cached = self.user_account.balance_cached
        recomputed = self.user_account.refresh_balance()
        self.assertEqual(cached, recomputed)

    def test_entry_lines_record_running_balance(self):
        self._make_entry(
            "deposit-trace", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("0.1")
        ).post()
        for line in EntryLine.objects.filter(entry__idempotency_key="deposit-trace"):
            self.assertIsNotNone(line.running_balance_after)


class TestImbalanceRejection(LedgerTestCase):
    def test_unbalanced_entry_refuses_to_post(self):
        entry = JournalEntry.objects.create(
            entry_type=EntryType.ADJUSTMENT, idempotency_key="unbalanced-1", description="one leg only"
        )
        EntryLine.objects.create(entry=entry, account=self.treasury, asset=self.asset, amount=Decimal("1"), sequence=0)

        with self.assertRaises(LedgerImbalanceError):
            entry.post()

        entry.refresh_from_db()
        self.treasury.refresh_from_db()
        self.assertNotEqual(entry.status, EntryStatus.POSTED)
        self.assertEqual(self.treasury.balance_cached, Decimal("0"))

    def test_zero_amount_line_is_rejected_by_the_database(self):
        entry = JournalEntry.objects.create(entry_type=EntryType.ADJUSTMENT, idempotency_key="zero-line")
        with self.assertRaises(IntegrityError), transaction.atomic():
            EntryLine.objects.create(entry=entry, account=self.treasury, asset=self.asset, amount=Decimal("0"), sequence=0)

    def test_empty_entry_refuses_to_post(self):
        entry = JournalEntry.objects.create(entry_type=EntryType.ADJUSTMENT, idempotency_key="empty-entry")
        with self.assertRaises(LedgerImbalanceError):
            entry.post()

    def test_imbalance_is_detected_per_asset(self):
        """Balancing BTC against ETH must not pass. Each asset nets to zero separately."""
        eth = Asset.objects.get(slug="ether-evm")
        eth_treasury = Account.objects.get(code=f"platform:treasury:{eth.slug}")

        entry = JournalEntry.objects.create(entry_type=EntryType.ADJUSTMENT, idempotency_key="cross-asset")
        EntryLine.objects.create(entry=entry, account=self.treasury, asset=self.asset, amount=Decimal("1"), sequence=0)
        EntryLine.objects.create(entry=entry, account=eth_treasury, asset=eth, amount=Decimal("-1"), sequence=1)

        imbalance = entry.imbalance_by_asset()
        self.assertTrue(imbalance, "Cross-asset entry should be reported as imbalanced")
        with self.assertRaises(LedgerImbalanceError):
            entry.post()


class TestOverdraftProtection(LedgerTestCase):
    def test_withdrawal_beyond_balance_is_refused(self):
        self._make_entry(
            "deposit-small", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("0.1")
        ).post()

        # Debit the customer (positive on a credit-normal account) by more than they hold.
        entry = JournalEntry.objects.create(entry_type=EntryType.WITHDRAWAL, idempotency_key="overdraft-1")
        EntryLine.objects.create(entry=entry, account=self.user_account, asset=self.asset, amount=Decimal("0.5"), sequence=0)
        EntryLine.objects.create(entry=entry, account=self.treasury, asset=self.asset, amount=Decimal("-0.5"), sequence=1)

        with self.assertRaises(InsufficientBalanceError):
            entry.post()

        self.user_account.refresh_from_db()
        self.assertEqual(self.user_account.balance_cached, Decimal("0.1"))

    def test_exact_balance_withdrawal_succeeds(self):
        self._make_entry(
            "deposit-exact", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("0.3")
        ).post()

        entry = JournalEntry.objects.create(entry_type=EntryType.WITHDRAWAL, idempotency_key="exact-1")
        EntryLine.objects.create(entry=entry, account=self.user_account, asset=self.asset, amount=Decimal("0.3"), sequence=0)
        EntryLine.objects.create(entry=entry, account=self.treasury, asset=self.asset, amount=Decimal("-0.3"), sequence=1)
        entry.post()

        self.user_account.refresh_from_db()
        self.assertEqual(self.user_account.balance_cached, Decimal("0"))


class TestIdempotency(LedgerTestCase):
    def test_duplicate_idempotency_key_is_rejected(self):
        """Webhook redelivery and Celery retries must not double-credit."""
        self._make_entry(
            "deposit-once", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("1")
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            JournalEntry.objects.create(
                entry_type=EntryType.DEPOSIT, idempotency_key="deposit-once", description="duplicate"
            )

    def test_duplicate_deposit_txout_is_rejected(self):
        from apps.wallets.models import CustodyWallet, Deposit

        wallet = CustodyWallet.objects.create(owner_user=self.user, purpose="user", fystack_wallet_id=None)
        common = {
            "user": self.user,
            "wallet": wallet,
            "asset": self.asset,
            "tx_hash": "0x" + "ab" * 32,
            "tx_index": 0,
            "amount": Decimal("0.5"),
        }
        Deposit.objects.create(idempotency_key="dep-a", **common)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Deposit.objects.create(idempotency_key="dep-b", **common)


class TestReversal(LedgerTestCase):
    def test_reversal_restores_balances_and_preserves_history(self):
        original = self._make_entry(
            "deposit-to-reverse", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("0.75")
        )
        original.post()

        mirror = original.reverse(reason="Deposit reversed: chain reorg")

        original.refresh_from_db()
        self.user_account.refresh_from_db()
        self.treasury.refresh_from_db()

        self.assertEqual(original.status, EntryStatus.REVERSED)
        self.assertEqual(mirror.status, EntryStatus.POSTED)
        self.assertEqual(mirror.reversal_of_id, original.id)
        self.assertEqual(self.user_account.balance_cached, Decimal("0"))
        self.assertEqual(self.treasury.balance_cached, Decimal("0"))

    def test_an_entry_cannot_be_reversed_twice(self):
        entry = self._make_entry(
            "deposit-double-reverse", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("1")
        )
        entry.post()
        entry.reverse(reason="first reversal")
        with self.assertRaises(LedgerImbalanceError):
            entry.reverse(reason="second reversal")

    def test_draft_entry_cannot_be_reversed(self):
        entry = self._make_entry(
            "draft-reverse", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("1")
        )
        with self.assertRaises(LedgerImbalanceError):
            entry.reverse(reason="not posted")


class TestAccountRules(LedgerTestCase):
    def test_frozen_account_refuses_postings(self):
        self.treasury.allow_posting = False
        self.treasury.save(update_fields=["allow_posting"])

        entry = self._make_entry(
            "frozen-post", debit_account=self.treasury, credit_account=self.user_account, amount=Decimal("1")
        )
        with self.assertRaises(LedgerImbalanceError):
            entry.post()

    def test_platform_accounts_are_seeded_for_every_asset(self):
        prefixes = (
            "platform:treasury:",
            "platform:cold:",
            "platform:escrow:",
            "platform:reward-pool:",
            "platform:suspense:",
            "platform:withdrawal-payable:",
        )
        for asset in Asset.objects.all():
            for prefix in prefixes:
                self.assertTrue(
                    Account.objects.filter(code=f"{prefix}{asset.slug}").exists(),
                    f"Missing {prefix}{asset.slug}",
                )

    def test_revenue_and_cost_accounts_are_seeded(self):
        self.assertTrue(Account.objects.filter(code__startswith="revenue:mining-fee:").exists())
        self.assertTrue(Account.objects.filter(code__startswith="cost:electricity:").exists())

    def test_unique_account_per_user_asset_type(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Account.objects.create(
                code="duplicate-user-account",
                name="duplicate",
                account_type=AccountType.LIABILITY,
                owner_type=OwnerType.USER,
                normal_balance=NormalBalance.CREDIT,
                owner_user=self.user,
                asset=self.asset,
            )
