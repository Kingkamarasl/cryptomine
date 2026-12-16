"""Withdrawal lifecycle tests: holds, limits, travel rule, submission, webhooks.

The invariant checked throughout is that funds are debited exactly once at
request time, stay on the books as a withdrawal-payable liability until the
provider broadcasts, and are restored in full if the transfer fails or is
cancelled.
"""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from django.contrib import admin as django_admin
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import User, UserStatus
from apps.common.exceptions import (
    IdempotencyConflictError,
    InsufficientBalanceError,
    TierLimitExceededError,
    TravelRuleRequiredError,
)
from apps.ledger.codes import treasury_code, withdrawal_payable_code
from apps.ledger.models import Account, EntryLine, EntryStatus, EntryType, JournalEntry
from apps.ledger.services import ensure_user_account
from apps.pricing.models import Asset
from apps.wallets.admin import WithdrawalAdmin
from apps.wallets.fystack import FystackAPIError, FystackUnavailable
from apps.wallets.models import (
    CustodyWallet,
    TravelRuleRecord,
    WalletStatus,
    Withdrawal,
    WithdrawalAddress,
    WithdrawalStatus,
)
from apps.wallets.services import (
    AddressCoolingDownError,
    AddressNotWhitelistedError,
    InvalidWithdrawalAddressError,
    PricingUnavailableError,
    request_withdrawal,
    submit_withdrawal,
)
from apps.wallets.webhooks import canonicalize_payload

PASSWORD = "test-password-123"
BTC_ADDRESS = "bc1q" + "a" * 40
BTC_ADDRESS_2 = "bc1q" + "b" * 40


class FakeWithdrawalClient:
    def __init__(self, *, response=None, error=None):
        self.calls: list[dict] = []
        self.response = response or {"withdrawal_id": str(uuid4()), "status": "PENDING_APPROVAL"}
        self.error = error

    def request_withdrawal(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class WithdrawalFixtureMixin:
    def _setUp_fixture(self, *, fund: str | None = "1"):
        self.user = User.objects.create_user(
            email="ada@example.com",
            password=PASSWORD,
            first_name="Ada",
            last_name="Lovelace",
            country_of_residence="IE",
        )
        self.user.status = UserStatus.ACTIVE
        self.user.kyc_tier = 2
        self.user.save()

        self.asset = Asset.objects.get(slug="bitcoin-btc")
        Asset.objects.filter(pk=self.asset.pk).update(
            fystack_asset_id=uuid4(),
            last_known_rate=Decimal("30000"),
            withdraw_enabled=True,
        )
        self.asset.refresh_from_db()

        self.wallet = CustodyWallet.objects.create(
            owner_user=self.user,
            purpose="user",
            fystack_wallet_id=uuid4(),
            status=WalletStatus.ACTIVE,
        )
        self.address = WithdrawalAddress.objects.create(
            user=self.user,
            asset=self.asset,
            address=BTC_ADDRESS,
            is_whitelisted=True,
        )
        if fund:
            self._fund(Decimal(fund))

    def _fund(self, amount: Decimal) -> JournalEntry:
        account = ensure_user_account(self.user, self.asset)
        treasury = Account.objects.get(code=treasury_code(self.asset.slug))
        entry = JournalEntry.objects.create(
            entry_type=EntryType.DEPOSIT,
            idempotency_key=f"test-fund:{uuid4()}",
            description="Test funding",
        )
        EntryLine.objects.create(entry=entry, account=treasury, asset=self.asset, amount=amount, sequence=0)
        EntryLine.objects.create(entry=entry, account=account, asset=self.asset, amount=-amount, sequence=1)
        entry.post()
        return entry

    def _request(self, amount: str = "0.01", *, key: str = "withdraw-1", address: str | None = None, **kwargs):
        return request_withdrawal(
            self.user,
            self.asset,
            Decimal(amount),
            address or BTC_ADDRESS,
            client_key=key,
            **kwargs,
        )

    def _balance(self) -> Decimal:
        return ensure_user_account(self.user, self.asset).balance_cached

    def _payable(self) -> Decimal:
        return Account.objects.get(code=withdrawal_payable_code(self.asset.slug)).balance_cached

    def _treasury(self) -> Decimal:
        return Account.objects.get(code=treasury_code(self.asset.slug)).balance_cached

    def _approve(self, withdrawal: Withdrawal) -> Withdrawal:
        """Simulate a control-panel approver (status only, no provider call)."""
        Withdrawal.objects.filter(pk=withdrawal.pk).update(
            status=WithdrawalStatus.APPROVED,
            approved_at=timezone.now(),
            requires_manual_approval=False,
        )
        withdrawal.refresh_from_db()
        return withdrawal


class WithdrawalServiceTests(WithdrawalFixtureMixin, TestCase):
    def setUp(self):
        self._setUp_fixture()

    def test_hold_debits_customer_and_credits_payable(self):
        withdrawal, created = self._request()

        self.assertTrue(created)
        self.assertEqual(withdrawal.status, WithdrawalStatus.PENDING_APPROVAL)
        self.assertTrue(withdrawal.requires_manual_approval)
        self.assertIsNone(withdrawal.approved_at)
        self.assertEqual(withdrawal.network_fee, Decimal("0.0002"))
        self.assertEqual(withdrawal.total_debited, Decimal("0.0102"))
        self.assertIsNotNone(withdrawal.ledger_entry_id)

        entry = withdrawal.ledger_entry
        self.assertEqual(entry.status, EntryStatus.POSTED)
        self.assertEqual(entry.entry_type, EntryType.WITHDRAWAL)
        self.assertEqual(entry.imbalance_by_asset(), {})

        self.assertEqual(self._balance(), Decimal("0.9898"))
        self.assertEqual(self._payable(), Decimal("0.01"))
        # The network fee is immediately recognised as a treasury expense.
        self.assertEqual(self._treasury(), Decimal("0.9998"))

    def test_replay_returns_the_same_withdrawal_without_double_debit(self):
        first, created = self._request()
        second, created_again = self._request()

        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Withdrawal.objects.count(), 1)
        self.assertEqual(self._balance(), Decimal("0.9898"))

    def test_replay_with_a_different_body_is_a_conflict(self):
        self._request()
        with self.assertRaises(IdempotencyConflictError):
            self._request(amount="0.02")

    def test_zero_rate_refuses_rather_than_bypassing_limits(self):
        Asset.objects.filter(pk=self.asset.pk).update(last_known_rate=Decimal("0"))
        self.asset.refresh_from_db()
        with self.assertRaises(PricingUnavailableError):
            self._request()
        self.assertEqual(Withdrawal.objects.count(), 0)
        self.assertEqual(self._balance(), Decimal("1"))

    def test_address_must_be_in_the_address_book(self):
        WithdrawalAddress.objects.filter(pk=self.address.pk).update(is_whitelisted=False)
        with self.assertRaises(AddressNotWhitelistedError):
            self._request()
        self.assertEqual(Withdrawal.objects.count(), 0)

    def test_address_in_cooldown_is_refused(self):
        WithdrawalAddress.objects.filter(pk=self.address.pk).update(
            cooldown_until=self.address.added_at.replace(year=2100)
        )
        with self.assertRaises(AddressCoolingDownError):
            self._request()
        self.assertEqual(Withdrawal.objects.count(), 0)

    def test_malformed_address_is_rejected_with_its_own_error_code(self):
        with self.assertRaises(InvalidWithdrawalAddressError):
            self._request(address="not-a-bitcoin-address")
        self.assertEqual(Withdrawal.objects.count(), 0)

    def test_travel_rule_record_is_written_before_broadcast(self):
        withdrawal, _created = self._request(amount="0.05", beneficiary={"name": "Grace Hopper", "country": "US"})

        self.assertTrue(withdrawal.travel_rule_required)
        record = TravelRuleRecord.objects.get(withdrawal=withdrawal)
        self.assertEqual(record.originator_name, "Ada Lovelace")
        self.assertEqual(record.originator_country, "IE")
        self.assertEqual(record.beneficiary_name, "Grace Hopper")
        self.assertEqual(record.beneficiary_account, BTC_ADDRESS)
        self.assertTrue(record.beneficiary_is_self_hosted)
        self.assertEqual(record.transmission_status, "not_applicable")

    def test_travel_rule_requires_a_beneficiary_name_above_the_threshold(self):
        with self.assertRaises(TravelRuleRequiredError):
            self._request(amount="0.05")
        self.assertEqual(Withdrawal.objects.count(), 0)

    def test_single_withdrawal_tier_limit_is_enforced(self):
        # 0.4 BTC * 30,000 = 12,000 EUR, above the tier-2 single limit of 10,000.
        with self.assertRaises(TierLimitExceededError):
            self._request(amount="0.4")
        self.assertEqual(Withdrawal.objects.count(), 0)

    def test_mfa_required_routes_to_manual_approval_but_still_holds_funds(self):
        User.objects.filter(pk=self.user.pk).update(mfa_required=True)
        withdrawal, _created = self._request()

        self.assertEqual(withdrawal.status, WithdrawalStatus.PENDING_APPROVAL)
        self.assertTrue(withdrawal.requires_manual_approval)
        self.assertIsNone(withdrawal.approved_at)
        self.assertEqual(self._balance(), Decimal("0.9898"))

    def test_submit_sends_stable_idempotency_key_and_records_provider_id(self):
        withdrawal, _created = self._request()
        withdrawal = self._approve(withdrawal)
        provider_id = uuid4()
        fake = FakeWithdrawalClient(response={"withdrawal_id": str(provider_id), "status": "PENDING_APPROVAL"})

        submitted = submit_withdrawal(withdrawal, client=fake)

        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0]["idempotency_key"], str(withdrawal.id))
        self.assertEqual(fake.calls[0]["amount"], "0.01")
        self.assertEqual(fake.calls[0]["recipient_address"], BTC_ADDRESS)
        self.assertEqual(submitted.fystack_withdrawal_id, provider_id)
        self.assertIsNotNone(submitted.approved_at)
        self.assertEqual(submitted.wallet, self.wallet)

        # Submitting again is a no-op: the status has moved on.
        submit_withdrawal(submitted, client=fake)
        self.assertEqual(len(fake.calls), 1)

    def test_provider_rejection_reverses_the_hold(self):
        withdrawal, _created = self._request()
        withdrawal = self._approve(withdrawal)
        fake = FakeWithdrawalClient(error=FystackAPIError("denied", status_code=403))

        failed = submit_withdrawal(withdrawal, client=fake)

        self.assertEqual(failed.status, WithdrawalStatus.FAILED)
        self.assertIsNotNone(failed.reversal_entry_id)
        self.assertEqual(failed.reversal_entry.status, EntryStatus.POSTED)
        self.assertEqual(self._balance(), Decimal("1"))
        self.assertEqual(self._payable(), Decimal("0"))
        self.assertEqual(self._treasury(), Decimal("1"))

    def test_ambiguous_timeout_keeps_the_hold_for_a_safe_retry(self):
        withdrawal, _created = self._request()
        withdrawal = self._approve(withdrawal)
        fake = FakeWithdrawalClient(error=FystackUnavailable("timed out"))

        uncertain = submit_withdrawal(withdrawal, client=fake)

        self.assertEqual(uncertain.status, WithdrawalStatus.APPROVED)
        self.assertIn("provider_outcome_unknown", uncertain.risk_flags)
        self.assertIsNone(uncertain.reversal_entry_id)
        self.assertEqual(self._balance(), Decimal("0.9898"))

    def test_submit_skips_withdrawals_that_are_not_approved(self):
        withdrawal, _created = self._request()
        Withdrawal.objects.filter(pk=withdrawal.pk).update(status=WithdrawalStatus.PENDING_APPROVAL)
        withdrawal.refresh_from_db()
        fake = FakeWithdrawalClient()

        submit_withdrawal(withdrawal, client=fake)

        self.assertEqual(fake.calls, [])


class InsufficientBalanceTests(WithdrawalFixtureMixin, TestCase):
    def setUp(self):
        self._setUp_fixture(fund="0.001")

    def test_insufficient_balance_creates_nothing_and_keeps_books_untouched(self):
        before = self._balance()

        with self.assertRaises(InsufficientBalanceError):
            self._request(amount="0.005")

        self.assertEqual(Withdrawal.objects.count(), 0)
        self.assertEqual(self._balance(), before)
        self.assertEqual(JournalEntry.objects.filter(entry_type=EntryType.WITHDRAWAL).count(), 0)


class AdminActionTests(WithdrawalFixtureMixin, TestCase):
    def setUp(self):
        self._setUp_fixture()
        self.staff = User.objects.create_superuser(email="ops@example.com", password=PASSWORD)
        self.second_staff = User.objects.create_superuser(email="ops2@example.com", password=PASSWORD)

    def _admin_request(self, user=None):
        request = RequestFactory().post("/admin/wallets/withdrawal/")
        request.user = user or self.staff
        request.session = {}
        request._messages = FallbackStorage(request)
        return request

    def test_approve_action_requires_two_distinct_approvers(self):
        withdrawal, _created = self._request()
        Withdrawal.objects.filter(pk=withdrawal.pk).update(
            status=WithdrawalStatus.PENDING_APPROVAL,
            requires_manual_approval=True,
            approved_at=None,
        )
        withdrawal.refresh_from_db()
        model_admin = WithdrawalAdmin(Withdrawal, django_admin.site)

        with patch("apps.wallets.services.submit_withdrawal") as submit:
            model_admin.approve_and_submit(self._admin_request(), Withdrawal.objects.filter(pk=withdrawal.pk))
            withdrawal.refresh_from_db()
            self.assertEqual(withdrawal.status, WithdrawalStatus.PENDING_APPROVAL)
            self.assertEqual(withdrawal.approved_by, self.staff)
            submit.assert_not_called()

            # The same approver cannot satisfy the second approval.
            model_admin.approve_and_submit(self._admin_request(), Withdrawal.objects.filter(pk=withdrawal.pk))
            withdrawal.refresh_from_db()
            self.assertEqual(withdrawal.status, WithdrawalStatus.PENDING_APPROVAL)
            submit.assert_not_called()

            model_admin.approve_and_submit(
                self._admin_request(self.second_staff),
                Withdrawal.objects.filter(pk=withdrawal.pk),
            )

        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, WithdrawalStatus.APPROVED)
        self.assertEqual(withdrawal.second_approved_by, self.second_staff)
        self.assertIsNotNone(withdrawal.second_approved_at)
        self.assertFalse(withdrawal.requires_manual_approval)
        submit.assert_called_once()

    def test_reject_action_releases_held_funds(self):
        withdrawal, _created = self._request()
        Withdrawal.objects.filter(pk=withdrawal.pk).update(
            status=WithdrawalStatus.PENDING_APPROVAL,
            requires_manual_approval=True,
        )
        withdrawal.refresh_from_db()
        model_admin = WithdrawalAdmin(Withdrawal, django_admin.site)

        model_admin.reject_and_release(self._admin_request(), Withdrawal.objects.filter(pk=withdrawal.pk))

        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, WithdrawalStatus.REJECTED)
        self.assertIsNotNone(withdrawal.reversal_entry_id)
        self.assertEqual(self._balance(), Decimal("1"))
        self.assertIn("Rejected by ops@example.com", withdrawal.notes)


class WithdrawalWebhookTests(WithdrawalFixtureMixin, APITestCase):
    url = "/api/v1/wallets/webhooks/fystack/"

    def setUp(self):
        self._setUp_fixture()
        self.private_key = Ed25519PrivateKey.generate()
        self.public_hex = self.private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        self._override = override_settings(FYSTACK={**settings.FYSTACK, "WEBHOOK_PUBLIC_KEY": self.public_hex})
        self._override.enable()
        self.addCleanup(self._override.disable)

        withdrawal, _created = self._request()
        self._approve(withdrawal)
        self.withdrawal = Withdrawal.objects.get(pk=withdrawal.pk)
        self.withdrawal.fystack_withdrawal_id = uuid4()
        self.withdrawal.wallet = self.wallet
        self.withdrawal.save(update_fields=["fystack_withdrawal_id", "wallet", "updated_at"])
        self.tx_id = uuid4()

    def _envelope(
        self,
        event: str,
        *,
        amount: str | None = None,
        tx_hash: str = "tx-withdrawal-1",
        error_reason: str = "",
        withdrawal_id=None,
    ) -> dict:
        payload = {
            "id": str(withdrawal_id or self.withdrawal.fystack_withdrawal_id),
            "amount": str(amount if amount is not None else self.withdrawal.amount),
            "recipient_address": self.withdrawal.destination_address,
            "asset_id": str(self.asset.fystack_asset_id),
            "wallet_id": str(self.wallet.fystack_wallet_id),
            "transaction": {"id": str(self.tx_id), "tx_hash": tx_hash},
        }
        if error_reason:
            payload["error_reason"] = error_reason
        return {
            "webhook_id": str(uuid4()),
            "resource_id": payload["id"],
            "url": "http://testserver/api/v1/wallets/webhooks/fystack/",
            "event": event,
            "payload": payload,
        }

    def _post(self, envelope: dict):
        return self.client.post(
            self.url,
            envelope,
            format="json",
            HTTP_X_WEBHOOK_SIGNATURE=self.private_key.sign(canonicalize_payload(envelope)).hex(),
            HTTP_X_WEBHOOK_EVENT=envelope["event"],
        )

    def test_executed_settles_and_confirmed_finalises(self):
        response = self._post(self._envelope("withdrawal.executed"))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.BROADCAST)
        self.assertEqual(self.withdrawal.tx_hash, "tx-withdrawal-1")
        self.assertEqual(self.withdrawal.fystack_transaction_id, self.tx_id)
        self.assertIsNotNone(self.withdrawal.settlement_entry_id)
        self.assertEqual(self._payable(), Decimal("0"))
        self.assertEqual(self._treasury(), Decimal("0.9898"))

        response = self._post(self._envelope("withdrawal.confirmed"))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.CONFIRMED)
        self.assertIsNotNone(self.withdrawal.confirmed_at)
        self.assertEqual(self._payable(), Decimal("0"))
        self.assertEqual(Withdrawal.objects.get().settlement_entry_id, self.withdrawal.settlement_entry_id)

    def test_failure_after_broadcast_reverses_settlement_and_hold(self):
        self._post(self._envelope("withdrawal.executed"))
        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.BROADCAST)

        response = self._post(self._envelope("withdrawal.failed", error_reason="node rejected the transaction"))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.FAILED)
        self.assertIn("node rejected", self.withdrawal.rejection_reason)
        self.assertIsNotNone(self.withdrawal.settlement_entry)
        self.assertEqual(self.withdrawal.settlement_entry.status, EntryStatus.REVERSED)
        self.assertEqual(self.withdrawal.reversal_entry.status, EntryStatus.POSTED)
        self.assertEqual(self._balance(), Decimal("1"))
        self.assertEqual(self._payable(), Decimal("0"))
        self.assertEqual(self._treasury(), Decimal("1"))

    def test_cancelled_releases_the_hold(self):
        response = self._post(self._envelope("withdrawal.cancelled", error_reason="cancelled by provider"))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.REVERSED)
        self.assertEqual(self._balance(), Decimal("1"))
        self.assertEqual(self._payable(), Decimal("0"))

    def test_unknown_withdrawal_is_ignored(self):
        response = self._post(self._envelope("withdrawal.executed", withdrawal_id=uuid4()))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.APPROVED)
        self.assertIsNone(self.withdrawal.settlement_entry_id)

    def test_amount_mismatch_holds_settlement(self):
        response = self._post(self._envelope("withdrawal.executed", amount="0.02"))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.BROADCAST)
        self.assertIsNone(self.withdrawal.settlement_entry_id)
        self.assertIn("amount_mismatch", self.withdrawal.risk_flags)
        self.assertTrue(self.withdrawal.requires_manual_approval)
        self.assertEqual(self._payable(), Decimal("0.01"))


class WithdrawalApiTests(WithdrawalFixtureMixin, APITestCase):
    list_url = "/api/v1/wallets/withdrawals/"
    address_url = "/api/v1/wallets/withdrawal-addresses/"

    def setUp(self):
        self._setUp_fixture()
        self.client.force_authenticate(user=self.user)
        self.fake = FakeWithdrawalClient()

    def _post(self, body: dict | None = None, *, key: str = "api-withdraw-1"):
        with patch("apps.wallets.services.get_fystack_client", return_value=self.fake):
            return self.client.post(
                self.list_url,
                body or {"asset": self.asset.slug, "amount": "0.01", "address": BTC_ADDRESS},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )

    def _add_address(self, address: str = BTC_ADDRESS, label: str = ""):
        return self.client.post(
            self.address_url,
            {"asset": self.asset.slug, "address": address, "label": label},
            format="json",
        )

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.post(self.list_url, {}, format="json").status_code, status.HTTP_401_UNAUTHORIZED)

    def test_requires_an_idempotency_key(self):
        response = self.client.post(
            self.list_url,
            {"asset": self.asset.slug, "amount": "0.01", "address": BTC_ADDRESS},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["error"]["code"], "idempotency_key_required")
        self.assertEqual(Withdrawal.objects.count(), 0)

    def test_request_and_replay_are_idempotent(self):
        with patch("apps.wallets.services.get_fystack_client", return_value=self.fake):
            first = self.client.post(
                self.list_url,
                {"asset": self.asset.slug, "amount": "0.01", "address": BTC_ADDRESS},
                format="json",
                HTTP_IDEMPOTENCY_KEY="api-withdraw-1",
            )
            self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.content)
            self.assertEqual(first.data["status"], WithdrawalStatus.PENDING_APPROVAL)
            self.assertEqual(self.fake.calls, [], "A withdrawal must not reach custody before staff approval")

            replay = self.client.post(
                self.list_url,
                {"asset": self.asset.slug, "amount": "0.01", "address": BTC_ADDRESS},
                format="json",
                HTTP_IDEMPOTENCY_KEY="api-withdraw-1",
            )

        self.assertEqual(replay.status_code, status.HTTP_200_OK, replay.content)
        self.assertEqual(replay.data["id"], first.data["id"])
        self.assertEqual(Withdrawal.objects.count(), 1)
        self.assertEqual(len(self.fake.calls), 0)
        self.assertEqual(self._balance(), Decimal("0.9898"))

    def test_asset_without_a_rate_returns_503(self):
        Asset.objects.filter(pk=self.asset.pk).update(last_known_rate=Decimal("0"))
        response = self._post()
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data["error"]["code"], "pricing_unavailable")

    def test_address_add_is_idempotent_and_listed(self):
        first = self._add_address(address=BTC_ADDRESS_2, label="cold")
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.content)
        self.assertIsNotNone(first.data["cooldown_until"])
        self.assertFalse(first.data["is_usable"])

        second = self._add_address(address=BTC_ADDRESS_2)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data["id"], first.data["id"])

        listing = self.client.get(self.address_url)
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertIn(first.data["id"], [row["id"] for row in listing.data])

    def test_cooldown_address_cannot_be_withdrawn_to(self):
        # The fixture address is in the book but not cooling down. Re-add it
        # through the API after revoking it so a fresh cooldown applies.
        self.client.delete(f"/api/v1/wallets/withdrawal-addresses/{self.address.pk}/")
        created = self._add_address()
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.content)

        response = self._post()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["error"]["code"], "address_cooling_down")

    def test_revoked_address_can_be_readded_with_a_new_cooldown(self):
        delete = self.client.delete(f"/api/v1/wallets/withdrawal-addresses/{self.address.pk}/")
        self.assertEqual(delete.status_code, status.HTTP_204_NO_CONTENT)

        readded = self._add_address(label="again")
        self.assertEqual(readded.status_code, status.HTTP_201_CREATED, readded.content)
        self.assertTrue(readded.data["is_active"])
        self.assertTrue(readded.data["is_whitelisted"])
        self.assertFalse(readded.data["is_usable"])

    def test_list_and_detail_are_scoped_to_the_customer(self):
        withdrawal, _created = self._request()
        other = User.objects.create_user(email="other@example.com", password=PASSWORD)
        other_withdrawal = Withdrawal.objects.create(
            user=other,
            asset=self.asset,
            destination_address=BTC_ADDRESS,
            address_type="btc",
            amount=Decimal("0.01"),
            total_debited=Decimal("0.0102"),
            idempotency_key=f"other:{uuid4()}",
            status=WithdrawalStatus.APPROVED,
            requested_at=withdrawal.requested_at,
        )

        listing = self.client.get(self.list_url)
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(listing.data["count"], 1)
        self.assertEqual(listing.data["results"][0]["id"], str(withdrawal.id))

        detail = self.client.get(f"{self.list_url}{withdrawal.pk}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["amount"], "0.01")
        self.assertEqual(detail.data["total_debited"], "0.0102")

        hidden = self.client.get(f"{self.list_url}{other_withdrawal.pk}/")
        self.assertEqual(hidden.status_code, status.HTTP_404_NOT_FOUND)


class CpanelWithdrawalDecisionTests(WithdrawalFixtureMixin, APITestCase):
    """Admin approval is mandatory, and decision endpoints must move real funds."""

    def setUp(self):
        self._setUp_fixture()
        self.staff = User.objects.create_superuser(email="ops@example.com", password=PASSWORD)
        self.staff.mfa_enabled = True
        self.staff.save(update_fields=["mfa_enabled"])
        self.second_staff = User.objects.create_superuser(email="ops2@example.com", password=PASSWORD)
        self.second_staff.mfa_enabled = True
        self.second_staff.save(update_fields=["mfa_enabled"])
        self.client.force_authenticate(self.staff)
        self.withdrawal, _created = self._request()

    def _inspect(self):
        return self.client.get(f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/inspect/")

    def test_inspection_reports_customer_deposits_earnings_and_checks(self):
        response = self._inspect()

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        payload = response.json()
        self.assertEqual(payload["withdrawal"]["user_email"], self.user.email)
        self.assertEqual(payload["withdrawal"]["status"], WithdrawalStatus.PENDING_APPROVAL)
        self.assertIn("balances", payload)
        self.assertIn("funding", payload)
        self.assertIn("deposits", payload)
        self.assertIn("earnings", payload)
        self.assertIn("kyc", payload)
        self.assertIn("checks", payload)
        self.assertIn("travel_rule", payload)
        self.assertIn("withdrawal_has_eur_value", payload["checks"])
        self.assertIn("lifetime_posted_eur_total", payload["earnings"])
        self.assertEqual(payload["funding"]["withdrawal_eur"], payload["withdrawal"]["eur_value"])
        self.assertTrue(payload["checks"]["travel_rule_recorded"])
        self.assertTrue(payload["checks"]["address_in_book"])
        self.assertTrue(payload["checks"]["balance_covers_request"])

    def test_non_staff_cannot_inspect(self):
        self.client.force_authenticate(self.user)
        self.assertEqual(self._inspect().status_code, status.HTTP_403_FORBIDDEN)

    def test_approve_requires_two_distinct_approvers_then_submits(self):
        with patch("apps.wallets.services.submit_withdrawal") as submit:
            submit.side_effect = lambda withdrawal, **kwargs: withdrawal
            first = self.client.post(
                f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/approve/",
                {"reason": "Deposits and KYC match the request"},
                format="json",
            )

            self.assertEqual(first.status_code, status.HTTP_200_OK, first.content)
            self.assertTrue(first.data["requires_second_approval"])
            self.withdrawal.refresh_from_db()
            self.assertEqual(self.withdrawal.status, WithdrawalStatus.PENDING_APPROVAL)
            self.assertEqual(self.withdrawal.approved_by, self.staff)
            submit.assert_not_called()

            same_approver = self.client.post(
                f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/approve/",
                {"reason": "Approving my own hold"},
                format="json",
            )
            self.assertEqual(same_approver.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(same_approver.data["error"]["code"], "second_approver_required")
            submit.assert_not_called()

            listing = self.client.get("/api/v1/backoffice/cpanel/withdrawals/")
            row = next(item for item in listing.data["results"] if item["id"] == str(self.withdrawal.pk))
            self.assertEqual(row["approved_by"], self.staff.email)
            self.assertIsNone(row["second_approved_by"])
            self.assertEqual(row["status"], WithdrawalStatus.PENDING_APPROVAL)

            self.client.force_authenticate(self.second_staff)
            second = self.client.post(
                f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/approve/",
                {"reason": "Independent review complete"},
                format="json",
            )

        self.assertEqual(second.status_code, status.HTTP_200_OK, second.content)
        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.APPROVED)
        self.assertEqual(self.withdrawal.second_approved_by, self.second_staff)
        self.assertFalse(self.withdrawal.requires_manual_approval)
        submit.assert_called_once()

    def test_mutation_requires_mfa(self):
        no_mfa = User.objects.create_superuser(email="no-mfa-ops@example.com", password=PASSWORD)
        self.client.force_authenticate(no_mfa)
        response = self.client.post(
            f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/reject/",
            {"reason": "Should be blocked"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.PENDING_APPROVAL)

    def test_reject_releases_the_hold_and_cannot_double_release(self):
        response = self.client.post(
            f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/reject/",
            {"reason": "Suspicious destination address"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.withdrawal.refresh_from_db()
        self.assertEqual(self.withdrawal.status, WithdrawalStatus.REJECTED)
        self.assertIsNotNone(self.withdrawal.reversal_entry_id)
        self.assertEqual(self._balance(), Decimal("1"))
        self.assertEqual(self._payable(), Decimal("0"))

        again = self.client.post(
            f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/reject/",
            {"reason": "Repeat"},
            format="json",
        )
        self.assertEqual(again.status_code, status.HTTP_409_CONFLICT)

    def test_compliance_reviewer_can_decide_but_plain_staff_cannot(self):
        compliance, _ = __import__("django.contrib.auth.models", fromlist=["Group"]).Group.objects.get_or_create(name="compliance")
        reviewer = User.objects.create_user(
            email="reviewer@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )
        reviewer.groups.add(compliance)
        plain = User.objects.create_user(
            email="plain@example.com", password=PASSWORD, is_staff=True, mfa_enabled=True
        )

        self.client.force_authenticate(plain)
        denied = self.client.post(
            f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/reject/",
            {"reason": "No"},
            format="json",
        )
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(reviewer)
        allowed = self.client.post(
            f"/api/v1/backoffice/cpanel/withdrawals/{self.withdrawal.pk}/reject/",
            {"reason": "Reviewed and released"},
            format="json",
        )
        self.assertEqual(allowed.status_code, status.HTTP_200_OK, allowed.content)


class WithdrawalTimelineTests(WithdrawalFixtureMixin, APITestCase):
    """GET /api/v1/wallets/<id>/timeline/ renders the customer-facing pipeline.

    The view must only expose stages whose timestamps exist, mark terminal
    failures as their own event, and never leak another customer's withdrawal.
    """

    def setUp(self):
        self._setUp_fixture()
        self.client.force_authenticate(user=self.user)
        self.withdrawal, _created = self._request()

    def _get(self, withdrawal=None):
        return self.client.get(f"/api/v1/wallets/withdrawals/{(withdrawal or self.withdrawal).pk}/timeline/")

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self._get().status_code, status.HTTP_401_UNAUTHORIZED)

    def test_pending_shows_only_requested_stage(self):
        response = self._get()
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["status"], WithdrawalStatus.PENDING_APPROVAL)
        self.assertEqual([event["stage"] for event in response.data["timeline"]], ["requested"])

    def test_approved_and_broadcast_stages_append_in_order(self):
        self._approve(self.withdrawal)
        Withdrawal.objects.filter(pk=self.withdrawal.pk).update(broadcast_at=timezone.now())
        stages = [event["stage"] for event in self._get().data["timeline"]]
        self.assertEqual(stages, ["requested", "approved", "broadcast"])

    def test_rejected_terminal_event_is_appended(self):
        Withdrawal.objects.filter(pk=self.withdrawal.pk).update(
            status=WithdrawalStatus.REJECTED, rejection_reason="Address not trusted"
        )
        response = self._get()
        stages = [event["stage"] for event in response.data["timeline"]]
        self.assertIn("rejected", stages)
        self.assertEqual(response.data["timeline"][-1]["label"], "Rejected")

    def test_other_customers_withdrawal_is_not_found(self):
        stranger = User.objects.create_user(email="stranger@example.com", password=PASSWORD)
        self.client.force_authenticate(user=stranger)
        self.assertEqual(self._get().status_code, status.HTTP_404_NOT_FOUND)
