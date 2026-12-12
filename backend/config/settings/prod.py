from .base import *  # noqa: F401,F403
from .base import MIDDLEWARE

from config.celery import PROD_BEAT_SCHEDULE
from config.env import env, env_bool

DEBUG = False

# Production must terminate TLS at the load balancer and forward the scheme,
# otherwise Django will emit http:// URLs in emails and redirects.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
# Health probes and the Prometheus scrape hit gunicorn directly over plain
# HTTP (no X-Forwarded-Proto), so without an exemption SecurityMiddleware
# answers 301: curl -f treats the redirect as success and the container
# reports healthy even when the database is down, while Prometheus fails to
# scrape /metrics. Verified against django.middleware.security, which matches
# these patterns against the path with the leading slash stripped.
SECURE_REDIRECT_EXEMPT = [r"^(healthz|readyz|metrics)(/|$)"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

MIDDLEWARE = ["django.middleware.gzip.GZipMiddleware", *MIDDLEWARE]
# Serve collectstatic output (Django admin CSS/JS) from gunicorn itself:
# the shipped nginx only proxies /api/, so without WhiteNoise the prod
# admin renders unstyled. Insert directly after SecurityMiddleware.
MIDDLEWARE.insert(2, "whitenoise.middleware.WhiteNoiseMiddleware")

CELERY_BEAT_SCHEDULE = PROD_BEAT_SCHEDULE

# Optional error reporting. The SDK is a production dependency; missing DSN is a
# valid deployment choice, but a malformed DSN should fail the deploy loudly.
if SENTRY_DSN:  # noqa: F405
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[DjangoIntegration()],
        environment=APP_ENV,  # noqa: F405
        release=env("SENTRY_RELEASE", default=""),
        traces_sample_rate=0.1,
    )

# Fail loudly rather than serving a platform with secrets misconfigured.
_silent = not env_bool("ALLOW_MISSING_PROD_SECRETS", False)
if _silent:
    from django.core.exceptions import ImproperlyConfigured

    _missing = [
        name
        for name, value in (
            ("FIELD_ENCRYPTION_KEY", FIELD_ENCRYPTION_KEY),  # noqa: F405
            ("Fystack_API_KEY", FYSTACK["API_KEY"]),  # noqa: F405
            ("Fystack_API_SECRET", FYSTACK["API_SECRET"]),  # noqa: F405
            ("Fystack_WEBHOOK_PUBLIC_KEY", FYSTACK["WEBHOOK_PUBLIC_KEY"]),  # noqa: F405
        )
        if not value
    ]
    if _missing:
        raise ImproperlyConfigured(
            f"Production is missing required secrets: {', '.join(_missing)}. "
            "Set them in .env. Refusing to start a custody platform unconfigured."
        )
