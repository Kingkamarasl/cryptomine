"""Create illustrative ASIC / GPU / CPU SKUs for local demos.

Dry-run by default: the catalogue controls what customers can rent and at what
price, so writing rows is an explicit ``--apply`` decision. Values are
indicative class figures, not a quote or a yield promise.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

from apps.miners.models import MinerSku
from apps.pricing.models import Asset

CATALOG = (
    {
        "slug": "asic-sha256-s21-class",
        "name": "ASIC · Antminer S21 class",
        "tier_name": "ASIC",
        "hardware_class": "asic",
        "reference_hardware": "Bitmain Antminer S21 (200 TH/s class)",
        "algorithm": "sha256",
        "reward_asset": "bitcoin-btc",
        "rental_asset": "usdt-tron",
        "base_hashrate_ths": Decimal("200"),
        "base_power_w": Decimal("3500"),
        "base_efficiency_jth": Decimal("17.5"),
        "rental_price": Decimal("250"),
        "total_supply": 25,
        "specs": {
            "manufacturer": "Bitmain",
            "model": "Antminer S21",
            "release_year": 2023,
            "cooling": "air",
            "noise_db": "~75 dB",
            "dimensions_mm": "400 × 195 × 290",
            "indicative_hashrate": "~200 TH/s",
            "indicative_power_w": "~3,500 W",
            "indicative_efficiency_jth": "~17.5 J/TH",
            "real_world_hashrate": "200 TH/s SHA-256",
            "algorithm_note": "Single-algorithm ASIC; not repurposable to another proof-of-work.",
            "note": "Indicative class figures from the manufacturer's published specification; firmware and ambient temperature vary.",
        },
    },
    {
        "slug": "gpu-8x4090-class",
        "name": "GPU · 8× RTX 4090 rig class",
        "tier_name": "GPU",
        "hardware_class": "gpu",
        "reference_hardware": "8× NVIDIA RTX 4090 rig (~1 GH/s Ethash class)",
        "algorithm": "ethash",
        "reward_asset": "ether-evm",
        "rental_asset": "usdt-tron",
        "base_hashrate_ths": Decimal("0.12"),
        "base_power_w": Decimal("3600"),
        "base_efficiency_jth": Decimal("30"),
        "rental_price": Decimal("80"),
        "total_supply": 10,
        "specs": {
            "manufacturer": "NVIDIA",
            "model": "8× RTX 4090 rig",
            "release_year": 2022,
            "cooling": "air",
            "noise_db": "Rig-dependent",
            "gpu_count": 8,
            "memory_per_card": "24 GB GDDR6X",
            "real_world_hashrate": "~1 GH/s Ethash class (algorithm-dependent)",
            "indicative_power_w": "~3,000–3,600 W per rig",
            "algorithm_note": "Retargetable across memory-hard algorithms; efficiency varies by coin.",
            "note": "Memory-hard multi-algorithm rig. Indicative class figures only; driver, memory timings and algorithm change real performance.",
        },
    },
    {
        "slug": "cpu-epyc-class",
        "name": "CPU · EPYC 7742 node",
        "tier_name": "CPU",
        "hardware_class": "cpu",
        "reference_hardware": "AMD EPYC 7742 node (~50–65 kH/s RandomX class)",
        "algorithm": "randomx",
        "reward_asset": "ether-evm",
        "rental_asset": "usdt-tron",
        "base_hashrate_ths": Decimal("0.002"),
        "base_power_w": Decimal("300"),
        "base_efficiency_jth": Decimal("150"),
        "rental_price": Decimal("20"),
        "total_supply": 10,
        "specs": {
            "manufacturer": "AMD",
            "model": "EPYC 7742 node",
            "release_year": 2019,
            "cooling": "air",
            "noise_db": "Server-dependent",
            "cores": "64C / 128T",
            "real_world_hashrate": "~50–65 kH/s RandomX class",
            "indicative_power_w": "~200–400 W per node",
            "algorithm_note": "Cache-sensitive; competitive mainly on CPU-only algorithms.",
            "note": "CPU proofs and infrastructure roles. Lowest dedicated proof-of-work throughput.",
        },
    },
)


class Command(BaseCommand):
    help = "Create illustrative ASIC/GPU/CPU miner SKUs (dry-run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write rows. Without this the command only prints.")
        parser.add_argument("--update", action="store_true", help="Update existing SKUs with the same slug.")

    def handle(self, *args, **options):
        apply = options["apply"]
        update = options["update"]
        created = updated = 0

        for data in CATALOG:
            try:
                reward_asset = Asset.objects.get(slug=data["reward_asset"])
                rental_asset = Asset.objects.get(slug=data["rental_asset"])
            except Asset.DoesNotExist as exc:
                raise CommandError(f"Missing seeded asset: {exc}") from exc

            defaults = {
                "name": data["name"],
                "tier_name": data["tier_name"],
                "description": (
                    f"Illustrative {data['hardware_class'].upper()} contract modelled on "
                    f"{data['reference_hardware']}. Rewards are a variable pro-rata share of realised output."
                ),
                "marketing_summary": f"{data['hardware_class'].upper()} class · indicative figures, not a yield promise.",
                "hardware_class": data["hardware_class"],
                "reference_hardware": data["reference_hardware"],
                "algorithm": data["algorithm"],
                "reward_asset": reward_asset,
                "rental_asset": rental_asset,
                "base_hashrate_ths": data["base_hashrate_ths"],
                "base_power_w": data["base_power_w"],
                "base_efficiency_jth": data["base_efficiency_jth"],
                "rental_price": data["rental_price"],
                "billing_period": "month",
                "min_term_periods": 1,
                "max_term_periods": 12,
                "reward_mode": "pro_rata_actual",
                "platform_fee_bps": 1000,
                "total_supply": data["total_supply"],
                "requires_kyc_tier": 1,
                "is_active": True,
                "specs": data["specs"],
                "sort_order": {"asic": 10, "gpu": 20, "cpu": 30}[data["hardware_class"]],
            }

            existing = MinerSku.objects.filter(slug=data["slug"]).first()
            if existing and not update:
                self.stdout.write(f"skip   {data['slug']} (exists; use --update)")
                continue
            if not apply:
                verb = "update" if existing else "create"
                self.stdout.write(f"would {verb} {data['slug']} [{data['hardware_class']}]")
                continue

            _row, was_created = MinerSku.objects.update_or_create(slug=data["slug"], defaults=defaults)
            if was_created:
                created += 1
                self.stdout.write(self.style.SUCCESS(f"created {data['slug']}"))
            else:
                updated += 1
                self.stdout.write(self.style.SUCCESS(f"updated {data['slug']}"))

        if not apply:
            self.stdout.write("Dry run only. Re-run with --apply to write the catalogue.")
        else:
            self.stdout.write(self.style.SUCCESS(f"Done: {created} created, {updated} updated."))
