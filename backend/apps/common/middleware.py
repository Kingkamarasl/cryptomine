"""Middleware for correlation ids and API access auditing."""
import logging
import time

from django.conf import settings
from django.http import HttpResponseRedirect

from .context import REQUEST_ID_HEADER, set_current_user_id, set_request_id

logger = logging.getLogger("apps.common.audit")

# Paths that would only add noise: health probes and static/media assets.
_SKIP_PREFIXES = ("/healthz", "/readyz", "/static/", "/media/", "/api/docs/", "/api/schema/")


class RequestIDMiddleware:
    """Accept an inbound X-Request-ID or mint one, and always return it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.headers.get(REQUEST_ID_HEADER)
        # Cap length so a hostile client cannot inflate log lines.
        request_id = set_request_id(incoming[:64] if incoming else None)
        request.request_id = request_id
        request.started_at = time.monotonic()
        response = self.get_response(request)
        response[REQUEST_ID_HEADER] = request_id
        return response


class StaffAdminMfaMiddleware:
    """Require an enrolled second factor for the Django admin.

    The admin can move money and change compliance records, so a password alone
    is not enough for staff. Bootstrap paths (login/logout/password change) stay
    reachable; everything else redirects to the SPA control panel, where MFA can
    be enrolled from the Security tab.
    """

    admin_prefix = "/django-admin/"
    exempt_prefixes = (
        "/django-admin/login/",
        "/django-admin/logout/",
        "/django-admin/password_change/",
        "/django-admin/jsi18n/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            request.path.startswith(self.admin_prefix)
            and user is not None
            and user.is_authenticated
            and user.is_staff
            and not user.mfa_enabled
            and not request.path.startswith(self.exempt_prefixes)
        ):
            base = str(getattr(settings, "FRONTEND_BASE_URL", "") or "").rstrip("/")
            return HttpResponseRedirect(f"{base}/cpanel?mfa=required")
        return self.get_response(request)


class ApiAuditLogMiddleware:
    """Log every authenticated mutating API call.

    This is an AMLR/MiCA expectation rather than a nice-to-have: the operator
    must be able to show who did what, from where, and when. Request bodies are
    deliberately not logged - they can contain KYC personal data and, on auth
    endpoints, credentials.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if not any(request.path.startswith(p) for p in _SKIP_PREFIXES):
            if request.path.startswith("/api/"):
                user_id = None
                user = getattr(request, "user", None)
                if user is not None and getattr(user, "is_authenticated", False):
                    user_id = str(user.pk)
                set_current_user_id(user_id)

                elapsed_ms = (time.monotonic() - getattr(request, "started_at", time.monotonic())) * 1000
                if request.method in ("POST", "PUT", "PATCH", "DELETE") or getattr(
                    settings, "AUDIT_LOG_READS", False
                ):
                    logger.info(
                        "api method=%s path=%s status=%s user=%s ip=%s ms=%.1f",
                        request.method,
                        request.path,
                        response.status_code,
                        user_id or "anonymous",
                        client_ip(request),
                        elapsed_ms,
                    )
        return response


def client_ip(request) -> str:
    """Resolve the client IP, honouring the proxy chain only when configured.

    Trusting X-Forwarded-For unconditionally lets a client spoof its own IP in
    the audit log, which defeats the point of recording it. Only trust it when
    SECURE_PROXY_SSL_HEADER is set, i.e. when we are definitely behind our own
    load balancer.

    Proxies *append* the peer they saw, so with `TRUSTED_PROXY_HOPS = n` the
    real client is the n-th entry from the right (nginx appends last). Taking
    the first entry instead would trust whatever the client sent, and taking
    the last would return the load balancer's IP for every user - collapsing
    every per-IP throttle into one shared bucket. DRF's own throttling uses
    NUM_PROXIES with the same right-to-left rule.
    """
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded and getattr(settings, "SECURE_PROXY_SSL_HEADER", None):
        hops = max(1, int(getattr(settings, "TRUSTED_PROXY_HOPS", 1) or 1))
        addrs = [a.strip() for a in forwarded.split(",") if a.strip()]
        if addrs:
            return addrs[-min(hops, len(addrs))][:64]
    real_ip = request.META.get("HTTP_X_REAL_IP")
    if real_ip and getattr(settings, "SECURE_PROXY_SSL_HEADER", None):
        return real_ip.strip()[:64]
    return (request.META.get("REMOTE_ADDR") or "")[:64]
