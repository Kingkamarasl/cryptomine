"""Fleet telemetry derivation and capacity snapshot tests."""
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.miners.models import MinerSku, VirtualMiner, VirtualMinerStatus
from apps.pricing.models import Asset

from .models import Facility, FleetCapacitySnapshot, MiningRig, RigStatus, RigTelemetry
from .tasks import collect_rig_telemetry, simulate_rig, snapshot_fleet_hashrate

CAPTURED = "2026-01-01T00:00:00+00:00"
PASSWORD = "test-password-123"


class FleetTaskFixtureMixin:
    def setUp(self):
        self.user = User.objects.create_user(email="fleet@example.com", password=PASSWORD)
        self.asset = Asset.objects.get(slug="bitcoin-btc")
        self.facility = Facility.objects.create(name="Iceland One", code="ISL-01", country="IS")

    def make_rig(self, *, name="Rig", measured="0", sellable="0", algorithm="sha256", is_sellable=True):
        return MiningRig.objects.create(
            facility=self.facility,
            name=f"{name}-{uuid4().hex[:6]}",
            serial_number=f"sn-{uuid4().hex}",
            algorithm=algorithm,
            nominal_hashrate_ths=Decimal("200"),
            measured_hashrate_ths=Decimal(measured),
            sellable_hashrate_ths=Decimal(sellable),
            power_draw_w=Decimal("1000"),
            efficiency_jth=Decimal("20"),
            status=RigStatus.ONLINE,
            is_sellable=is_sellable,
        )

    def make_miner(self, effective, *, algorithm="sha256", status=VirtualMinerStatus.ACTIVE):
        sku = MinerSku.objects.create(
            name=f"SKU {uuid4().hex[:6]}",
            slug=f"sku-{uuid4().hex}",
            algorithm=algorithm,
            reward_asset=self.asset,
            rental_asset=self.asset,
            base_hashrate_ths=Decimal("10"),
            base_power_w=Decimal("50"),
            rental_price=Decimal("5"),
        )
        return VirtualMiner.objects.create(
            user=self.user,
            sku=sku,
            algorithm=algorithm,
            reward_asset=self.asset,
            base_hashrate_ths=Decimal("10"),
            effective_hashrate_ths=Decimal(effective),
            status=status,
            expires_at=timezone.now() + timedelta(days=30) if status == VirtualMinerStatus.ACTIVE else None,
        )


class CollectRigTelemetryTests(FleetTaskFixtureMixin, TestCase):
    def test_uses_latest_real_sample_and_marks_missing_as_stale(self):
        rig = self.make_rig()
        stale_rig = self.make_rig(name="Silent")
        now = timezone.now()
        RigTelemetry.objects.create(rig=rig, recorded_at=now - timedelta(minutes=20), hashrate_ths=Decimal("100"))
        RigTelemetry.objects.create(rig=rig, recorded_at=now, hashrate_ths=Decimal("125"))

        result = collect_rig_telemetry()

        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["stale"], 1)
        rig.refresh_from_db()
        stale_rig.refresh_from_db()
        self.assertEqual(rig.measured_hashrate_ths, Decimal("125"))
        # No sample means no invented hashrate - the stored value stays put.
        self.assertEqual(stale_rig.measured_hashrate_ths, Decimal("0"))

    def test_rerun_is_idempotent(self):
        rig = self.make_rig()
        RigTelemetry.objects.create(rig=rig, hashrate_ths=Decimal("90"))

        first = collect_rig_telemetry()
        second = collect_rig_telemetry()

        self.assertEqual(first["updated"], 1)
        self.assertEqual(second["updated"], 0)
        self.assertEqual(second["unchanged"], 1)
        rig.refresh_from_db()
        self.assertEqual(rig.measured_hashrate_ths, Decimal("90"))

    def test_window_excludes_older_samples(self):
        rig = self.make_rig()
        now = timezone.now()
        RigTelemetry.objects.create(rig=rig, recorded_at=now - timedelta(hours=2), hashrate_ths=Decimal("70"))
        RigTelemetry.objects.create(rig=rig, recorded_at=now, hashrate_ths=Decimal("80"))

        result = collect_rig_telemetry(since=(now - timedelta(hours=1)).isoformat())

        self.assertEqual(result["stale"], 0)
        self.assertEqual(result["updated"], 1)
        rig.refresh_from_db()
        self.assertEqual(rig.measured_hashrate_ths, Decimal("80"))


class SnapshotFleetHashrateTests(FleetTaskFixtureMixin, TestCase):
    def test_total_sold_unsold_are_derived_and_period_is_idempotent(self):
        self.make_rig(measured="180", sellable="150")
        self.make_rig(name="Spare", measured="40", sellable="50")
        self.make_miner("100")

        first = snapshot_fleet_hashrate(captured_at=CAPTURED)
        second = snapshot_fleet_hashrate(captured_at=CAPTURED)

        self.assertEqual(first["snapshots"], 1)
        self.assertEqual(second["snapshots"], 1)
        self.assertEqual(FleetCapacitySnapshot.objects.count(), 1)
        snapshot = FleetCapacitySnapshot.objects.get(algorithm="sha256")
        self.assertEqual(snapshot.total_nominal_ths, Decimal("400"))
        self.assertEqual(snapshot.total_measured_ths, Decimal("220"))
        self.assertEqual(snapshot.sellable_ths, Decimal("200"))
        self.assertEqual(snapshot.sold_ths, Decimal("100"))
        self.assertEqual(snapshot.unsold_ths, Decimal("100"))
        self.assertEqual(snapshot.utilisation_pct, Decimal("50.000"))
        self.assertFalse(snapshot.over_capacity_ceiling)
        self.assertEqual(snapshot.rigs_total, 2)
        self.assertEqual(snapshot.rigs_online, 2)

    def test_over_capacity_ceiling_logs_warning(self):
        self.make_rig(measured="100", sellable="100")
        self.make_miner("95")

        with self.assertLogs("apps.fleet.tasks", level="WARNING") as captured:
            result = snapshot_fleet_hashrate(captured_at=CAPTURED)

        self.assertEqual(result["over_capacity"], ["sha256"])
        self.assertTrue(any("fleet_over_capacity" in line for line in captured.output))
        snapshot = FleetCapacitySnapshot.objects.get(algorithm="sha256")
        self.assertTrue(snapshot.over_capacity_ceiling)

    @override_settings(MINING={"MAX_CAPACITY_UTILISATION": 0.5})
    def test_ceiling_is_read_from_settings(self):
        self.make_rig(measured="100", sellable="100")
        self.make_miner("60")
        result = snapshot_fleet_hashrate(captured_at=CAPTURED)
        self.assertEqual(result["over_capacity"], ["sha256"])

    def test_miner_only_algorithm_without_backing_rigs_is_flagged(self):
        self.make_miner("25", algorithm="kHeavyHash")
        result = snapshot_fleet_hashrate(captured_at=CAPTURED)
        snapshot = FleetCapacitySnapshot.objects.get(algorithm="kHeavyHash")
        self.assertEqual(snapshot.sellable_ths, Decimal("0"))
        self.assertEqual(snapshot.sold_ths, Decimal("25"))
        self.assertEqual(result["over_capacity"], ["kHeavyHash"])


class SimulateRigTests(FleetTaskFixtureMixin, TestCase):
    def seed_state(self, rig, **overrides):
        """Persist a sim_state whose last tick was 30s ago, so the next tick
        advances the physics by a real dt instead of initialising at dt=0."""
        state = {
            "board_temp_c": 25.0,
            "board_temps": [25.0, 25.0, 25.0],
            "exhaust_temp_c": 25.0,
            "fan_fraction": 1.0,
            "hashrate_ths": 0.0,
            "power_w": 0.0,
            "energy_kwh": 0.0,
            "uptime_seconds": 0.0,
            "ambient_temp_c": 25.0,
            "sim_time": 0.0,
            "share_accumulator": 0.0,
            "last_sim_at": (timezone.now() - timedelta(seconds=30)).isoformat(),
        }
        state.update(overrides)
        rig.sim_state = state
        rig.save(update_fields=["sim_state", "updated_at"])
        return rig

    def test_tick_advances_physics_and_writes_telemetry(self):
        rig = self.seed_state(self.make_rig())
        result = simulate_rig(rig_id=str(rig.pk))

        self.assertEqual(result["simulated"], 1)
        self.assertEqual(result["skipped"], 0)
        telemetry = RigTelemetry.objects.get(rig=rig, source="simulator")
        self.assertTrue(telemetry.is_mining)
        # dt really was consumed (not dropped): hashrate approaches the
        # 200 TH/s nameplate target instead of staying at zero.
        self.assertGreater(telemetry.hashrate_ths, Decimal("150"))
        self.assertGreater(telemetry.power_actual_w, Decimal("0"))
        self.assertGreater(telemetry.accepted_shares + telemetry.rejected_shares, 0)
        self.assertIsNotNone(telemetry.temp_board_c)

        rig.refresh_from_db()
        self.assertEqual(rig.measured_hashrate_ths, telemetry.hashrate_ths)
        # last_sim_at must survive into the next tick's state.
        self.assertTrue(rig.sim_state["last_sim_at"])

    def test_targeted_simulation_does_not_override_recent_real_telemetry(self):
        rig = self.seed_state(self.make_rig(measured="100"))
        RigTelemetry.objects.create(
            rig=rig,
            hashrate_ths=Decimal("195"),
            source="rig_agent",
            is_mining=True,
        )

        result = simulate_rig(rig_id=str(rig.pk))

        self.assertEqual(result["simulated"], 0)
        self.assertEqual(result["skipped_real"], 1)
        self.assertFalse(RigTelemetry.objects.filter(rig=rig, source="simulator").exists())
        rig.refresh_from_db()
        self.assertEqual(rig.measured_hashrate_ths, Decimal("100"))

    def test_turbo_out_hashes_eco(self):
        eco = self.seed_state(self.make_rig(name="Eco"))
        eco.operating_mode = "eco"
        eco.save(update_fields=["operating_mode", "updated_at"])
        turbo = self.seed_state(self.make_rig(name="Turbo"))
        turbo.operating_mode = "turbo"
        turbo.save(update_fields=["operating_mode", "updated_at"])

        simulate_rig(rig_id=str(eco.pk))
        simulate_rig(rig_id=str(turbo.pk))

        eco.refresh_from_db()
        turbo.refresh_from_db()
        self.assertGreater(turbo.measured_hashrate_ths, eco.measured_hashrate_ths * Decimal("1.4"))

    def test_faulted_rig_still_mines_degraded(self):
        rig = self.seed_state(self.make_rig())
        rig.fault_state = "performance"
        rig.save(update_fields=["fault_state", "updated_at"])

        result = simulate_rig(rig_id=str(rig.pk))

        self.assertEqual(result["simulated"], 1)
        rig.refresh_from_db()
        self.assertEqual(rig.status, RigStatus.DEGRADED)
        telemetry = RigTelemetry.objects.get(rig=rig, source="simulator")
        self.assertTrue(telemetry.is_mining)
        # Board health 0.66 applies to the 200 TH/s nameplate.
        self.assertAlmostEqual(float(telemetry.hashrate_ths), 132.0, delta=1.0)
        self.assertEqual(telemetry.raw_payload["board_health"], 0.66)

    def test_thermal_shutdown_trips_rig_offline(self):
        rig = self.seed_state(self.make_rig(), ambient_temp_c=45.0, fan_fraction=0.0)
        rig.temp_limit_c = 80
        rig.save(update_fields=["temp_limit_c", "updated_at"])

        result = simulate_rig(rig_id=str(rig.pk))

        self.assertEqual(result["shutdowns"], 1)
        rig.refresh_from_db()
        self.assertEqual(rig.status, RigStatus.OFFLINE)
        telemetry = RigTelemetry.objects.get(rig=rig, source="simulator")
        self.assertTrue(telemetry.raw_payload["thermal_shutdown"])
        self.assertFalse(telemetry.is_mining)

    def test_offline_rig_tick_does_not_crash(self):
        rig = self.seed_state(self.make_rig())
        rig.status = RigStatus.OFFLINE
        rig.save(update_fields=["status", "updated_at"])

        result = simulate_rig(rig_id=str(rig.pk))

        self.assertEqual(result["simulated"], 1)
        self.assertEqual(result["skipped"], 0)
        telemetry = RigTelemetry.objects.get(rig=rig, source="simulator")
        self.assertFalse(telemetry.is_mining)
        self.assertEqual(telemetry.hashrate_ths, Decimal("0"))

    def test_bulk_run_skips_offline_rigs(self):
        rig = self.seed_state(self.make_rig())
        rig.status = RigStatus.OFFLINE
        rig.save(update_fields=["status", "updated_at"])

        result = simulate_rig()

        self.assertEqual(result["simulated"], 0)
        self.assertFalse(RigTelemetry.objects.filter(rig=rig, source="simulator").exists())
