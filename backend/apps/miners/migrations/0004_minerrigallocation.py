# Physical fleet capacity claims for rental orders.
import uuid

import apps.common.fields
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fleet", "0004_rigtelemetry_coin_mined"),
        ("miners", "0003_minersku_hardware_class_minersku_reference_hardware"),
    ]

    operations = [
        migrations.CreateModel(
            name="MinerRigAllocation",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("unit_index", models.PositiveIntegerField(help_text="Zero-based unit position within the rental order.")),
                ("reserved_hashrate_ths", apps.common.fields.HashrateField(help_text="Exact portion of this rig's sellable hashrate committed to the unit.")),
                ("status", models.CharField(choices=[("reserved", "Reserved for unpaid or paid order"), ("active", "Backing an active customer contract"), ("released", "Capacity released")], db_index=True, default="reserved", max_length=12)),
                ("reserved_until", models.DateTimeField(db_index=True)),
                ("activated_at", models.DateTimeField(blank=True, null=True)),
                ("released_at", models.DateTimeField(blank=True, null=True)),
                ("release_reason", models.CharField(blank=True, default="", max_length=255)),
                ("miner", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rig_allocations", to="miners.virtualminer")),
                ("order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rig_allocations", to="orders.order")),
                ("rig", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="capacity_allocations", to="fleet.miningrig")),
            ],
            options={
                "ordering": ("order_id", "unit_index", "rig_id"),
                "indexes": [
                    models.Index(fields=["rig", "status"], name="rig_alloc_rig_status_idx"),
                    models.Index(fields=["order", "status"], name="rig_alloc_order_status_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("order", "unit_index", "rig"), name="uniq_order_unit_rig_allocation"),
                    models.CheckConstraint(condition=models.Q(("reserved_hashrate_ths__gt", 0)), name="rig_allocation_hashrate_positive"),
                ],
            },
        ),
    ]
