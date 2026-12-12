"""Webhook contract tests: signature, deduplication and deposit crediting."""
from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.ledger.codes import user_account_code
from apps.ledger.models import Account, EntryLine, EntryStatus, EntryType, JournalEntry
from apps.ledger.services import ensure_user_account
from apps.pricing.models import Asset
from apps.wallets.models import (
    CustodyWallet,
    Deposit,
    DepositAddress,
    DepositStatus,
    WalletStatus,
    WebhookEvent,
    WebhookEventStatus,
)
from apps.wallets.webhooks import canonicalize_payload

PASSWORD = "test-password-123"


class WebhookTests(APITestCase):
    url = "/api/v1/wallets/webhooks/fystack/"

    def setUp(self):
        self.private_key = Ed25519PrivateKey.generate()
        self.public_hex = self.private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        self._override = override_settings(FYSTACK={**settings.FYSTACK, "WEBHOOK_PUBLIC_KEY": self.public_hex})
        self._override.enable()
        self.addCleanup(self._override.disable)

        self.user = User.objects.create_user(email="renter@example.com", password=PASSWORD)
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.asset.fystack_asset_id = uuid4()
        self.asset.save(update_fields=["fystack_asset_id"])

        self.wallet = CustodyWallet.objects.create(
            owner_user=self.user,
            purpose="user",
            fystack_wallet_id=uuid4(),
            status=WalletStatus.ACTIVE,
        )
        self.address = DepositAddress.objects.create(
            wallet=self.wallet,
            asset=self.asset,
            address="bc1qtestaddress",
            address_type="btc",
            is_primary=True,
        )
        self.resource_id = uuid4()

    def _envelope(
        self,
        *,
        event: str = "deposit.confirmed",
        amount: str = "0.5",
        idempotency_key: str = "a" * 64,
        tx_hash: str = "tx-1",
        wallet_id=None,
        asset_id=None,
        direction: str = "in",
    ) -> dict:
        return {
            "webhook_id": str(uuid4()),
            "resource_id": str(self.resource_id),
            "url": "http://testserver/api/v1/wallets/webhooks/fystack/",
            "event": event,
            "payload": {
                "id": str(self.resource_id),
                "idempotency_key": idempotency_key,
                "amount": amount,
                "status": "confirmed" if event.endswith("confirmed") else "pending",
                "tx_hash": tx_hash,
                "tx_index": 0,
                "to_address": self.address.address,
                "asset_id": str(asset_id or self.asset.fystack_asset_id),
                "wallet_id": str(wallet_id or self.wallet.fystack_wallet_id),
                "direction": direction,
            },
        }

    def _sign(self, envelope: dict) -> str:
        return self.private_key.sign(canonicalize_payload(envelope)).hex()

    def _post(self, envelope: dict, *, signature: str | None = None):
        return self.client.post(
            self.url,
            envelope,
            format="json",
            HTTP_X_WEBHOOK_SIGNATURE=signature if signature is not None else self._sign(envelope),
            HTTP_X_WEBHOOK_EVENT=envelope["event"],
        )

    def test_confirmed_deposit_is_credited_once(self):
        envelope = self._envelope()
        response = self._post(envelope)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        deposit = Deposit.objects.get()
        self.assertEqual(deposit.status, DepositStatus.CREDITED)
        self.assertIsNotNone(deposit.ledger_entry_id)
        self.assertEqual(deposit.amount, Decimal("0.5"))
        self.assertEqual(deposit.user, self.user)

        entry = JournalEntry.objects.get(idempotency_key=f"deposit:{deposit.idempotency_key}")
        self.assertEqual(entry.status, EntryStatus.POSTED)

        balance = Account.objects.get(code=user_account_code(self.user.id, self.asset.slug)).balance_cached
        treasury = Account.objects.get(code=f"platform:treasury:{self.asset.slug}").balance_cached
        self.assertEqual(balance, Decimal("0.5"))
        self.assertEqual(treasury, Decimal("0.5"))

        event = WebhookEvent.objects.get()
        self.assertEqual(event.status, WebhookEventStatus.PROCESSED)
        self.assertEqual(event.attempts, 1)
        self.assertTrue(event.signature_valid)

        # Replay: acknowledged as a duplicate, never credited twice.
        replay = self._post(envelope)
        self.assertEqual(replay.status_code, status.HTTP_200_OK)
        self.assertTrue(replay.data["duplicate"])
        self.assertEqual(JournalEntry.objects.count(), 1)
        self.assertEqual(Deposit.objects.count(), 1)
        self.assertEqual(
            Account.objects.get(code=user_account_code(self.user.id, self.asset.slug)).balance_cached,
            Decimal("0.5"),
        )

    def test_pending_then_confirmed_confirms_the_same_deposit(self):
        pending = self._envelope(event="deposit.pending", idempotency_key="b" * 64, tx_hash="tx-2")
        response = self._post(pending)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        deposit = Deposit.objects.get()
        self.assertEqual(deposit.status, DepositStatus.PENDING)
        self.assertIsNone(deposit.ledger_entry_id)

        confirmed = self._envelope(event="deposit.confirmed", idempotency_key="c" * 64, tx_hash="tx-2")
        response = self._post(confirmed)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        deposit.refresh_from_db()
        self.assertEqual(deposit.status, DepositStatus.CREDITED)
        self.assertEqual(Deposit.objects.count(), 1)
        self.assertEqual(
            Account.objects.get(code=user_account_code(self.user.id, self.asset.slug)).balance_cached,
            Decimal("0.5"),
        )

    def test_amount_mismatch_is_held_for_review(self):
        pending = self._envelope(event="deposit.pending", amount="0.5", tx_hash="tx-3", idempotency_key="d" * 64)
        self._post(pending)

        confirmed = self._envelope(event="deposit.confirmed", amount="0.9", tx_hash="tx-3", idempotency_key="e" * 64)
        response = self._post(confirmed)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        deposit = Deposit.objects.get()
        self.assertEqual(deposit.status, DepositStatus.CONFIRMED)
        self.assertTrue(deposit.requires_review)
        self.assertIn("amount_mismatch", deposit.risk_flags)
        self.assertIsNone(deposit.ledger_entry_id)
        self.assertFalse(JournalEntry.objects.exists())

    def test_draft_entry_from_a_previous_failed_attempt_is_posted(self):
        envelope = self._envelope(tx_hash="tx-draft", idempotency_key="i" * 64)
        entry_key = f"deposit:fystack:{'i' * 64}"
        treasury = Account.objects.get(code=f"platform:treasury:{self.asset.slug}")
        user_account = ensure_user_account(self.user, self.asset)

        entry = JournalEntry.objects.create(
            entry_type=EntryType.DEPOSIT,
            idempotency_key=entry_key,
            description="stale draft",
        )
        EntryLine.objects.create(entry=entry, account=treasury, asset=self.asset, amount=Decimal("0.5"), sequence=0)
        EntryLine.objects.create(entry=entry, account=user_account, asset=self.asset, amount=Decimal("-0.5"), sequence=1)

        response = self._post(envelope)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        entry.refresh_from_db()
        self.assertEqual(entry.status, EntryStatus.POSTED)
        deposit = Deposit.objects.get()
        self.assertEqual(deposit.status, DepositStatus.CREDITED)
        self.assertEqual(deposit.ledger_entry_id, entry.id)
        self.assertEqual(
            Account.objects.get(code=user_account_code(self.user.id, self.asset.slug)).balance_cached,
            Decimal("0.5"),
        )

    def test_below_minimum_credit_is_ignored(self):
        envelope = self._envelope(amount="0.00000001", tx_hash="tx-4", idempotency_key="f" * 64)
        response = self._post(envelope)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        deposit = Deposit.objects.get()
        self.assertEqual(deposit.status, DepositStatus.IGNORED)
        self.assertIsNone(deposit.ledger_entry_id)
        self.assertFalse(JournalEntry.objects.exists())

    def test_invalid_signature_is_rejected_without_storing_anything(self):
        envelope = self._envelope()
        tampered = {**envelope, "payload": {**envelope["payload"], "amount": "9.0"}}
        response = self._post(tampered, signature=self._sign(envelope))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(WebhookEvent.objects.exists())
        self.assertFalse(Deposit.objects.exists())

    def test_unsigned_request_is_rejected(self):
        response = self.client.post(self.url, self._envelope(), format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_public_key_refuses_to_process(self):
        with override_settings(FYSTACK={**settings.FYSTACK, "WEBHOOK_PUBLIC_KEY": ""}):
            response = self._post(self._envelope())
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertFalse(WebhookEvent.objects.exists())

    def test_unknown_wallet_is_ignored(self):
        envelope = self._envelope(wallet_id=uuid4(), tx_hash="tx-5", idempotency_key="g" * 64)
        response = self._post(envelope)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        event = WebhookEvent.objects.get()
        self.assertEqual(event.status, WebhookEventStatus.IGNORED)
        self.assertFalse(Deposit.objects.exists())

    def test_outbound_direction_is_ignored(self):
        envelope = self._envelope(direction="out", tx_hash="tx-6", idempotency_key="h" * 64)
        response = self._post(envelope)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        event = WebhookEvent.objects.get()
        self.assertEqual(event.status, WebhookEventStatus.IGNORED)
        self.assertFalse(Deposit.objects.exists())
