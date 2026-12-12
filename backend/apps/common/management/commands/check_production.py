"""Production readiness command: configuration checks plus live infra probes."""

from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import caches
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from apps.common.checks import production_configuration_checks


class Command(BaseCommand):
    help = "Run production configuration checks and optional DB/cache/broker connectivity probes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--skip-connectivity",
            action="store_true",
            help="Only validate settings; do not connect to database, cache or broker.",
        )

    def handle(self, *args, **options):
        failures = []

        messages = production_configuration_checks()
        for message in messages:
            style = self.style.ERROR if message.is_serious() else self.style.WARNING
            self.stdout.write(style(f"{message.id}: {message.msg}"))
            if message.hint:
                self.stdout.write(f"  Hint: {message.hint}")
            if message.is_serious():
                failures.append(message.id)

        if not options["skip_connectivity"]:
            failures.extend(self._check_connectivity())

        if failures:
            raise CommandError(f"Production checks failed: {', '.join(dict.fromkeys(failures))}")
        self.stdout.write(self.style.SUCCESS("Production configuration checks passed."))

    def _check_connectivity(self):
        failures = []

        try:
            connection = connections["default"]
            connection.ensure_connection()
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            self.stdout.write(self.style.SUCCESS("Database connectivity: OK"))
        except Exception as exc:  # noqa: BLE001 - command should report any probe failure
            failures.append("connectivity.database")
            self.stdout.write(self.style.ERROR(f"Database connectivity: FAILED ({exc})"))

        try:
            self._check_cache()
            self.stdout.write(self.style.SUCCESS("Cache connectivity: OK"))
        except Exception as exc:  # noqa: BLE001
            failures.append("connectivity.cache")
            self.stdout.write(self.style.ERROR(f"Cache connectivity: FAILED ({exc})"))

        try:
            self._check_broker()
            self.stdout.write(self.style.SUCCESS("Celery broker connectivity: OK"))
        except Exception as exc:  # noqa: BLE001
            failures.append("connectivity.broker")
            self.stdout.write(self.style.ERROR(f"Celery broker connectivity: FAILED ({exc})"))

        return failures

    def _check_cache(self):
        cache = caches["default"]
        backend = cache.__class__.__module__.lower()
        if "redis" in backend:
            import redis

            url = getattr(settings, "REDIS_CACHE_URL", "")
            client = redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
            try:
                client.ping()
            finally:
                client.close()
            return

        cache.set("cryptomine:healthcheck", "ok", timeout=5)
        if cache.get("cryptomine:healthcheck") != "ok":
            raise RuntimeError("cache round-trip failed")
        cache.delete("cryptomine:healthcheck")

    def _check_broker(self):
        url = str(getattr(settings, "CELERY_BROKER_URL", "") or "")
        parsed = urlparse(url)
        if parsed.scheme not in {"redis", "rediss"}:
            raise RuntimeError("broker is not Redis")

        from config.celery import app as celery_app

        with celery_app.connection(transport_options={"socket_timeout": 2}) as connection:
            connection.ensure_connection(max_retries=1)
