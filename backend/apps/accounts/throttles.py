"""Rate limits for authentication endpoints.

These are tighter than the global defaults on purpose. Two abuse patterns are
cheap for an attacker and expensive for us:

* **Credential stuffing** against the login endpoint.
* **SMS pumping** against the phone-verification endpoint. Every code sent costs
  real money, and providers bill for traffic to premium-rate numbers.

Each endpoint is protected by *two* throttle classes - one keyed on IP and one
keyed on the target identity - because a single combined key would let an
attacker rotate targets from one IP, or rotate IPs against one target. DRF
requires all throttles to allow the request, so both ceilings apply.

`get_cache_key` must return a hashable string or None; returning a list of keys
would raise inside the cache backend.

Login failures are answered identically whether or not the account exists, so
the throttle is the only signal an attacker gets - which is why it must exist.
"""
from rest_framework.throttling import ScopedRateThrottle

from apps.common.middleware import client_ip


def _ident(request) -> str:
    # REMOTE_ADDR is the web container's IP behind nginx, which would put every
    # user in one shared throttle bucket (platform-wide lockout after 10
    # logins). client_ip() resolves the real client through the proxy chain.
    return client_ip(request) or "unknown"


def _user_ident(request) -> str:
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return str(user.pk)
    return "anon"


class LoginIpThrottle(ScopedRateThrottle):
    """Ceiling on login attempts from one IP, across all target accounts."""

    scope = "auth_login"

    def get_cache_key(self, request, view):
        return f"throttle_login_ip_{_ident(request)}"


class LoginEmailThrottle(ScopedRateThrottle):
    """Ceiling on attempts against one account, across all source IPs."""

    scope = "auth_login"

    def get_cache_key(self, request, view):
        email = str(request.data.get("email") or "").strip().lower()
        return f"throttle_login_email_{email}" if email else None


class RegisterIpThrottle(ScopedRateThrottle):
    scope = "auth_register"

    def get_cache_key(self, request, view):
        return f"throttle_register_ip_{_ident(request)}"


class TokenSendUserThrottle(ScopedRateThrottle):
    """Sending an email or SMS code, per account."""

    scope = "auth_token_send"

    def get_cache_key(self, request, view):
        return f"throttle_send_user_{_user_ident(request)}"


class TokenSendIpThrottle(ScopedRateThrottle):
    """Sending an email or SMS code, per IP. This is the SMS-pumping ceiling."""

    scope = "auth_token_send"

    def get_cache_key(self, request, view):
        return f"throttle_send_ip_{_ident(request)}"


class TokenVerifyUserThrottle(ScopedRateThrottle):
    """Submitting a code, per account.

    A 6-digit code is brute-forceable without a ceiling, so this is deliberately
    far tighter than the send limit.
    """

    scope = "auth_token_verify"

    def get_cache_key(self, request, view):
        return f"throttle_verify_user_{_user_ident(request)}"


class TokenVerifyIpThrottle(ScopedRateThrottle):
    scope = "auth_token_verify"

    def get_cache_key(self, request, view):
        return f"throttle_verify_ip_{_ident(request)}"


class KycUploadThrottle(ScopedRateThrottle):
    """Identity-document uploads, per account.

    Bounded because each upload writes to object storage and is retained for
    years under AMLR, so unlimited uploads are both a storage and a data-
    minimisation problem.
    """

    scope = "kyc_upload"

    def get_cache_key(self, request, view):
        return f"throttle_kyc_upload_{_user_ident(request)}"
