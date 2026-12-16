# Rigs mine coins directly: record rig_output_coin per epoch.
import apps.common.fields
from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accrual", "0002_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="accrualepoch",
            name="rig_output_coin",
            field=apps.common.fields.UnsignedCryptoAmountField(
                decimal_places=18,
                default=Decimal("0"),
                help_text="Sum of RigTelemetry.coin_mined in this window; rigs mine directly.",
                max_digits=38,
            ),
        ),
    ]
