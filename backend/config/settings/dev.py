"""Local development settings.

Defaults to SQLite so `manage.py migrate` works with no Docker running.
Set DB_ENGINE=postgres in .env once `docker compose up db` is available.
"""
from .base import *  # noqa: F401,F403
from .base import REST_FRAMEWORK

DEBUG = True

# Stable only for local SQLite; never reuse this key or value outside development.
FIELD_ENCRYPTION_KEY = FIELD_ENCRYPTION_KEY or "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
ALLOWED_HOSTS = ["*"]

REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "DEFAULT_RENDERER_CLASSES": (
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ),
}

CORS_ALLOW_ALL_ORIGINS = True
SECURE_SSL_REDIRECT = False

# Local development should not require a running Redis.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "cryptomine-dev",
    }
}

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# The production schedule is still not installed here: its remaining tasks
# expect live custody, fleet and pool integrations and would only log errors.
# The price feed is the exception - EUR valuation for the travel-rule
# threshold must track live rates in local and demo stacks too, and the task
# fails soft (skipped) when PRICE_FEED_URL is unset.
CELERY_BEAT_SCHEDULE = {
    "refresh-price-quotes": {
        "task": "apps.pricing.tasks.refresh_price_quotes",
        "schedule": 300.0,
    },
    # Simulated fleet physics: drives RigTelemetry for rigs that have no real
    # collector yet. Runs every 30 seconds so the customer-facing miner detail
    # page shows live hashrate, temperature, fan speed and share counts.
    "simulate-rig-telemetry": {
        "task": "apps.fleet.tasks.simulate_rig",
        "schedule": 30.0,
        "options": {"queue": "fleet"},
    },
    "poll-rig-collectors": {
        "task": "apps.fleet.tasks.poll_rig_collectors",
        "schedule": 60.0,
        "options": {"queue": "fleet"},
    },
    "ingest-pool-payouts": {
        "task": "apps.fleet.tasks.ingest_pool_payouts",
        "schedule": 300.0,
        "options": {"queue": "fleet"},
    },
}

LOG_LEVEL = "DEBUG"
