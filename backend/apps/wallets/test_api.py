"""API tests for deposit-address provisioning and user isolation."""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.pricing.models import Asset
from apps.wallets.fystack import FystackUnavailable
from apps.wallets.models import CustodyWallet, Deposit, DepositAddress, WalletStatus

PASSWORD = "test-password-123"


class FakeFystackClient:
    def __init__(self):
        self.wallet_calls = 0
        self.address_calls = 0

    def create_wallet(self, **kwargs):
        self.wallet_calls += 1
        return {"wallet_id": str(uuid4()), "status": "success"}

    def get_wallet_creation_status(self, wallet_id, **kwargs):
        return {"wallet_id": wallet_id, "status": "success"}

    def get_deposit_address(self, wallet_id, asset_id, address_type, **kwargs):
        self.address_calls += 1
        return {"address": f"bc1q{uuid4().hex}", "qr_code": "https://qr.example/address"}


class BrokenFystackClient:
    def create_wallet(self, **kwargs):
        raise FystackUnavailable("connection refused")


class DepositAddressTests(APITestCase):
    url = "/api/v1/wallets/deposit-addresses/"

    def setUp(self):
        self.user = User.objects.create_user(email="renter@example.com", password=PASSWORD)
        # Tier 0 has a zero deposit cap by design; deposit-capable fixtures
        # must sit at a tier that may deposit.
        self.user.kyc_tier = 2
        self.user.save(update_fields=["kyc_tier", "updated_at"])
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.asset.fystack_asset_id = uuid4()
        self.asset.save(update_fields=["fystack_asset_id"])
        self.client.force_authenticate(user=self.user)
        self.fake = FakeFystackClient()

    def _post(self, slug: str = "bitcoin-btc"):
        with patch("apps.wallets.services.get_fystack_client", return_value=self.fake):
            return self.client.post(self.url, {"asset": slug}, format="json")

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_tier_zero_cannot_get_a_deposit_address(self):
        # Seeded tier design: tier 0 has a zero lifetime deposit cap, so no
        # address may be issued to it at all.
        self.user.kyc_tier = 0
        self.user.save(update_fields=["kyc_tier", "updated_at"])
        response = self._post()
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(DepositAddress.objects.count(), 0)

    def test_provisions_wallet_and_address_once(self):
        response = self._post()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(response.data["asset"]["slug"], "bitcoin-btc")
        self.assertTrue(response.data["is_primary"])
        self.assertEqual(DepositAddress.objects.filter(wallet__owner_user=self.user).count(), 1)

        wallet = CustodyWallet.objects.get(owner_user=self.user)
        self.assertEqual(wallet.status, WalletStatus.ACTIVE)
        self.assertIsNotNone(wallet.fystack_wallet_id)

        # Idempotent: a second request returns the same address without calling
        # the provider again.
        second = self._post()
        self.assertEqual(second.status_code, status.HTTP_200_OK, second.content)
        self.assertEqual(second.data["address"], response.data["address"])
        self.assertEqual(self.fake.wallet_calls, 1)
        self.assertEqual(self.fake.address_calls, 1)

    def test_list_returns_only_my_addresses(self):
        response = self._post()
        mine = response.data["id"]

        other = User.objects.create_user(email="other@example.com", password=PASSWORD)
        other_wallet = CustodyWallet.objects.create(
            owner_user=other,
            purpose="user",
            fystack_wallet_id=uuid4(),
            status=WalletStatus.ACTIVE,
        )
        DepositAddress.objects.create(
            wallet=other_wallet,
            asset=self.asset,
            address="bc1qotheraddress",
            address_type="btc",
            is_primary=True,
        )

        listing = self.client.get(self.url)
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual([row["id"] for row in listing.data], [mine])

    def test_rejects_asset_without_provider_link(self):
        asset = Asset.objects.create(
            symbol="LTC",
            chain="btc",
            name="Litecoin",
            slug="litecoin-ltc",
            decimals=8,
        )
        response = self._post(asset.slug)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["error"]["code"], "asset_not_depositable")
        self.assertFalse(CustodyWallet.objects.filter(owner_user=self.user).exists())

    def test_rejects_disabled_deposits(self):
        Asset.objects.filter(pk=self.asset.pk).update(deposit_enabled=False)
        response = self._post()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["error"]["code"], "asset_not_depositable")

    def test_returns_503_when_custody_is_not_configured(self):
        unconfigured = {**settings.FYSTACK, "API_KEY": "", "API_SECRET": ""}
        with override_settings(FYSTACK=unconfigured):
            response = self._post()
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data["error"]["code"], "custody_not_configured")

    def test_provider_failure_is_502_and_wallet_marked_error(self):
        with patch("apps.wallets.services.get_fystack_client", return_value=BrokenFystackClient()):
            response = self.client.post(self.url, {"asset": "bitcoin-btc"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        wallet = CustodyWallet.objects.get(owner_user=self.user)
        self.assertEqual(wallet.status, WalletStatus.ERROR)
        self.assertIn("connection refused", wallet.error_detail)


class DepositListTests(APITestCase):
    url = "/api/v1/wallets/deposits/"

    def setUp(self):
        self.user = User.objects.create_user(email="renter@example.com", password=PASSWORD)
        # Tier 0 has a zero deposit cap by design; deposit-capable fixtures
        # must sit at a tier that may deposit.
        self.user.kyc_tier = 2
        self.user.save(update_fields=["kyc_tier", "updated_at"])
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.wallet = CustodyWallet.objects.create(
            owner_user=self.user,
            purpose="user",
            fystack_wallet_id=uuid4(),
            status=WalletStatus.ACTIVE,
        )
        self.client.force_authenticate(user=self.user)

    def _deposit(self, *, user=None, wallet=None, tx_hash: str, key: str, amount="0.1"):
        return Deposit.objects.create(
            user=user or self.user,
            wallet=wallet or self.wallet,
            asset=self.asset,
            tx_hash=tx_hash,
            amount=Decimal(amount),
            confirmations_required=2,
            idempotency_key=key,
        )

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_lists_only_my_deposits_with_operational_fields(self):
        self._deposit(tx_hash="tx-mine", key="deposit:mine", amount="0.25")

        other = User.objects.create_user(email="other@example.com", password=PASSWORD)
        other_wallet = CustodyWallet.objects.create(
            owner_user=other,
            purpose="user",
            fystack_wallet_id=uuid4(),
            status=WalletStatus.ACTIVE,
        )
        self._deposit(user=other, wallet=other_wallet, tx_hash="tx-theirs", key="deposit:theirs")

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        row = response.data["results"][0]
        self.assertEqual(row["tx_hash"], "tx-mine")
        self.assertEqual(row["asset"]["slug"], "bitcoin-btc")
        self.assertEqual(row["amount"], "0.25")
        self.assertEqual(row["status"], "detected")
        self.assertEqual(row["confirmations_required"], 2)
        self.assertIn("explorer_url", row)
