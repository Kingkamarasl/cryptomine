import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("cryptomine")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# The beat schedule is only installed in production settings so that a local
# `celery beat` does not spam errors for tasks that arrive with milestone 2.
PROD_BEAT_SCHEDULE = {
    # Custody: reconcile Fystack-reported balances against the internal ledger.
    "sync-fystack-balances": {
        "task": "apps.wallets.tasks.sync_wallet_balances",
        "schedule": crontab(minute="*/5"),
    },
    "poll-deposit-confirmations": {
        "task": "apps.wallets.tasks.poll_pending_deposits",
        "schedule": 60.0,
    },
    # Fleet telemetry feeding the capacity-utilisation guard.
    "collect-rig-telemetry": {
        "task": "apps.fleet.tasks.collect_rig_telemetry",
        "schedule": 300.0,
    },
    # Simulated rig physics (Antminer X9 model). Writes RigTelemetry for rigs
    # without a real collector yet, on the fleet queue every 30 seconds.
    "simulate-rig-telemetry": {
        "task": "apps.fleet.tasks.simulate_rig",
        "schedule": 30.0,
        "options": {"queue": "fleet"},
    },
    # Real telemetry: poll collector_url rigs every minute; push-agent rigs
    # write their own rows via the signed ingest endpoint.
    "poll-rig-collectors": {
        "task": "apps.fleet.tasks.poll_rig_collectors",
        "schedule": 60.0,
        "options": {"queue": "fleet"},
    },
    # Real pool payouts: pull providers (generic API / mempool) every 5m.
    # Webhook pools push; the accrual post task then books rows to the ledger.
    "ingest-pool-payouts": {
        "task": "apps.fleet.tasks.ingest_pool_payouts",
        "schedule": 300.0,
        "options": {"queue": "fleet"},
    },
    "snapshot-fleet-hashrate": {
        "task": "apps.fleet.tasks.snapshot_fleet_hashrate",
        "schedule": crontab(minute="*/15"),
    },
    # Pricing for EUR valuation and MiCA / AMLR thresholds. No feed calls are
    # made until PRICE_FEED_URL is configured.
    "refresh-price-quotes": {
        "task": "apps.pricing.tasks.refresh_price_quotes",
        "schedule": 300.0,
    },
    # Post real pool receipts into the reward-pool clearing account before
    # settlement consumes them.
    "post-pool-payouts": {
        "task": "apps.accrual.tasks.post_pool_payouts",
        "schedule": crontab(minute="*/5"),
    },
    # Reward distribution is idempotent and bounded by real pool payouts.
    "close-accrual-epoch": {
        "task": "apps.accrual.tasks.close_current_epoch",
        "schedule": crontab(minute="*/10"),
    },
    "rebuild-earnings-summaries": {
        "task": "apps.accrual.tasks.rebuild_earnings_summaries",
        "schedule": crontab(minute="*/15"),
    },
    "compute-reward-projections": {
        "task": "apps.accrual.tasks.compute_reward_projections",
        "schedule": crontab(hour=4, minute=0),
    },
    # Expiry of rental terms and termination of unpaid orders.
    "expire-virtual-miners": {
        "task": "apps.miners.tasks.expire_virtual_miners",
        "schedule": crontab(minute="*/15"),
    },
    "cancel-stale-orders": {
        "task": "apps.orders.tasks.cancel_stale_orders",
        "schedule": crontab(minute="*/5"),
    },
    # Compliance housekeeping.
    "flag-expired-kyc": {
        "task": "apps.kyc.tasks.flag_expired_documents",
        "schedule": crontab(hour=3, minute=0),
    },
    "apply-retention-policy": {
        "task": "apps.kyc.tasks.apply_retention_policy",
        "schedule": crontab(hour=3, minute=30),
    },
}
