"""Contract API tests for hardware identity exposed to customers."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.pricing.models import Asset

from .models import MinerSku, VirtualMiner, VirtualMinerStatus


class MinerHardwareApiTests(TestCase):
    def setUp(self):
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.rental_asset = Asset.objects.get(slug="usdt-tron")
        self.user = User.objects.create_user(email="hardware@example.com", password="test-password-123")
        self.sku = MinerSku.objects.create(
            name="Antminer S21 class",
            slug="antminer-s21-test",
            algorithm="sha256",
            reward_asset=self.asset,
            rental_asset=self.rental_asset,
            base_hashrate_ths=Decimal("200"),
            base_power_w=Decimal("3500"),
            base_efficiency_jth=Decimal("17.5"),
            rental_price=Decimal("250"),
            hardware_class="asic",
            reference_hardware="Bitmain Antminer S21",
            specs={"manufacturer": "Bitmain", "cooling": "air", "noise_db": "~75 dB"},
        )
        self.miner = VirtualMiner.objects.create(
            user=self.user,
            sku=self.sku,
            algorithm="sha256",
            reward_asset=self.asset,
            base_hashrate_ths=Decimal("200"),
            effective_hashrate_ths=Decimal("200"),
            status=VirtualMinerStatus.ACTIVE,
            started_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=30),
        )

    def test_customer_miner_list_includes_hardware_identity(self):
        client = APIClient()
        client.force_authenticate(self.user)

        response = client.get("/api/v1/miners/mine/")

        self.assertEqual(response.status_code, 200, response.content)
        row = response.json()[0]
        self.assertEqual(row["sku_hardware_class"], "asic")
        self.assertEqual(row["sku_reference_hardware"], "Bitmain Antminer S21")
        self.assertEqual(row["sku_specs"]["manufacturer"], "Bitmain")

    def test_miner_detail_is_owner_scoped_and_includes_hardware_identity(self):
        url = f"/api/v1/miners/{self.miner.pk}/"

        # Anonymous access is refused: the UUID is an identifier, not a credential.
        self.assertEqual(self.client.get(url).status_code, 401)

        # Another customer gets an indistinguishable 404.
        other = User.objects.create_user(email="other@example.com", password="test-password-123")
        other_client = APIClient()
        other_client.force_authenticate(other)
        self.assertEqual(other_client.get(url).status_code, 404)

        owner_client = APIClient()
        owner_client.force_authenticate(self.user)
        response = owner_client.get(url)

        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload["sku_hardware_class"], "asic")
        self.assertEqual(payload["sku_reference_hardware"], "Bitmain Antminer S21")
        self.assertNotIn("user", payload)
