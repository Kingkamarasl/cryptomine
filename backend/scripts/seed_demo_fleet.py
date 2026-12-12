"""Seed a demo facility, rig and pool with ingestion configured.

Local/demo stacks only: refuses production settings and DEBUG-off databases,
the same guard as seed_e2e.py. Secrets default to obvious demo values and
are overridable via DEMO_RIG_SECRET / DEMO_POOL_SECRET — never rely on the
defaults anywhere users can reach.

    python scripts/seed_demo_fleet.py

Then push a test sample (signing key = the rig secret):

    body='{"hashrate_ths": 188.5, "power_w": 3180, "temp_board_c": 61}'
    sig = HMAC-SHA256(secret, body) hex
    POST /api/v1/fleet/rigs/<rig-uuid>/telemetry-ingest/  X-Signature: <sig>
"""
import os
import sys
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

if (
    not settings.DEBUG
    or "prod" in os.environ.get("DJANGO_SETTINGS_MODULE", "")
):
    raise SystemExit("seed_demo_fleet refused: local DEBUG databases only.")

from apps.fleet.models import Facility, FacilityStatus, MiningPool, MiningRig, RigStatus  # noqa: E402
from apps.pricing.models import Asset  # noqa: E402

RIG_SECRET = os.environ.get("DEMO_RIG_SECRET", "demo-rig-secret-change-me")
POOL_SECRET = os.environ.get("DEMO_POOL_SECRET", "demo-pool-secret-change-me")


def main() -> None:
    btc = Asset.objects.get(slug="bitcoin-btc")
    facility, _ = Facility.objects.update_or_create(
        code="DEMO-01",
        defaults={
            "name": "Demo Facility",
            "country": "IS",
            "status": FacilityStatus.OPERATIONAL,
            "cooling_type": "air",
        },
    )
    rig, _ = MiningRig.objects.update_or_create(
        serial_number="demo-rig-001",
        defaults={
            "facility": facility,
            "name": "Demo Rig 1",
            "make": "Bitmain",
            "model": "Antminer S21 (demo)",
            "algorithm": "sha256",
            "nominal_hashrate_ths": Decimal("200"),
            "sellable_hashrate_ths": Decimal("180"),
            "power_draw_w": Decimal("3500"),
            "efficiency_jth": Decimal("17.5"),
            "status": RigStatus.ONLINE,
            "telemetry_secret": RIG_SECRET,
            "collector_url": "",
        },
    )
    pool, _ = MiningPool.objects.update_or_create(
        name="Demo Pool",
        defaults={
            "algorithm": "sha256",
            "stratum_host": "stratum.demo.example.com",
            "payout_asset": btc,
            "payout_address": "",
            "fee_bps": 100,
            "ingest_provider": "webhook",
            "webhook_secret": POOL_SECRET,
            "is_active": True,
        },
    )
    print(f"Demo facility={facility.code} rig={rig.pk} pool={pool.pk}")
    print(f"Rig telemetry-ingest: POST /api/v1/fleet/rigs/{rig.pk}/telemetry-ingest/")
    print(f"Pool payout-webhook:  POST /api/v1/fleet/pools/{pool.pk}/payout-webhook/")


if __name__ == "__main__":
    main()
