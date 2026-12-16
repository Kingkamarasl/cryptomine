from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.ledger.codes import treasury_code, user_account_code
from apps.ledger.models import Account
from apps.pricing.models import Asset
from apps.wallets.models import (
    CustodyWallet,
    Deposit,
    DepositStatus,
    WalletBalanceSnapshot,
    WalletPurpose,
    WalletStatus,
)
from apps.wallets.reconciliation import (
    infer_swept_deposits,
    poll_pending_deposits,
    reconcile_custody_balances,
    reconcile_ledger_balances,
    run_reconciliation,
    sync_wallet_balances,
)
from apps.wallets.services import credit_deposit

PASSWORD = "test-password-123"


class FakeBalanceClient:
    configured = True

    def __init__(self, balances_by_wallet):
        self.balances_by_wallet = balances_by_wallet
        self.calls = []

    def get_wallet_balances(self, wallet_id, **kwargs):
        self.calls.append(str(wallet_id))
        return self.balances_by_wallet.get(str(wallet_id), [])


class WalletReconciliationTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="custody@example.com", password=PASSWORD)
        self.user.kyc_tier = 2
        self.user.save(update_fields=["kyc_tier", "updated_at"])
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.asset.fystack_asset_id = uuid4()
        self.asset.last_known_rate = Decimal("60000")
        self.asset.min_deposit_credit = Decimal("0")
        self.asset.save(update_fields=["fystack_asset_id", "last_known_rate", "min_deposit_credit"])

        self.wallet = CustodyWallet.objects.create(
            owner_user=self.user,
            purpose=WalletPurpose.USER,
            label="user wallet",
            fystack_wallet_id=uuid4(),
            sweep_task_id=uuid4(),
            status=WalletStatus.ACTIVE,
        )
        self.treasury_wallet = CustodyWallet.objects.create(
            purpose=WalletPurpose.TREASURY,
            label="treasury",
            fystack_wallet_id=uuid4(),
            status=WalletStatus.ACTIVE,
        )

    def make_deposit(self, amount, *, status=DepositStatus.CREDITED, confirmations=2):
        suffix = uuid4().hex
        return Deposit.objects.create(
            user=self.user,
            wallet=self.wallet,
            asset=self.asset,
            tx_hash=f"tx-{suffix}",
            tx_index=0,
            amount=Decimal(amount),
            confirmations=confirmations,
            confirmations_required=self.asset.confirmations_required,
            status=status,
            first_seen_at=timezone.now(),
            confirmed_at=timezone.now() if status in (DepositStatus.CONFIRMED, DepositStatus.CREDITED) else None,
            credited_at=timezone.now() if status == DepositStatus.CREDITED else None,
            idempotency_key=f"test:{suffix}",
        )

    def fake_client(self, user_balance="0", treasury_balance="0"):
        return FakeBalanceClient(
            {
                str(self.wallet.fystack_wallet_id): [
                    {
                        "asset_id": str(self.asset.fystack_asset_id),
                        "confirmed_balance": user_balance,
                        "unconfirmed_balance": "0.01",
                    }
                ],
                str(self.treasury_wallet.fystack_wallet_id): [
                    {
                        "asset_id": str(self.asset.fystack_asset_id),
                        "confirmed_balance": treasury_balance,
                        "unconfirmed_balance": "0",
                    }
                ],
            }
        )

    def test_sync_creates_balance_snapshots_and_updates_wallet(self):
        client = self.fake_client(user_balance="0.25")
        result = sync_wallet_balances(client=client)

        self.assertEqual(result["wallets_synced"], 2)
        self.assertEqual(result["snapshots_created"], 2)
        snapshot = WalletBalanceSnapshot.objects.get(wallet=self.wallet, asset=self.asset)
        self.assertEqual(snapshot.confirmed_balance, Decimal("0.25"))
        self.assertEqual(snapshot.unconfirmed_balance, Decimal("0.01"))
        self.wallet.refresh_from_db()
        self.assertIsNotNone(self.wallet.last_balance_sync_at)

    def test_run_reconciliation_marks_whole_swept_deposit_fifo(self):
        first = self.make_deposit("0.3")
        second = self.make_deposit("0.2")
        client = self.fake_client(user_balance="0.2", treasury_balance="0.3")

        with self.settings(
            FYSTACK={**settings.FYSTACK, "TREASURY_WALLET_ID": str(self.treasury_wallet.fystack_wallet_id)}
        ):
            result = run_reconciliation(client=client)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(result["sweeps"]["marked_swept"], 1)
        self.assertIsNotNone(first.swept_at)
        self.assertIsNone(second.swept_at)

    def test_partial_balance_shortfall_is_unresolved_not_guessed_as_swept(self):
        deposit = self.make_deposit("0.5")
        with self.settings(
            FYSTACK={**settings.FYSTACK, "TREASURY_WALLET_ID": str(self.treasury_wallet.fystack_wallet_id)}
        ):
            sync_wallet_balances(client=self.fake_client(user_balance="0.45"))
            result = infer_swept_deposits()

        deposit.refresh_from_db()
        self.assertIsNone(deposit.swept_at)
        self.assertEqual(result["marked_swept"], 0)
        self.assertEqual(result["unresolved"][0]["unresolved_shortfall"], "0.050000000000000000")

    def test_no_sweep_inference_without_configured_sweep_task(self):
        deposit = self.make_deposit("0.5")
        self.wallet.sweep_task_id = None
        self.wallet.save(update_fields=["sweep_task_id", "updated_at"])
        with self.settings(
            FYSTACK={**settings.FYSTACK, "TREASURY_WALLET_ID": str(self.treasury_wallet.fystack_wallet_id)}
        ):
            sync_wallet_balances(client=self.fake_client(user_balance="0"))
            result = infer_swept_deposits()

        deposit.refresh_from_db()
        self.assertIsNone(deposit.swept_at)
        self.assertEqual(result["marked_swept"], 0)

    def test_ledger_reconciliation_repairs_cached_balance_drift(self):
        deposit = self.make_deposit("0.5", status=DepositStatus.CONFIRMED)
        credit_deposit(deposit)
        account = Account.objects.get(code=user_account_code(self.user.id, self.asset.slug))
        account.balance_cached = Decimal("999")
        account.save(update_fields=["balance_cached", "updated_at"])

        result = reconcile_ledger_balances()

        account.refresh_from_db()
        self.assertEqual(account.balance_cached, Decimal("0.5"))
        self.assertEqual(result["accounts_repaired"], 1)
        self.assertEqual(result["drift"][0]["account"], account.code)

    def test_custody_reconciliation_scopes_treasury_and_customer_wallets_separately(self):
        deposit = self.make_deposit("0.5", status=DepositStatus.CONFIRMED)
        credit_deposit(deposit)
        sync = sync_wallet_balances(client=self.fake_client(user_balance="0.4", treasury_balance="0"))

        result = reconcile_custody_balances(snapshot_at=sync["snapshot_at"])

        treasury_row = next(row for row in result["treasury"] if row["asset"] == self.asset.slug)
        users_row = next(row for row in result["users"] if row["asset"] == self.asset.slug)
        self.assertEqual(Decimal(treasury_row["provider_confirmed"]), Decimal("0"))
        self.assertEqual(Decimal(treasury_row["ledger_treasury"]), Decimal("0.5"))
        self.assertEqual(Decimal(treasury_row["difference"]), Decimal("-0.5"))
        self.assertEqual(Decimal(users_row["provider_confirmed"]), Decimal("0.4"))
        self.assertEqual(Decimal(users_row["ledger_customer_liabilities"]), Decimal("0.5"))
        self.assertEqual(Decimal(users_row["difference"]), Decimal("-0.1"))
        self.assertEqual({row["scope"] for row in result["discrepancies"]}, {"treasury", "users"})
        self.assertEqual(
            Account.objects.get(code=treasury_code(self.asset.slug)).balance_cached,
            Decimal("0.5"),
        )

    def test_ledger_reconciliation_can_run_in_bounded_rotating_batches(self):
        account = Account.objects.get(code=treasury_code(self.asset.slug))
        account.balance_cached = Decimal("5")
        account.save(update_fields=["balance_cached", "updated_at"])

        first = reconcile_ledger_balances(max_accounts=1)
        self.assertTrue(first["bounded"])
        self.assertEqual(first["accounts_checked"], 1)
        self.assertTrue(first["last_account_code"])

        rest = reconcile_ledger_balances(max_accounts=100, start_after=first["last_account_code"])
        self.assertTrue(rest["bounded"])
        self.assertGreater(rest["accounts_checked"], 0)
        account.refresh_from_db()
        self.assertEqual(account.balance_cached, Decimal("0"))

    def test_poll_pending_deposits_recovers_confirmed_and_promotes_met_pending(self):
        confirmed = self.make_deposit("0.25", status=DepositStatus.CONFIRMED, confirmations=2)
        pending_met = self.make_deposit("0.5", status=DepositStatus.PENDING, confirmations=2)
        pending_unmet = self.make_deposit("0.75", status=DepositStatus.PENDING, confirmations=1)

        result = poll_pending_deposits(limit=10)

        for deposit in (confirmed, pending_met):
            deposit.refresh_from_db()
            self.assertEqual(deposit.status, DepositStatus.CREDITED)
            self.assertIsNotNone(deposit.ledger_entry_id)
        pending_unmet.refresh_from_db()
        self.assertEqual(pending_unmet.status, DepositStatus.PENDING)
        self.assertEqual(result["credited"], 2)
        self.assertEqual(result["promoted"], 1)
        self.assertEqual(
            Account.objects.get(code=user_account_code(self.user.id, self.asset.slug)).balance_cached,
            Decimal("0.75"),
        )

    def test_poll_pending_deposits_ignores_below_minimum_after_confirmation(self):
        self.asset.min_deposit_credit = Decimal("0.6")
        self.asset.save(update_fields=["min_deposit_credit"])
        deposit = self.make_deposit("0.5", status=DepositStatus.CONFIRMED, confirmations=2)

        result = poll_pending_deposits(limit=10)

        deposit.refresh_from_db()
        self.assertEqual(deposit.status, DepositStatus.IGNORED)
        self.assertEqual(result["ignored"], 1)
