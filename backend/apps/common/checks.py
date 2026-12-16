"""Production configuration checks.

These are deploy checks, so they run with ``manage.py check --deploy``. In a
non-debug deployment they are errors; under ``DEBUG=True`` they are warnings so
local development can still inspect the gap between dev and prod settings.
"""

from pathlib import Path
from urllib.parse import urlparse

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register


@register(Tags.security, Tags.database, Tags.caches, deploy=True)
def production_configuration_checks(app_configs=None, **kwargs):
    errors = []
    production = not settings.DEBUG
    level = Error if production else Warning

    def add(condition, message, hint, check_id):
        if condition:
            errors.append(level(message, hint=hint, id=check_id))

    database = settings.DATABASES.get("default", {})
    engine = str(database.get("ENGINE", ""))
    add(
        "postgresql" not in engine,
        "Production must use PostgreSQL.",
        "Set DB_ENGINE=postgres and configure DB_NAME, DB_USER, DB_PASSWORD and DB_HOST.",
        "crypto.E001",
    )
    add(
        "postgresql" in engine and not database.get("PASSWORD"),
        "PostgreSQL password is empty.",
        "Set DB_PASSWORD from the deployment secret store.",
        "crypto.E002",
    )
    add(
        "postgresql" in engine and not database.get("HOST"),
        "PostgreSQL host is empty.",
        "Set DB_HOST to the managed database or Docker service name.",
        "crypto.E003",
    )

    cache_backend = str(settings.CACHES.get("default", {}).get("BACKEND", "")).lower()
    add(
        "redis" not in cache_backend,
        "Production cache must use Redis.",
        "Configure CACHES['default'] with django.core.cache.backends.redis.RedisCache.",
        "crypto.E010",
    )
    for name, url in (
        ("CELERY_BROKER_URL", getattr(settings, "CELERY_BROKER_URL", "")),
        ("CELERY_RESULT_BACKEND", getattr(settings, "CELERY_RESULT_BACKEND", "")),
    ):
        parsed = urlparse(str(url or ""))
        add(
            parsed.scheme not in {"redis", "rediss"} or not parsed.netloc,
            f"{name} must be a Redis URL.",
            f"Set {name} to redis:// or rediss:// with a host.",
            "crypto.E011" if name.endswith("BROKER_URL") else "crypto.E012",
        )

    add(
        len(str(getattr(settings, "SECRET_KEY", ""))) < 32,
        "SECRET_KEY is too short for production.",
        "Set DJANGO_SECRET_KEY to at least 32 characters from the secret store.",
        "crypto.E020",
    )

    encryption_key = str(getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "")
    encryption_valid = False
    if encryption_key:
        try:
            from cryptography.fernet import Fernet

            Fernet(encryption_key.encode())
            encryption_valid = True
        except Exception:  # noqa: BLE001 - check should report, not crash
            encryption_valid = False
    add(
        not encryption_valid,
        "FIELD_ENCRYPTION_KEY must be a valid Fernet key.",
        "Generate one with Fernet.generate_key() and store it only in deployment secrets.",
        "crypto.E021",
    )

    allowed_hosts = list(getattr(settings, "ALLOWED_HOSTS", []) or [])
    add(
        not allowed_hosts or "*" in allowed_hosts,
        "ALLOWED_HOSTS must name production hosts explicitly.",
        "Remove wildcards and set DJANGO_ALLOWED_HOSTS to the public hostnames.",
        "crypto.E030",
    )
    add(
        bool(getattr(settings, "CORS_ALLOW_ALL_ORIGINS", False)),
        "CORS cannot allow all origins in production.",
        "Set CORS_ALLOWED_ORIGINS to the deployed frontend origin(s).",
        "crypto.E031",
    )
    insecure_origins = [
        origin
        for origin in getattr(settings, "CORS_ALLOWED_ORIGINS", []) or []
        if str(origin).startswith("http://") and "localhost" not in str(origin)
    ]
    add(
        bool(insecure_origins),
        "Credentialed CORS origins must use HTTPS in production.",
        "Change non-local CORS origins to https:// URLs.",
        "crypto.E032",
    )
    add(
        not getattr(settings, "SESSION_COOKIE_SECURE", False),
        "Session and JWT cookies must require HTTPS.",
        "Set SESSION_COOKIE_SECURE=True in production settings.",
        "crypto.E033",
    )
    add(
        not getattr(settings, "CSRF_COOKIE_SECURE", False),
        "CSRF cookies must require HTTPS.",
        "Set CSRF_COOKIE_SECURE=True in production settings.",
        "crypto.E034",
    )
    add(
        not getattr(settings, "SECURE_SSL_REDIRECT", False),
        "HTTP requests must redirect to HTTPS in production.",
        "Enable SECURE_SSL_REDIRECT behind the TLS terminator.",
        "crypto.E035",
    )

    local_email_backends = (
        "django.core.mail.backends.console.EmailBackend",
        "django.core.mail.backends.dummy.EmailBackend",
        "django.core.mail.backends.locmem.EmailBackend",
        "django.core.mail.backends.filebased.EmailBackend",
    )
    add(
        getattr(settings, "EMAIL_BACKEND", "") in local_email_backends,
        "Production email must use a real delivery backend.",
        "Configure EMAIL_BACKEND for the transactional email provider.",
        "crypto.E040",
    )
    add(
        "@localhost" in str(getattr(settings, "DEFAULT_FROM_EMAIL", "")),
        "DEFAULT_FROM_EMAIL still uses a localhost address.",
        "Set a monitored production sender address.",
        "crypto.E041",
    )
    add(
        getattr(settings, "SMS_BACKEND", "") in {
            "apps.accounts.sms.ConsoleSmsBackend",
            "apps.accounts.sms.DummySmsBackend",
            "apps.accounts.sms.UnconfiguredSmsBackend",
        },
        "Production SMS must use a real provider backend.",
        "Set SMS_BACKEND to the configured Twilio/Vonage/MessageBird backend.",
        "crypto.E042",
    )

    fystack = getattr(settings, "FYSTACK", {}) or {}
    for slug, setting_name in (
        ("E050", "API_KEY"),
        ("E051", "API_SECRET"),
        ("E052", "WEBHOOK_PUBLIC_KEY"),
    ):
        add(
            not fystack.get(setting_name),
            f"Fystack {setting_name} is not configured.",
            "Set the Fystack credential in deployment secrets.",
            f"crypto.{slug}",
        )
    add(
        not fystack.get("SWEEP_TASK_ID"),
        "Fystack sweep task is not configured.",
        "Set FYSTACK_SWEEP_TASK_ID so credited deposits can be swept by the provider.",
        "crypto.W060",
    )
    add(
        not fystack.get("TREASURY_WALLET_ID"),
        "Fystack treasury wallet is not configured.",
        "Set FYSTACK_TREASURY_WALLET_ID for withdrawal signing and sweep reconciliation.",
        "crypto.W061",
    )

    media_root = Path(str(getattr(settings, "MEDIA_ROOT", "")))
    base_dir = Path(str(getattr(settings, "BASE_DIR", "")))
    add(
        media_root == base_dir / "media",
        "MEDIA_ROOT is the default local media directory.",
        "Mount encrypted private storage or configure object storage; never expose KYC media publicly.",
        "crypto.W070",
    )
    add(
        not getattr(settings, "CELERY_BEAT_SCHEDULE", None),
        "Celery beat schedule is empty.",
        "Use production settings so custody, expiry and compliance jobs are scheduled.",
        "crypto.W080",
    )

    compliance = getattr(settings, "COMPLIANCE", {}) or {}
    add(
        not compliance.get("CASP_LICENCE_REF") or not compliance.get("CASP_REGULATOR"),
        "MiCA CASP licence reference/regulator is not configured.",
        "Record the authorisation details before accepting production customers.",
        "crypto.W090",
    )

    return errors
