"""Real pool-payout ingestion and real rig telemetry collector tests."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import httpx
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.pricing.models import Asset

from .ingest import (
    IngestError,
    ingest_pool,
    normalize_payout_item,
    normalize_telemetry_sample,
    record_pool_payout,
    sign_payload,
)
from .models import Facility, MiningPool, MiningRig, PoolPayout, RigStatus, RigTelemetry
from .tasks import poll_rig_collectors, simulate_rig


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class IngestFixtureMixin:
    def setUp(self):
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.facility = Facility.objects.create(name="Ingest Hall", code="ING-01", country="IS")

    def make_pool(self, **overrides):
        values = {
            "name": f"Pool-{uuid4().hex[:6]}",
            "algorithm": "sha256",
            "stratum_host": "stratum.example.com",
            "payout_asset": self.asset,
        }
        values.update(overrides)
        return MiningPool.objects.create(**values)

    def make_rig(self, **overrides):
        values = {
            "facility": self.facility,
            "name": f"Rig-{uuid4().hex[:6]}",
            "serial_number": f"sn-{uuid4().hex}",
            "algorithm": "sha256",
            "nominal_hashrate_ths": Decimal("200"),
            "power_draw_w": Decimal("3200"),
            "efficiency_jth": Decimal("16"),
            "status": RigStatus.ONLINE,
        }
        values.update(overrides)
        return MiningRig.objects.create(**values)


class RecordPoolPayoutTests(IngestFixtureMixin, TestCase):
    def test_recording_is_idempotent_on_tx_hash(self):
        pool = self.make_pool()
        first, created_first = record_pool_payout(
            pool, source="test", amount=Decimal("0.5"), tx_hash="abc123"
        )
        second, created_second = record_pool_payout(
            pool, source="test", amount=Decimal("0.5"), tx_hash="abc123"
        )
        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(PoolPayout.objects.filter(pool=pool).count(), 1)

    def test_satoshis_amount_is_scaled_by_asset_decimals(self):
        pool = self.make_pool()
        kwargs = normalize_payout_item({"amount_sat": 25_000_000, "txid": "t1"}, pool)
        self.assertEqual(kwargs["amount"], Decimal("0.25"))
        self.assertEqual(kwargs["tx_hash"], "t1")


class GenericApiIngestTests(IngestFixtureMixin, TestCase):
    def test_ingest_creates_then_dedupes(self):
        pool = self.make_pool(
            ingest_provider="generic_api",
            api_base_url="https://pool.example.com/api/payouts",
            api_key_encrypted="pool-secret-key",
        )
        payload = [
            {"amount": "0.25", "tx_hash": "tx-a", "timestamp": 1_700_000_000},
            {"amount": "0.10", "tx_hash": "tx-b", "timestamp": 1_700_000_100},
        ]
        with patch("apps.fleet.ingest.httpx.get", return_value=FakeResponse(payload)) as get:
            first = ingest_pool(pool)
            second = ingest_pool(pool)

        self.assertEqual(first["created"], 2)
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["duplicates"], 2)
        self.assertEqual(PoolPayout.objects.filter(pool=pool).count(), 2)
        auth = get.call_args.kwargs["headers"]["Authorization"]
        self.assertEqual(auth, "Bearer pool-secret-key")

        pool.refresh_from_db()
        self.assertEqual(pool.last_ingest_status, "ok")
        self.assertIsNotNone(pool.last_ingest_at)

    def test_upstream_failure_is_stamped_not_raised(self):
        pool = self.make_pool(
            ingest_provider="generic_api",
            api_base_url="https://pool.example.com/api/payouts",
        )
        with patch("apps.fleet.ingest.httpx.get", side_effect=httpx.ConnectError("offline")):
            result = ingest_pool(pool)

        self.assertIn("error", result)
        pool.refresh_from_db()
        self.assertEqual(pool.last_ingest_status, "error")
        self.assertIn("ConnectError", pool.last_ingest_error)


class MempoolIngestTests(IngestFixtureMixin, TestCase):
    def test_confirmed_payment_to_address_is_recorded_once(self):
        address = "bc1qexampleaddress000000000000000000000"
        pool = self.make_pool(
            ingest_provider="mempool_btc",
            payout_address=address,
        )
        payload = [
            {
                "txid": "confirmed-tx",
                "status": {"confirmed": True, "block_time": 1_700_000_000},
                "vout": [
                    {"scriptpubkey_address": address, "value": 50_000_000},
                    {"scriptpubkey_address": "bc1qsomeoneelse", "value": 999},
                ],
            },
            {
                "txid": "pending-tx",
                "status": {"confirmed": False},
                "vout": [{"scriptpubkey_address": address, "value": 10_000_000}],
            },
        ]
        with patch("apps.fleet.ingest.httpx.get", return_value=FakeResponse(payload)):
            result = ingest_pool(pool)

        self.assertEqual(result["created"], 1)
        payout = PoolPayout.objects.get(pool=pool)
        self.assertEqual(payout.amount, Decimal("0.5"))
        self.assertEqual(payout.tx_hash, "confirmed-tx")
        self.assertFalse(PoolPayout.objects.filter(pool=pool, tx_hash="pending-tx").exists())


class NormalizeTelemetryTests(IngestFixtureMixin, TestCase):
    def test_flexible_keys_and_board_average(self):
        sample = normalize_telemetry_sample(
            {
                "hashrate": 187.5,
                "power_w": 3150,
                "board_temps": [60, 62, 64],
                "fan": 0.5,
                "accepted_shares": 120,
                "rejected_shares": 3,
                "uptime": 3600,
            }
        )
        self.assertEqual(sample["hashrate_ths"], Decimal("187.5"))
        self.assertEqual(sample["temp_board_c"], 62.0)
        self.assertEqual(sample["fan_rpm"], 3250)
        self.assertTrue(sample["is_mining"])

    def test_sample_without_hashrate_or_power_is_rejected(self):
        with self.assertRaises(IngestError):
            normalize_telemetry_sample({"temp_board_c": 55})


class PoolWebhookTests(IngestFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.pool = self.make_pool(ingest_provider="webhook", webhook_secret="whsec-test")
        self.url = f"/api/v1/fleet/pools/{self.pool.pk}/payout-webhook/"
        self.client = APIClient()

    def _post_signed(self, payload_obj, secret="whsec-test"):
        raw = json.dumps(payload_obj).encode()
        return self.client.post(
            self.url,
            data=raw,
            content_type="application/json",
            HTTP_X_SIGNATURE=sign_payload(secret, raw),
        )

    def test_valid_signature_creates_and_replay_dedupes(self):
        payload = {"amount": "0.125", "tx_hash": "wh-tx-1"}
        first = self._post_signed(payload)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.data["created"], 1)

        replay = self._post_signed(payload)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay.data["duplicates"], 1)
        self.assertEqual(PoolPayout.objects.filter(pool=self.pool).count(), 1)

    def test_invalid_signature_is_rejected(self):
        response = self._post_signed({"amount": "0.125", "tx_hash": "wh-tx-2"}, secret="wrong")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(PoolPayout.objects.count(), 0)


class RigTelemetryPushTests(IngestFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.rig = self.make_rig(telemetry_secret="agent-secret")
        self.url = f"/api/v1/fleet/rigs/{self.rig.pk}/telemetry-ingest/"
        self.client = APIClient()

    def _post_signed(self, payload_obj, secret="agent-secret"):
        raw = json.dumps(payload_obj).encode()
        return self.client.post(
            self.url,
            data=raw,
            content_type="application/json",
            HTTP_X_SIGNATURE=sign_payload(secret, raw),
        )

    def test_valid_push_records_rig_agent_sample(self):
        response = self._post_signed(
            {"hashrate_ths": "195.5", "power_actual_w": "3200", "temp_board_c": 61.5, "fan_rpm": 4100}
        )
        self.assertEqual(response.status_code, 201, response.content)
        telemetry = RigTelemetry.objects.get(rig=self.rig)
        self.assertEqual(telemetry.source, "rig_agent")
        self.assertEqual(telemetry.hashrate_ths, Decimal("195.5"))

        self.rig.refresh_from_db()
        self.assertEqual(self.rig.last_collector_status, "ok")

    def test_invalid_signature_records_nothing(self):
        response = self._post_signed({"hashrate_ths": "10"}, secret="nope")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(RigTelemetry.objects.count(), 0)

    def test_malformed_sample_is_400(self):
        response = self._post_signed({"temp_board_c": 55})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(RigTelemetry.objects.count(), 0)


class PollCollectorTests(IngestFixtureMixin, TestCase):
    def test_poll_records_http_sample(self):
        rig = self.make_rig(collector_url="http://192.0.2.10/telemetry.json")
        payload = {"hashrate_ths": "188", "power_w": 3100, "board_temps": [58, 60], "fan_rpm": 3900}
        with patch("apps.fleet.ingest.httpx.get", return_value=FakeResponse(payload)):
            result = poll_rig_collectors()

        self.assertEqual(result["polled"], 1)
        self.assertEqual(result["failed"], 0)
        telemetry = RigTelemetry.objects.get(rig=rig)
        self.assertEqual(telemetry.source, "rig_http")
        rig.refresh_from_db()
        self.assertEqual(rig.last_collector_status, "ok")

    def test_poll_failure_is_stamped(self):
        rig = self.make_rig(collector_url="http://192.0.2.10/telemetry.json")
        with patch("apps.fleet.ingest.httpx.get", side_effect=httpx.ConnectTimeout("slow")):
            result = poll_rig_collectors()

        self.assertEqual(result["failed"], 1)
        rig.refresh_from_db()
        self.assertEqual(rig.last_collector_status, "error")
        self.assertIn("ConnectTimeout", rig.last_collector_error)


class SimulatorPrecedenceTests(IngestFixtureMixin, TestCase):
    def test_recent_real_telemetry_excludes_rig_from_simulator(self):
        rig = self.make_rig()
        RigTelemetry.objects.create(
            rig=rig,
            recorded_at=timezone.now(),
            hashrate_ths=Decimal("190"),
            source="rig_http",
            is_mining=True,
        )

        result = simulate_rig()

        self.assertEqual(result["simulated"], 0)
        # Explicit operator-triggered ticks must also preserve fresh real telemetry.
        explicit = simulate_rig(rig_id=str(rig.pk))
        self.assertEqual(explicit["simulated"], 0)
        self.assertEqual(explicit["skipped_real"], 1)
        self.assertFalse(RigTelemetry.objects.filter(rig=rig, source="simulator").exists())

    def test_stale_real_telemetry_falls_back_to_simulator(self):
        rig = self.make_rig()
        RigTelemetry.objects.create(
            rig=rig,
            recorded_at=timezone.now() - timedelta(minutes=30),
            hashrate_ths=Decimal("190"),
            source="rig_http",
            is_mining=True,
        )

        result = simulate_rig()

        self.assertEqual(result["simulated"], 1)
