import hmac
from datetime import timedelta

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin

from apps.dashboard.admin import dashboard_site
from django.core.cache import caches
from django.db import connections
from django.http import HttpResponse, JsonResponse
from django.urls import include, path
from django.utils import timezone
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.permissions import IsAdminUser

VERSION = "0.1.0"


def healthz(_request):
    """Liveness probe. Deliberately touches nothing external."""

    return JsonResponse({"status": "ok", "version": VERSION})


def _database_up() -> bool:
    try:
        connection = connections["default"]
        connection.ensure_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return True
    except Exception:  # noqa: BLE001 - readiness probes must report, not raise
        return False


def _cache_up() -> bool:
    cache = caches["default"]
    backend = cache.__class__.__module__.lower()
    try:
        if "redis" in backend:
            import redis

            client = redis.Redis.from_url(
                getattr(settings, "REDIS_CACHE_URL", "redis://localhost:6379/3"),
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            try:
                return bool(client.ping())
            finally:
                client.close()

        cache.set("cryptomine:readyz", "ok", timeout=5)
        ready = cache.get("cryptomine:readyz") == "ok"
        cache.delete("cryptomine:readyz")
        return ready
    except Exception:  # noqa: BLE001
        return False


def readyz(request):
    """Readiness probe. Database always; cache when ``?deep=1`` is supplied."""

    checks = {"database": _database_up()}
    if request.GET.get("deep") in {"1", "true", "yes"}:
        checks["cache"] = _cache_up()
    ready = all(checks.values())
    return JsonResponse(
        {"status": "ready" if ready else "not_ready", "checks": checks},
        status=200 if ready else 503,
    )


def _metrics_authorized(request) -> bool:
    token = str(getattr(settings, "METRICS_TOKEN", "") or "")
    if not token:
        return bool(settings.DEBUG)
    supplied = request.headers.get("X-Metrics-Token", "")
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    return bool(supplied) and hmac.compare_digest(supplied, token)


def metrics(request):
    """Prometheus exposition for operational counts; token-protected in prod."""

    if not _metrics_authorized(request):
        return JsonResponse({"detail": "Metrics access denied."}, status=403)

    database_up = _database_up()
    cache_up = _cache_up()
    lines = [
        "# HELP cryptomine_build_info Build information.",
        "# TYPE cryptomine_build_info gauge",
        f'cryptomine_build_info{{version="{VERSION}"}} 1',
        "# HELP cryptomine_database_up Database connectivity (1=up).",
        "# TYPE cryptomine_database_up gauge",
        f"cryptomine_database_up {1 if database_up else 0}",
        "# HELP cryptomine_cache_up Cache connectivity (1=up).",
        "# TYPE cryptomine_cache_up gauge",
        f"cryptomine_cache_up {1 if cache_up else 0}",
    ]

    if database_up:
        from apps.accounts.models import User, UserStatus
        from apps.kyc.models import CaseStatus, VerificationCase
        from apps.miners.models import VirtualMiner, VirtualMinerStatus
        from apps.wallets.models import (
            CustodyApiCall,
            Deposit,
            DepositStatus,
            WebhookEvent,
            WebhookEventStatus,
            Withdrawal,
            WithdrawalStatus,
        )

        since = timezone.now() - timedelta(hours=24)
        metrics_values = {
            "cryptomine_users_total": User.objects.count(),
            "cryptomine_active_users_total": User.objects.filter(status=UserStatus.ACTIVE).count(),
            "cryptomine_active_miners_total": VirtualMiner.objects.filter(status=VirtualMinerStatus.ACTIVE).count(),
            "cryptomine_kyc_open_total": VerificationCase.objects.filter(
                status__in=(CaseStatus.SUBMITTED, CaseStatus.IN_REVIEW, CaseStatus.INFO_REQUESTED)
            ).count(),
            "cryptomine_withdrawals_pending_total": Withdrawal.objects.filter(
                status=WithdrawalStatus.PENDING_APPROVAL
            ).count(),
            "cryptomine_credited_deposits_unswept_total": Deposit.objects.filter(
                status=DepositStatus.CREDITED, swept_at__isnull=True, is_sandbox=False
            ).count(),
            "cryptomine_failed_webhooks_total": WebhookEvent.objects.filter(status=WebhookEventStatus.FAILED).count(),
            "cryptomine_custody_api_failures_24h_total": CustodyApiCall.objects.filter(
                succeeded=False, created_at__gte=since
            ).count(),
        }
        for name, value in metrics_values.items():
            lines.extend([f"# HELP {name} Operational count.", f"# TYPE {name} gauge", f"{name} {value}"])

    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; version=0.0.4; charset=utf-8")


# The OpenAPI schema/Swagger enumerate the full API surface (including
# backoffice and webhook paths): open in DEBUG, staff-only otherwise.
if settings.DEBUG:
    _schema_view = SpectacularAPIView.as_view()
    _docs_view = SpectacularSwaggerView.as_view(url_name="schema")
else:
    _schema_view = SpectacularAPIView.as_view(permission_classes=(IsAdminUser,))
    _docs_view = SpectacularSwaggerView.as_view(url_name="schema", permission_classes=(IsAdminUser,))

urlpatterns = [
    path("healthz", healthz),
    path("readyz", readyz),
    path("metrics", metrics),
    path("django-admin/", dashboard_site.urls),
    # Users dashboard (stand‑alone page)
    path("users/", include("apps.dashboard.urls")),
    path("api/v1/", include("apps.common.urls")),
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/kyc/", include("apps.kyc.urls")),
    path("api/v1/wallets/", include("apps.wallets.urls")),
    path("api/v1/ledger/", include("apps.ledger.urls")),
    path("api/v1/fleet/", include("apps.fleet.urls")),
    path("api/v1/miners/", include("apps.miners.urls")),
    path("api/v1/orders/", include("apps.orders.urls")),
    path("api/v1/accrual/", include("apps.accrual.urls")),
    path("api/v1/pricing/", include("apps.pricing.urls")),
    path("api/v1/backoffice/", include("apps.backoffice.urls")),
    path("api/schema/", _schema_view, name="schema"),
    path("api/docs/", _docs_view, name="swagger-ui"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

admin.site.site_header = "CryptoMine Backoffice"
admin.site.site_title = "CryptoMine"
admin.site.index_title = "Operations, compliance review and fleet control"
