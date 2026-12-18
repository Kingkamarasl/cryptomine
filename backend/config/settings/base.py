"""Settings shared by every environment.

Environment-specific files (dev/prod/test) import `from .base import *` and
override only what differs. Secrets come from `.env` at the repo root via
`config.env`; nothing sensitive is hardcoded here.
"""
from datetime import timedelta

from corsheaders.defaults import default_headers
from django.core.management.utils import get_random_secret_key

from config.env import BASE_DIR, env, env_bool, env_list

# --- Paths ------------------------------------------------------------------
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# --- Core -------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY", default="") or get_random_secret_key()
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
APPEND_SLASH = True

# --- Applications -----------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
]

THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "django_filters",
    "drf_spectacular",
    "django_celery_beat",
]

LOCAL_APPS = [
    "apps.common",
    "apps.accounts",
    "apps.pricing",
    "apps.ledger",
    "apps.kyc",
    "apps.wallets",
    "apps.fleet",
    "apps.miners",
    "apps.orders",
    "apps.accrual",
    "apps.backoffice",
    "apps.dashboard",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# --- Middleware -------------------------------------------------------------
MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.common.middleware.StaffAdminMfaMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.common.middleware.RequestIDMiddleware",
    "apps.common.middleware.ApiAuditLogMiddleware",
]

# --- Templates --------------------------------------------------------------
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Database ---------------------------------------------------------------
_db_engine = env("DB_ENGINE", default="").strip().lower()

if _db_engine in ("postgres", "postgresql"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME", default="cryptomine"),
            "USER": env("DB_USER", default="cryptomine"),
            "PASSWORD": env("DB_PASSWORD", default=""),
            "HOST": env("DB_HOST", default="localhost"),
            "PORT": env("DB_PORT", default="5432"),
            "CONN_MAX_AGE": 60,
            "ATOMIC_REQUESTS": False,
            "OPTIONS": {"connect_timeout": 10},
        }
    }
else:
    # Zero-dependency local development. Production must set DB_ENGINE=postgres.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {"timeout": 20},
        }
    }

# Money is never float. The ledger uses NUMERIC(38,18) so that satoshi-level
# crypto amounts and 18-decimal ERC-20 tokens survive round-tripping exactly.
DATABASE_ROUTERS = []

# --- Auth -------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "/api/v1/auth/login/"
PASSWORD_RESET_TIMEOUT = 3600

# --- I18N -------------------------------------------------------------------
LANGUAGE_CODE = "en-gb"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# All monetary and hashrate maths runs in UTC. Never use naive datetimes.

# --- Static / media ---------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = []

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Application-level field encryption. Generate once and keep in a secrets manager:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", default="")

# KYC documents are sensitive personal data under GDPR Art. 9. In production
# MEDIA_ROOT must point at encrypted storage with access logging, and the
# /media/ URL must never be publicly routable. See apps.kyc.storage.
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# --- REST framework ---------------------------------------------------------
# Trusted proxies in front of Django (nginx, plus a TLS-terminating LB when
# present). DRF's default throttle keys on this: with NUM_PROXIES unset it
# uses the entire client-controlled X-Forwarded-For string, so the anon rate
# limit can be bypassed by rotating header values. Right-to-left selection
# matches apps.common.middleware.client_ip().
TRUSTED_PROXY_HOPS = env("TRUSTED_PROXY_HOPS", default=1, cast=int)

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "apps.accounts.authentication.CookieJWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.DefaultPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.common.exceptions.api_exception_handler",
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "NUM_PROXIES": TRUSTED_PROXY_HOPS,
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.AnonRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "user": "600/hour",
        "anon": "120/hour",
        # Auth endpoints get their own, much tighter scopes. Credential stuffing
        # and SMS pumping are cheap for an attacker and expensive for us.
        "auth_login": "10/hour",
        "auth_register": "5/hour",
        "auth_token_send": "5/hour",
        "auth_token_verify": "10/hour",
        "kyc_upload": "30/hour",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "CHECK_REVOKE_TOKEN": True,
    "UPDATE_LAST_LOGIN": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": SECRET_KEY,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
    "TOKEN_OBTAIN_SERIALIZER": "apps.accounts.serializers.TokenObtainSerializer",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "CryptoMine API",
    "DESCRIPTION": "Virtual miner rental platform backed by a self-operated fleet.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
    # Several models legitimately have a `status` or `tier` field with different
    # choice sets. Without overrides drf-spectacular emits names like
    # "Status2b8Enum", which makes generated TypeScript types unreadable.
    "ENUM_NAME_OVERRIDES": {
        "UserStatusEnum": "apps.accounts.models.UserStatus.choices",
        "KycTierEnum": "apps.accounts.models.KycTier.choices",
        "CaseStatusEnum": "apps.kyc.models.CaseStatus.choices",
        "CaseTierEnum": "apps.kyc.models.CaseTier.choices",
        "DocumentStatusEnum": "apps.kyc.models.DocumentStatus.choices",
        "RiskLevelEnum": "apps.kyc.models.RiskLevel.choices",
        "DepositStatusEnum": "apps.wallets.models.DepositStatus.choices",
        "WithdrawalStatusEnum": "apps.wallets.models.WithdrawalStatus.choices",
        "EntryStatusEnum": "apps.ledger.models.EntryStatus.choices",
        "EntryTypeEnum": "apps.ledger.models.EntryType.choices",
        "EpochStatusEnum": "apps.accrual.models.EpochStatus.choices",
        "OrderStatusEnum": "apps.orders.models.OrderStatus.choices",
        "MinerStatusEnum": "apps.miners.models.VirtualMinerStatus.choices",
    },
}

# --- CORS / CSRF ------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173")
CORS_ALLOW_CREDENTIALS = True
# The SPA sends X-Request-ID on every request and Idempotency-Key on money
# operations; neither is in corsheaders' default allowlist, so cross-origin
# preflights (Docker dev: :5173 -> :8000) failed and no API call could run.
# Same-origin deployments (Vite proxy, prod nginx) never noticed.
CORS_ALLOW_HEADERS = [*default_headers, "x-request-id", "idempotency-key"]
CORS_EXPOSE_HEADERS = ["X-Request-ID"]
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS
FRONTEND_BASE_URL = env("FRONTEND_BASE_URL", default="http://localhost:5173")
PAGE_TITLE = env("PAGE_TITLE", default="CryptoMine")

# --- Celery -----------------------------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=env("REDIS_URL", default="redis://localhost:6379/1"))
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/2")
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_TIME_LIMIT = 600
CELERY_TASK_SOFT_TIME_LIMIT = 540
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {
    "apps.wallets.tasks.*": {"queue": "custody"},
    "apps.accrual.tasks.*": {"queue": "accrual"},
    "apps.fleet.tasks.*": {"queue": "fleet"},
    "apps.kyc.tasks.*": {"queue": "compliance"},
}
# Deliberately empty here; prod installs config.celery.PROD_BEAT_SCHEDULE.
CELERY_BEAT_SCHEDULE = {}

# --- Cache ------------------------------------------------------------------
# Shared cache rather than per-process LocMem, so cached platform metadata and
# rate limits stay consistent across API and worker processes. dev.py overrides
# this with LocMem so local development needs no running Redis.
REDIS_CACHE_URL = env("REDIS_CACHE_URL", default=env("REDIS_URL", default="redis://localhost:6379/3"))
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_CACHE_URL,
        "KEY_PREFIX": "cryptomine",
        "TIMEOUT": 300,
    }
}

# --- Custody: Fystack -------------------------------------------------------
FYSTACK = {
    "BASE_URL": env("Fystack_BASE_URL", default="https://api.fystack.io/api/v1").rstrip("/"),
    "API_KEY": env("Fystack_API_KEY", default=""),
    "API_SECRET": env("Fystack_API_SECRET", default=""),
    "SWEEP_TASK_ID": env("Fystack_SWEEP_TASK_ID", default=""),
    "USER_WALLET_TYPE": env("Fystack_USER_WALLET_TYPE", default="standard"),
    "TREASURY_WALLET_ID": env("Fystack_TREASURY_WALLET_ID", default=""),
    # Ed25519 public key from GET /workspaces/:id/webhook-verification-key,
    # hex encoded. Webhook signatures are Ed25519, not HMAC.
    "WEBHOOK_PUBLIC_KEY": env("Fystack_WEBHOOK_PUBLIC_KEY", default=""),
    "WEBHOOK_SECRET": env("Fystack_WEBHOOK_SECRET", default=""),
    # Seconds to wait on Fystack before a request is treated as failed and
    # retried by the worker. Signing operations are slower than reads.
    "TIMEOUT_READS": 15.0,
    "TIMEOUT_SIGNING": 60.0,
    "MAX_RETRIES": 5,
}

# --- Compliance: global operation, EU home jurisdiction ---------------------
COMPLIANCE = {
    "HOME_JURISDICTION": env("COMPLIANCE_HOME_JURISDICTION", default="IE"),
    # Regulation (EU) 2023/1113 travel rule. Applies to all transfers
    # regardless of amount for CASPs; the EUR threshold below is the point at
    # which full beneficiary verification is enforced before broadcast.
    "TRAVEL_RULE_THRESHOLD_EUR": int(env("TRAVEL_RULE_THRESHOLD_EUR", default="1000")),
    # AMLR / 6AMLD: CDD records retained 5 years after the relationship ends.
    "KYC_RETENTION_YEARS": int(env("KYC_RETENTION_YEARS", default="5")),
    # A newly added withdrawal address is unusable for this long. Defeats a
    # stolen session adding an attacker address and draining the balance.
    "WITHDRAWAL_ADDRESS_COOLDOWN_HOURS": int(env("WITHDRAWAL_ADDRESS_COOLDOWN_HOURS", default="24")),
    # Target turnaround for the manual review queue. CDD that sits unreviewed is
    # both a compliance exposure and the main cause of abandoned onboarding.
    "REVIEW_SLA_DAYS": int(env("KYC_REVIEW_SLA_DAYS", default="1")),
    # Worldwide onboarding except comprehensively sanctioned jurisdictions
    # (apps/common/countries.SANCTIONED_COUNTRY_CODES); override via env.
    "RESTRICTED_COUNTRIES": env_list("RESTRICTED_COUNTRIES", "BY,CU,IR,KP,RU,SY"),
    # MiCA CASP authorisation reference, displayed to users in the footer.
    "CASP_LICENCE_REF": env("CASP_LICENCE_REF", default=""),
    "CASP_REGULATOR": env("CASP_REGULATOR", default=""),
}

# --- Fleet / mining economics ----------------------------------------------
MINING = {
    "ACCRUAL_EPOCH_MINUTES": int(env("ACCRUAL_EPOCH_MINUTES", default="1440")),
    # Refuses to distribute more than the fleet actually produced. Turning this
    # off converts the platform into a shortfall-funded scheme; do not.
    "ENFORCE_NO_OVERSELL": env_bool("ACCRUAL_ENFORCE_NO_OVERSELL", True),
    "FALLBACK_BTC_EUR_RATE": float(env("FALLBACK_BTC_EUR_RATE", default="60000")),
    # Maximum fraction of fleet hashrate that may be sold at once, leaving head
    # room for rig failures without diluting existing renters.
    "MAX_CAPACITY_UTILISATION": float(env("MAX_CAPACITY_UTILISATION", default="0.90")),
}

# --- Pricing ----------------------------------------------------------------
# Live EUR valuation feeds the AMLR travel-rule threshold and the EUR tier
# limits. With no URL the refresh task skips and every EUR check fails closed,
# so a missing feed can never silently mis-price a compliance decision.
PRICE_FEED_URL = env("PRICE_FEED_URL", default="")
PRICE_FEED_CURRENCY = env("PRICE_FEED_CURRENCY", default="EUR")
PRICE_FEED_SOURCE = env("PRICE_FEED_SOURCE", default="coingecko")
PRICE_FEED_TIMEOUT_SECONDS = int(env("PRICE_FEED_TIMEOUT_SECONDS", default="10"))

# --- Email ------------------------------------------------------------------
EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="no-reply@localhost")
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = int(env("EMAIL_PORT", default="587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)

# --- Security ---------------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

# --- Observability ----------------------------------------------------------
METRICS_TOKEN = env("METRICS_TOKEN", default="")
SENTRY_DSN = env("SENTRY_DSN", default="")
APP_ENV = env("APP_ENV", default="production" if not DEBUG else "development")

# --- Logging ----------------------------------------------------------------
LOG_LEVEL = env("LOG_LEVEL", default="INFO")
LOG_FORMAT = env("LOG_FORMAT", default="text").strip().lower()
_request_id_filter = "apps.common.logging.RequestIDFilter"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": _request_id_filter}},
    "formatters": {
        "verbose": {
            "format": "%(levelname)s %(asctime)s [%(request_id)s] %(name)s %(message)s",
        },
        "json": {"()": "apps.common.logging.JSONLogFormatter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json" if LOG_FORMAT == "json" else "verbose",
            "filters": ["request_id"],
        },
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.db.backends": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "apps": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        # Custody calls are logged loudly: every signature request is auditable.
        "apps.wallets": {"handlers": ["console"], "level": "DEBUG" if DEBUG else "INFO", "propagate": False},
    },
}

# --- Business constants -----------------------------------------------------
# Tier caps are seeded into the database as TierLimit rows by a data migration;
# these are only the fallbacks used before that migration has run, and the values
# the public /meta/ endpoint reports.
DEFAULT_TIER_LIMITS = {
    0: {
        "label": "Explore",
        "deposit_cap_eur": 0,
        "single_withdraw_limit_eur": 0,
        "withdraw_enabled": False,
        "rent_enabled": False,
    },
    1: {
        "label": "Basic",
        "deposit_cap_eur": 1000,
        "single_withdraw_limit_eur": 0,
        "withdraw_enabled": False,
        "rent_enabled": True,
    },
    2: {
        "label": "Verified",
        "deposit_cap_eur": None,
        "single_withdraw_limit_eur": 10000,
        "withdraw_enabled": True,
        "rent_enabled": True,
    },
    3: {
        "label": "Enhanced",
        "deposit_cap_eur": None,
        "single_withdraw_limit_eur": None,
        "withdraw_enabled": True,
        "rent_enabled": True,
    },
}

# --- Accounts / onboarding --------------------------------------------------
# Current document versions. Bumping either invalidates prior acceptance and
# forces re-consent on next login, which is what a material terms change needs.
TOS_VERSION = env("TOS_VERSION", default="2026.1")
PRIVACY_VERSION = env("PRIVACY_VERSION", default="2026.1")

ACCOUNTS = {
    "EMAIL_TOKEN_TTL_MINUTES": int(env("EMAIL_TOKEN_TTL_MINUTES", default="1440")),
    "PHONE_CODE_TTL_MINUTES": int(env("PHONE_CODE_TTL_MINUTES", default="10")),
    "PHONE_CODE_LENGTH": 6,
    "PHONE_CODE_MAX_ATTEMPTS": 5,
    "RESET_TOKEN_TTL_MINUTES": int(env("RESET_TOKEN_TTL_MINUTES", default="60")),
    # Temporary hold after a password or 2FA change. Standard defence against an
    # attacker who has taken over a session draining the balance immediately.
    "WITHDRAWAL_LOCK_HOURS": int(env("WITHDRAWAL_LOCK_HOURS", default="24")),
    # Registration is possible without a deposit; the account simply starts at
    # tier 0/1 and the deposit wall is enforced by TierLimit, not here.
    "ALLOW_REGISTRATION": env_bool("ALLOW_REGISTRATION", True),
    "REQUIRE_TOS_ACCEPTANCE": True,
}

# SMS delivery is pluggable so a provider can be swapped without touching views.
# The console backend logs codes in development; production must set a real one.
SMS_BACKEND = env("SMS_BACKEND", default="apps.accounts.sms.ConsoleSmsBackend")
SMS_SENDER_ID = env("SMS_SENDER_ID", default="CryptoMine")
