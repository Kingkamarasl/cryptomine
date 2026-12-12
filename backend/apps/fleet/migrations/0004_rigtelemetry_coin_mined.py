# Rigs mine coins directly: record coin_mined per telemetry sample.
import apps.common.fields
from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fleet", "0003_ingestion"),
    ]

    operations = [
        migrations.AddField(
            model_name="rigtelemetry",
            name="coin_mined",
            field=apps.common.fields.UnsignedCryptoAmountField(
                decimal_places=18,
                default=Decimal("0"),
                help_text="Coin mined by this rig in this sample period.",
                max_digits=38,
            ),
        ),
    ]
