"""Public fleet transparency endpoint tests."""
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone
from rest_framework import status

from apps.pricing.models import Asset

from .models import Facility, FleetCapacitySnapshot, MiningPool, MiningRig, PoolPayout, RigStatus, RigTelemetry


class FleetStatusApiTests(TestCase):
    def test_empty_fleet_returns_zeros_with_data_source_marker(self):
        response = self.client.get("/api/v1/fleet/status/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payload = response.json()
        self.assertEqual(payload["data_source"], "none")
        self.assertFalse(payload["telemetry_available"])
        self.assertEqual(payload["facilities"], [])
        self.assertEqual(payload["rigs"], [])
        self.assertEqual(payload["capacity"]["data_source"], "none")
        self.assertEqual(payload["capacity"]["snapshots"], [])
        self.assertEqual(payload["capacity"]["sold_ths"], "0.000000")
        self.assertEqual(payload["totals"]["rigs"], 0)

    def test_status_shape_with_real_fleet_rows(self):
        facility = Facility.objects.create(name="Iceland One", code="ISL-01", country="IS")
        rig = MiningRig.objects.create(
            facility=facility,
            name="S21",
            serial_number="sn-status-1",
            algorithm="sha256",
            nominal_hashrate_ths=Decimal("200"),
            measured_hashrate_ths=Decimal("180"),
            sellable_hashrate_ths=Decimal("150"),
            power_draw_w=Decimal("3500"),
            efficiency_jth=Decimal("17.5"),
            status=RigStatus.ONLINE,
        )
        RigTelemetry.objects.create(rig=rig, hashrate_ths=Decimal("180"), is_mining=True)
        snapshot = FleetCapacitySnapshot.objects.create(
            algorithm="sha256",
            captured_at=timezone.now(),
            total_nominal_ths=Decimal("200"),
            total_measured_ths=Decimal("180"),
            sellable_ths=Decimal("150"),
            sold_ths=Decimal("100"),
            unsold_ths=Decimal("50"),
        )

        response = self.client.get("/api/v1/fleet/status/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payload = response.json()
        self.assertEqual(payload["data_source"], "fleet_database")
        self.assertTrue(payload["telemetry_available"])
        self.assertEqual(payload["facilities"][0]["code"], "ISL-01")
        for field in ("id", "name", "measured_hashrate_ths", "telemetry_available"):
            self.assertIn(field, payload["rigs"][0])
        # Rig serial numbers are staff-only inventory data, never public.
        self.assertNotIn("serial_number", payload["rigs"][0])
        self.assertEqual(payload["capacity"]["data_source"], "fleet_capacity_snapshot")
        self.assertEqual(Decimal(payload["capacity"]["sold_ths"]), snapshot.sold_ths)
        self.assertEqual(payload["capacity"]["snapshots"][0]["algorithm"], "sha256")


class PoolPayoutApiTests(TestCase):
    def setUp(self):
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.pool = MiningPool.objects.create(
            name="Foundry", algorithm="sha256", stratum_host="stratum.foundry.test", payout_asset=self.asset
        )

    def test_payouts_are_public_and_empty_shape_is_explicit(self):
        response = self.client.get("/api/v1/fleet/payouts/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payload = response.json()
        self.assertEqual(payload["data_source"], "none")
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["results"], [])

    def test_payouts_shape_and_limit(self):
        now = timezone.now()
        for index in range(3):
            PoolPayout.objects.create(
                pool=self.pool,
                asset=self.asset,
                amount=Decimal("0.01"),
                received_at=now - timedelta(hours=index),
                tx_hash=f"tx-{uuid4().hex}",
            )

        response = self.client.get("/api/v1/fleet/payouts/?limit=2")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payload = response.json()
        self.assertEqual(payload["data_source"], "pool_payouts")
        self.assertEqual(payload["count"], 2)
        for field in ("id", "pool", "asset", "amount", "eur_value", "received_at", "reconciled"):
            self.assertIn(field, payload["results"][0])
        self.assertEqual(payload["results"][0]["pool"], "Foundry")
        self.assertEqual(payload["results"][0]["asset"], "BTC")
