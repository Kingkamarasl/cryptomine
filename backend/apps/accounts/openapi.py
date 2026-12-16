"""OpenAPI documentation for the cookie-based JWT authenticator.

drf-spectacular cannot introspect a custom authenticator. Registering the
extension here (imported from AccountsConfig.ready) documents the browser flow
without claiming the JWT is readable by JavaScript.
"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class CookieJWTScheme(OpenApiAuthenticationExtension):
    target_class = "apps.accounts.authentication.CookieJWTAuthentication"
    name = "cookieJWTAuth"
    priority = 1

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "cookie",
            "name": "cryptomine_access",
            "description": (
                "httpOnly JWT access cookie set by /api/v1/auth/login/. Unsafe requests must also send "
                "the CSRF token in X-CSRFToken. Non-browser clients may use Authorization: Bearer <token>."
            ),
        }
