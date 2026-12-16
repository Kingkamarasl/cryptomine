# Real telemetry collectors + real pool-payout ingestion configuration.
import apps.common.fields
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fleet", "0002_miningrig_operating_controls"),
    ]

    operations = [
        migrations.AddField(
            model_name="miningrig",
            name="collector_url",
            field=models.CharField(
                blank=True,
                default="",
                help_text="HTTP(S) JSON telemetry endpoint polled by poll_rig_collectors. Blank disables polling.",
                max_length=512,
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="telemetry_secret",
            field=apps.common.fields.EncryptedCharField(
                blank=True,
                default="",
                help_text="HMAC-SHA256 shared secret for signed push ingestion from the on-rig agent. Encrypted at rest.",
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="last_collector_at",
            field=models.DateTimeField(blank=True, help_text="Last successful/attempted collection.", null=True),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="last_collector_status",
            field=models.CharField(
                blank=True, default="", help_text="Last collection outcome: ok or error.", max_length=16
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="last_collector_error",
            field=models.TextField(blank=True, default="", help_text="Last collector error detail."),
        ),
        migrations.AddField(
            model_name="miningpool",
            name="ingest_provider",
            field=models.CharField(
                choices=[
                    ("manual", "Manual entry"),
                    ("generic_api", "Poll pool API (generic JSON)"),
                    ("mempool_btc", "Watch payout address (mempool.space)"),
                    ("webhook", "Signed webhook push"),
                ],
                db_index=True,
                default="manual",
                help_text="How PoolPayout rows are ingested for this pool.",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="miningpool",
            name="webhook_secret",
            field=apps.common.fields.EncryptedCharField(
                blank=True,
                default="",
                help_text="HMAC-SHA256 shared secret for the payout webhook. Encrypted at rest.",
            ),
        ),
        migrations.AddField(
            model_name="miningpool",
            name="last_ingest_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="miningpool",
            name="last_ingest_status",
            field=models.CharField(blank=True, default="", help_text="ok or error.", max_length=16),
        ),
        migrations.AddField(
            model_name="miningpool",
            name="last_ingest_error",
            field=models.TextField(blank=True, default=""),
        ),
    ]
