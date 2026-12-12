# Conservatively account for pre-allocation customer miners that already link to rigs.
from decimal import Decimal

import apps.common.fields
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


ACTIVE_STATUSES = ("active", "paused", "suspended")


def backfill_legacy_rig_claims(apps, schema_editor):
    VirtualMiner = apps.get_model("miners", "VirtualMiner")
    MinerRigAllocation = apps.get_model("miners", "MinerRigAllocation")
    now = django.utils.timezone.now()

    legacy_miners = VirtualMiner.objects.filter(
        status__in=ACTIVE_STATUSES,
        is_sandbox=False,
    ).prefetch_related("allocated_rigs")

    for miner in legacy_miners.iterator():
        rig_ids = list(miner.allocated_rigs.values_list("pk", flat=True))
        if not rig_ids:
            # No physical mapping exists to reconcile. The runtime capacity
            # guard intentionally blocks new sales until staff resolve it.
            continue

        required = Decimal(miner.effective_hashrate_ths)
        for rig_id in rig_ids:
            already_backed = MinerRigAllocation.objects.filter(
                miner_id=miner.pk,
                rig_id=rig_id,
                status="active",
            ).aggregate(total=models.Sum("reserved_hashrate_ths"))["total"] or Decimal("0")
            missing = required - Decimal(already_backed)
            if missing <= 0:
                continue

            # A null order marks a conservative legacy claim. Claim the full
            # miner hashrate on each linked rig so ambiguous multi-rig history
            # can never be interpreted as spare capacity.
            MinerRigAllocation.objects.create(
                order_id=None,
                rig_id=rig_id,
                miner_id=miner.pk,
                unit_index=0,
                reserved_hashrate_ths=missing,
                status="active",
                reserved_until=miner.expires_at or now,
                activated_at=miner.started_at or now,
                released_at=None,
                release_reason="",
            )


class Migration(migrations.Migration):

    dependencies = [
        ("miners", "0004_minerrigallocation"),
    ]

    operations = [
        migrations.AlterField(
            model_name="minerrigallocation",
            name="order",
            field=models.ForeignKey(
                blank=True,
                help_text="Source rental or upgrade order; null only for conservatively reconciled legacy backing.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="rig_allocations",
                to="orders.order",
            ),
        ),
        migrations.RunPython(backfill_legacy_rig_claims, migrations.RunPython.noop),
    ]
