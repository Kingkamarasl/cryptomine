"""Cookie JWT authentication for the browser SPA.

The access and refresh tokens are stored in httpOnly cookies. A conventional
Authorization header is still accepted for non-browser API clients, but browser
requests never need to read or persist a bearer token in JavaScript storage.
Cookie-authenticated unsafe requests use Django's double-submit CSRF check.
"""

from django.conf import settings
from django.middleware.csrf import CsrfViewMiddleware, get_token
from rest_framework import exceptions
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.settings import api_settings

ACCESS_TOKEN_COOKIE = "cryptomine_access"
REFRESH_TOKEN_COOKIE = "cryptomine_refresh"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


def _http_request(request):
    return getattr(request, "_request", request)


def _cookie_options():
    return {
        "domain": getattr(settings, "SESSION_COOKIE_DOMAIN", None),
        "path": "/",
        "secure": bool(getattr(settings, "SESSION_COOKIE_SECURE", False)),
        "httponly": True,
        "samesite": getattr(settings, "SESSION_COOKIE_SAMESITE", "Lax") or "Lax",
    }


def set_auth_cookies(response, access_token: str, refresh_token: str, request=None) -> None:
    """Attach the JWT pair as httpOnly cookies and mint a readable CSRF cookie."""

    if request is not None:
        get_token(_http_request(request))

    options = _cookie_options()
    access_max_age = int(api_settings.ACCESS_TOKEN_LIFETIME.total_seconds())
    refresh_max_age = int(api_settings.REFRESH_TOKEN_LIFETIME.total_seconds())
    response.set_cookie(
        ACCESS_TOKEN_COOKIE,
        access_token,
        max_age=access_max_age,
        expires=access_max_age,
        **options,
    )
    response.set_cookie(
        REFRESH_TOKEN_COOKIE,
        refresh_token,
        max_age=refresh_max_age,
        expires=refresh_max_age,
        **options,
    )


def clear_auth_cookies(response) -> None:
    options = _cookie_options()
    for name in (ACCESS_TOKEN_COOKIE, REFRESH_TOKEN_COOKIE):
        response.set_cookie(name, "", max_age=0, expires=0, **options)


class CookieJWTAuthentication(JWTAuthentication):
    """Authenticate from Authorization first, then the httpOnly access cookie."""

    def authenticate(self, request):
        header = self.get_header(request)
        raw_token = self.get_raw_token(header) if header is not None else None
        authenticated_by_cookie = False

        if raw_token is None:
            cookie_token = request.COOKIES.get(ACCESS_TOKEN_COOKIE, "")
            if cookie_token:
                raw_token = cookie_token.encode()
                authenticated_by_cookie = True

        if raw_token is None:
            return None

        if authenticated_by_cookie and request.method not in SAFE_METHODS:
            self.enforce_csrf(request)

        validated_token = self.get_validated_token(raw_token)
        return self.get_user(validated_token), validated_token

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        # Graduated account status is enforced here, not only at login:
        # SimpleJWT's default checks Django's is_active but knows nothing of
        # this platform's suspended/frozen states. PENDING users keep access
        # so onboarding (email/phone verification) still works.
        if getattr(user, "status", None) in ("suspended", "frozen"):
            raise exceptions.AuthenticationFailed("This account is not active.")
        return user

    def enforce_csrf(self, request) -> None:
        def dummy_get_response(_request):  # pragma: no cover - never called by check
            return None

        http_request = _http_request(request)
        if hasattr(http_request, "csrf_processing_done"):
            http_request.csrf_processing_done = False

        check = CsrfViewMiddleware(dummy_get_response)
        check.process_request(request)
        reason = check.process_view(request, None, (), {})
        if reason:
            raise exceptions.PermissionDenied(f"CSRF Failed: {reason}")
