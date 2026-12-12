# Operating controls for simulated fleet physics (eco/normal/turbo, fan, thermal).
from django.db import migrations, models
import django.core.validators


class Migration(migrations.Migration):

    dependencies = [
        ("fleet", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="miningrig",
            name="operating_mode",
            field=models.CharField(
                choices=[
                    ("eco", "Eco - reduced hashrate and power"),
                    ("normal", "Normal - nameplate operation"),
                    ("turbo", "Turbo - increased hashrate at higher heat"),
                ],
                db_index=True,
                default="normal",
                help_text="Mining profile. eco/normal/turbo scale hashrate, power and heat.",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="fan_mode",
            field=models.CharField(
                choices=[
                    ("auto", "Automatic fan curve"),
                    ("manual", "Manual fixed fan speed"),
                    ("max", "Maximum cooling"),
                ],
                db_index=True,
                default="auto",
                help_text="Fan control mode.",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="manual_fan_pct",
            field=models.PositiveSmallIntegerField(
                default=75,
                help_text="Manual fan target percentage when fan_mode is manual.",
                validators=[django.core.validators.MinValueValidator(20), django.core.validators.MaxValueValidator(100)],
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="temp_limit_c",
            field=models.PositiveSmallIntegerField(
                default=90,
                help_text="Thermal shutdown threshold in °C.",
                validators=[django.core.validators.MinValueValidator(75), django.core.validators.MaxValueValidator(105)],
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="fault_state",
            field=models.CharField(
                db_index=True,
                default="none",
                help_text="Simulated fault state: none, thermal, performance, board.",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="fault_board",
            field=models.PositiveSmallIntegerField(
                blank=True,
                help_text="Index of the faulted hashboard (0-based), when fault_state is set.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="fault_details",
            field=models.TextField(
                blank=True,
                default="",
                help_text="Human-readable fault description.",
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="fault_injected_at",
            field=models.DateTimeField(
                blank=True,
                help_text="When the fault was injected.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="miningrig",
            name="sim_state",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="Persistent rig simulation state (temperature, fan, hashrate, power, energy).",
            ),
        ),
    ]
