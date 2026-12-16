from django.conf import settings
from django.core.checks import Error, Warning
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from apps.common.checks import production_configuration_checks


def _valid_production_overrides():
    return {
        "DEBUG": False,
        "DATABASES": {
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "cryptomine",
                "USER": "cryptomine",
                "PASSWORD": "secret",
                "HOST": "db",
                "PORT": "5432",
            }
        },
        "CACHES": {
            "default": {
                "BACKEND": "django.core.cache.backends.redis.RedisCache",
                "LOCATION": "redis://redis:6379/3",
            }
        },
        "CELERY_BROKER_URL": "redis://redis:6379/1",
        "CELERY_RESULT_BACKEND": "redis://redis:6379/2",
        "REDIS_CACHE_URL": "redis://redis:6379/3",
        "SECRET_KEY": "x" * 64,
        "FIELD_ENCRYPTION_KEY": settings.FIELD_ENCRYPTION_KEY,
        "ALLOWED_HOSTS": ["app.example.com"],
        "CORS_ALLOW_ALL_ORIGINS": False,
        "CORS_ALLOWED_ORIGINS": ["https://app.example.com"],
        "SESSION_COOKIE_SECURE": True,
        "CSRF_COOKIE_SECURE": True,
        "SECURE_SSL_REDIRECT": True,
        "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "DEFAULT_FROM_EMAIL": "no-reply@example.com",
        "SMS_BACKEND": "apps.accounts.sms.ExampleSmsBackend",
        "FYSTACK": {
            **settings.FYSTACK,
            "API_KEY": "key",
            "API_SECRET": "secret",
            "WEBHOOK_PUBLIC_KEY": "00" * 32,
            "SWEEP_TASK_ID": "11111111-1111-1111-1111-111111111111",
            "TREASURY_WALLET_ID": "22222222-2222-2222-2222-222222222222",
        },
        "MEDIA_ROOT": "/srv/cryptomine-private/media",
        "CELERY_BEAT_SCHEDULE": {"task": {"task": "apps.wallets.tasks.sync_wallet_balances", "schedule": 300.0}},
        "COMPLIANCE": {
            **settings.COMPLIANCE,
            "CASP_LICENCE_REF": "12345",
            "CASP_REGULATOR": "Central Bank",
        },
    }


class ProductionConfigurationCheckTests(TestCase):
    def test_valid_production_configuration_has_no_findings(self):
        with override_settings(**_valid_production_overrides()):
            self.assertEqual(production_configuration_checks(), [])

    def test_invalid_production_configuration_is_errors_not_warnings(self):
        overrides = _valid_production_overrides()
        overrides.update(
            {
                "DATABASES": {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
                "CACHES": {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
                "CELERY_BROKER_URL": "memory://localhost",
                "CELERY_RESULT_BACKEND": "cache+memory://localhost",
                "FIELD_ENCRYPTION_KEY": "",
                "ALLOWED_HOSTS": ["*"],
                "CORS_ALLOW_ALL_ORIGINS": True,
                "CORS_ALLOWED_ORIGINS": ["http://example.com"],
                "SESSION_COOKIE_SECURE": False,
                "CSRF_COOKIE_SECURE": False,
                "SECURE_SSL_REDIRECT": False,
                "EMAIL_BACKEND": "django.core.mail.backends.console.EmailBackend",
                "DEFAULT_FROM_EMAIL": "no-reply@localhost",
                "SMS_BACKEND": "apps.accounts.sms.ConsoleSmsBackend",
                "FYSTACK": {**settings.FYSTACK, "API_KEY": "", "API_SECRET": "", "WEBHOOK_PUBLIC_KEY": ""},
            }
        )
        with override_settings(**overrides):
            messages = production_configuration_checks()

        ids = {message.id for message in messages}
        self.assertTrue(all(isinstance(message, Error) for message in messages))
        self.assertTrue(
            {
                "crypto.E001",
                "crypto.E010",
                "crypto.E011",
                "crypto.E021",
                "crypto.E030",
                "crypto.E031",
                "crypto.E033",
                "crypto.E040",
                "crypto.E042",
                "crypto.E050",
            }.issubset(ids)
        )

    def test_debug_mode_downgrades_findings_to_warnings(self):
        with override_settings(DEBUG=True, ALLOWED_HOSTS=["*"]):
            messages = production_configuration_checks()
        self.assertTrue(messages)
        self.assertTrue(all(isinstance(message, Warning) for message in messages))

    def test_check_production_command_passes_when_skip_connectivity(self):
        with override_settings(**_valid_production_overrides()):
            call_command("check_production", "--skip-connectivity")

    def test_check_production_command_fails_on_errors(self):
        with override_settings(DEBUG=False, ALLOWED_HOSTS=["*"]):
            with self.assertRaises(CommandError):
                call_command("check_production", "--skip-connectivity")
