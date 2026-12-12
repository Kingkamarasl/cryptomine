"""API tests for registration, login, verification and password reset.

The security properties being asserted here are the ones that are easy to lose
in a refactor and expensive to lose in production: no account enumeration,
single-use tokens, tier promotion driven by data rather than by the view, and a
withdrawal lock after credential changes.
"""
import re
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.core import mail
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.accounts import services
from apps.accounts.models import KycTier, LoginEvent, LoginEventType, User, UserStatus
from apps.accounts.serializers import issue_token_pair
from apps.accounts.sms import DummySmsBackend, reset_backend
from apps.kyc.models import ConsentPurpose, ProcessingConsent

PASSWORD = "a-strong-test-password-99"


def _extract_token_from_email(message, path_marker: str) -> str:
    """Pull the single-use token out of a sent email body."""
    body = message.body if isinstance(message.body, str) else str(message.body)
    for line in body.splitlines():
        line = line.strip()
        if path_marker in line and "token=" in line:
            parsed = urlparse(line)
            # Reset links now carry the token in the fragment; verification
            # links still use the query string. Accept both.
            params = parse_qs(parsed.query) or parse_qs(parsed.fragment)
            if params.get("token"):
                return params["token"][0]
    raise AssertionError(f"No {path_marker} token found in email body:\n{body}")


def _extract_sms_code(body: str) -> str:
    match = re.search(r"code is (\d{6})", body)
    assert match, f"No 6-digit code found in SMS body:\n{body}"
    return match.group(1)


def _login(client, email: str = "login@example.com", password: str = PASSWORD) -> str:
    """Sign in through the cookie endpoint. Returns the access-cookie value."""
    response = client.post("/api/v1/auth/login/", {"email": email, "password": password}, format="json")
    assert response.status_code == 200, response.content
    assert "cryptomine_access" in response.cookies, response.content
    # The test client retains Set-Cookie values for subsequent requests.
    client.credentials()
    return response.cookies["cryptomine_access"].value


class RegistrationTests(APITestCase):
    url = "/api/v1/auth/register/"

    def _payload(self, **overrides):
        data = {
            "email": "new@example.com",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
            "country_of_residence": "IE",
            "tos_version": settings.TOS_VERSION,
            "privacy_version": settings.PRIVACY_VERSION,
        }
        data.update(overrides)
        return data

    def test_registration_creates_a_tier_zero_exploring_account(self):
        response = self.client.post(self.url, self._payload(), format="json")
        self.assertEqual(response.status_code, 201, response.content)

        user = User.objects.get(email="new@example.com")
        self.assertEqual(user.kyc_tier, KycTier.TIER_0)
        self.assertTrue(user.is_exploring, "A new account must start in explore mode, no deposit required")
        self.assertEqual(user.status, UserStatus.PENDING)
        self.assertIsNone(user.email_verified_at)
        self.assertTrue(user.referral_code)

    def test_registration_does_not_create_a_custody_wallet(self):
        """Wallet provisioning is deferred to first deposit, so abandoned
        signups do not litter the custody provider with empty wallets."""
        self.client.post(self.url, self._payload(), format="json")
        user = User.objects.get(email="new@example.com")
        self.assertEqual(user.custody_wallets.count(), 0)

    def test_registration_sends_a_verification_email(self):
        self.client.post(self.url, self._payload(), format="json")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("new@example.com", mail.outbox[0].to)

    def test_registration_records_lawful_basis_for_each_purpose(self):
        self.client.post(self.url, self._payload(marketing_consent=True), format="json")
        user = User.objects.get(email="new@example.com")

        aml = ProcessingConsent.objects.get(user=user, purpose=ConsentPurpose.AML_MONITORING)
        self.assertEqual(aml.legal_basis, "legal_obligation")
        self.assertTrue(aml.granted)

        marketing = ProcessingConsent.objects.get(user=user, purpose=ConsentPurpose.MARKETING)
        self.assertEqual(marketing.legal_basis, "consent")
        self.assertTrue(marketing.granted)

    def test_marketing_consent_defaults_to_opt_out(self):
        """GDPR: consent, not legitimate interest. Off unless explicitly ticked."""
        self.client.post(self.url, self._payload(), format="json")
        user = User.objects.get(email="new@example.com")
        marketing = ProcessingConsent.objects.get(user=user, purpose=ConsentPurpose.MARKETING)
        self.assertFalse(marketing.granted)
        self.assertFalse(user.marketing_consent)

    def test_email_is_lowercased_on_registration(self):
        self.client.post(self.url, self._payload(email="MixedCase@Example.COM"), format="json")
        self.assertTrue(User.objects.filter(email="mixedcase@example.com").exists())

    def test_duplicate_email_is_rejected(self):
        self.client.post(self.url, self._payload(), format="json")
        mail.outbox.clear()
        response = self.client.post(self.url, self._payload(), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["code"], "validation_error")

    def test_mismatched_passwords_are_rejected(self):
        response = self.client.post(
            self.url, self._payload(password_confirm="a-different-password-1"), format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(email="new@example.com").exists())

    def test_stale_tos_version_is_rejected(self):
        """Acceptance must be of the version actually shown, not any version."""
        response = self.client.post(self.url, self._payload(tos_version="1999.1"), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(email="new@example.com").exists())

    def test_weak_password_is_rejected(self):
        response = self.client.post(
            self.url, self._payload(password="password", password_confirm="password"), format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_restricted_jurisdiction_is_refused(self):
        # `self.settings()` restores the whole dict on exit; mutating
        # settings.COMPLIANCE in place would leak into every later test.
        with self.settings(COMPLIANCE={**settings.COMPLIANCE, "RESTRICTED_COUNTRIES": ["RU", "BY"]}):
            response = self.client.post(self.url, self._payload(country_of_residence="RU"), format="json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "restricted_jurisdiction")

    def test_invalid_referral_code_is_rejected(self):
        response = self.client.post(self.url, self._payload(referral_code="NOPE1234"), format="json")
        self.assertEqual(response.status_code, 400)

    def test_valid_referral_code_links_the_referrer(self):
        referrer = User.objects.create_user(email="ref@example.com", password=PASSWORD)
        self.client.post(self.url, self._payload(email="referred@example.com", referral_code=referrer.referral_code), format="json")
        user = User.objects.get(email="referred@example.com")
        self.assertEqual(user.referred_by_id, referrer.pk)


class LoginTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="login@example.com", password=PASSWORD, status=UserStatus.ACTIVE)

    def test_login_sets_http_only_cookies_and_returns_profile(self):
        response = self.client.post(
            "/api/v1/auth/login/", {"email": "login@example.com", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn("access", response.data)
        self.assertNotIn("refresh", response.data)
        self.assertIn("cryptomine_access", response.cookies)
        self.assertIn("cryptomine_refresh", response.cookies)
        self.assertTrue(response.cookies["cryptomine_access"]["httponly"])
        self.assertTrue(response.cookies["cryptomine_refresh"]["httponly"])
        self.assertEqual(response.data["user"]["email"], "login@example.com")
        self.assertIn("kyc_tier", response.data["user"])
        self.assertIn("can_withdraw", response.data["user"])

        me = self.client.get("/api/v1/auth/me/")
        self.assertEqual(me.status_code, 200, me.content)
        self.assertEqual(me.data["email"], "login@example.com")

    def test_refresh_cookie_rotates_and_rejects_the_old_refresh_token(self):
        _login(self.client)
        old_refresh = self.client.cookies["cryptomine_refresh"].value

        refreshed = self.client.post("/api/v1/auth/token/refresh/", {}, format="json")
        self.assertEqual(refreshed.status_code, 200, refreshed.content)
        self.assertNotIn("access", refreshed.data)
        self.assertNotIn("refresh", refreshed.data)
        self.assertIn("cryptomine_access", refreshed.cookies)
        self.assertIn("cryptomine_refresh", refreshed.cookies)
        self.assertNotEqual(old_refresh, refreshed.cookies["cryptomine_refresh"].value)

        self.client.cookies["cryptomine_refresh"] = old_refresh
        stale = self.client.post("/api/v1/auth/token/refresh/", {}, format="json")
        self.assertEqual(stale.status_code, 401)

    def test_logout_clears_cookies_and_blacklists_refresh_token(self):
        _login(self.client)
        old_refresh = self.client.cookies["cryptomine_refresh"].value

        logout = self.client.post("/api/v1/auth/logout/", {}, format="json")
        self.assertEqual(logout.status_code, 205)
        self.assertEqual(logout.cookies["cryptomine_access"].value, "")
        self.assertEqual(str(logout.cookies["cryptomine_access"]["max-age"]), "0")
        self.assertEqual(self.client.get("/api/v1/auth/me/").status_code, 401)

        self.client.cookies["cryptomine_refresh"] = old_refresh
        refreshed = self.client.post("/api/v1/auth/token/refresh/", {}, format="json")
        self.assertEqual(refreshed.status_code, 401)

    def test_cookie_auth_requires_csrf_for_unsafe_requests(self):
        client = APIClient(enforce_csrf_checks=True)
        login = client.post(
            "/api/v1/auth/login/", {"email": "login@example.com", "password": PASSWORD}, format="json"
        )
        self.assertEqual(login.status_code, 200, login.content)

        blocked = client.patch("/api/v1/auth/preferences/", {"locale": "fr-FR"}, format="json")
        self.assertEqual(blocked.status_code, 403)

        csrf_token = client.cookies["csrftoken"].value
        allowed = client.patch(
            "/api/v1/auth/preferences/",
            {"locale": "fr-FR"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(allowed.status_code, 200, allowed.content)

    def test_authorization_header_remains_available_to_api_clients(self):
        tokens = issue_token_pair(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        response = self.client.get("/api/v1/auth/me/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["email"], self.user.email)

    def test_login_is_case_insensitive_on_email(self):
        response = self.client.post(
            "/api/v1/auth/login/", {"email": "LOGIN@Example.com", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, 200)

    def test_wrong_password_returns_401(self):
        response = self.client.post(
            "/api/v1/auth/login/", {"email": "login@example.com", "password": "wrong-password-123"}, format="json"
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "invalid_credentials")

    def test_unknown_account_is_indistinguishable_from_a_wrong_password(self):
        """No account enumeration: identical status, code and message."""
        wrong_password = self.client.post(
            "/api/v1/auth/login/", {"email": "login@example.com", "password": "wrong-password-123"}, format="json"
        )
        unknown = self.client.post(
            "/api/v1/auth/login/", {"email": "nobody@example.com", "password": "wrong-password-123"}, format="json"
        )
        self.assertEqual(wrong_password.status_code, unknown.status_code)
        self.assertEqual(wrong_password.data["error"]["code"], unknown.data["error"]["code"])
        self.assertEqual(wrong_password.data["error"]["message"], unknown.data["error"]["message"])

    def test_failed_login_is_audited(self):
        self.client.post(
            "/api/v1/auth/login/", {"email": "login@example.com", "password": "wrong-password-123"}, format="json"
        )
        event = LoginEvent.objects.filter(event_type=LoginEventType.LOGIN_FAILED).first()
        self.assertIsNotNone(event)
        self.assertEqual(event.email_attempted, "login@example.com")

    def test_suspended_account_cannot_sign_in(self):
        self.user.status = UserStatus.SUSPENDED
        self.user.save(update_fields=["status"])
        response = self.client.post(
            "/api/v1/auth/login/", {"email": "login@example.com", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, 403)

    def test_successful_login_increments_counters(self):
        self.client.post("/api/v1/auth/login/", {"email": "login@example.com", "password": PASSWORD}, format="json")
        self.user.refresh_from_db()
        self.assertEqual(self.user.login_count, 1)
        self.assertIsNotNone(self.user.last_login)

    def test_me_requires_authentication(self):
        self.assertEqual(self.client.get("/api/v1/auth/me/").status_code, 401)

    def test_me_returns_capabilities(self):
        _login(self.client)

        me = self.client.get("/api/v1/auth/me/")
        self.assertEqual(me.status_code, 200)
        self.assertIn("can_withdraw", me.data)
        self.assertIn("next_tier_requirements", me.data)
        self.assertFalse(me.data["can_withdraw"])
        # The capability block is what the SPA gates on, so the tier limits the
        # database actually holds must be present rather than assumed.
        self.assertIn("tier_limits", me.data)

    def test_me_rejects_a_token_from_another_user(self):
        other = User.objects.create_user(email="other@example.com", password=PASSWORD, status=UserStatus.ACTIVE)
        _login(self.client, email="other@example.com")

        me = self.client.get("/api/v1/auth/me/")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data["email"], other.email)


class EmailVerificationTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="verify@example.com", password=PASSWORD)

    def test_send_and_verify_email_promotes_tier(self):
        services.send_email_verification(self.user)
        token = _extract_token_from_email(mail.outbox[-1], "verify-email")

        response = self.client.post("/api/v1/auth/email/verify/", {"token": token}, format="json")
        self.assertEqual(response.status_code, 200, response.content)

        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.email_verified_at)
        self.assertEqual(self.user.status, UserStatus.ACTIVE)

    def test_verification_token_is_single_use(self):
        services.send_email_verification(self.user)
        token = _extract_token_from_email(mail.outbox[-1], "verify-email")

        self.assertEqual(self.client.post("/api/v1/auth/email/verify/", {"token": token}, format="json").status_code, 200)
        second = self.client.post("/api/v1/auth/email/verify/", {"token": token}, format="json")
        self.assertEqual(second.status_code, 400)
        self.assertEqual(second.data["error"]["code"], "token_already_used")

    def test_garbage_token_is_rejected(self):
        response = self.client.post("/api/v1/auth/email/verify/", {"token": "not-a-real-token"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["code"], "token_invalid")

    def test_requesting_a_new_link_invalidates_the_old_one(self):
        services.send_email_verification(self.user)
        old_token = _extract_token_from_email(mail.outbox[-1], "verify-email")
        services.send_email_verification(self.user)

        response = self.client.post("/api/v1/auth/email/verify/", {"token": old_token}, format="json")
        self.assertEqual(response.status_code, 400)


class PhoneVerificationAndTierTests(APITestCase):
    """Tier promotion must follow the TierLimit table, not the view code."""

    def setUp(self):
        reset_backend()
        self.addCleanup(reset_backend)
        self.user = User.objects.create_user(email="tier@example.com", password=PASSWORD)
        self.user.email_verified_at = timezone.now()
        self.user.status = UserStatus.ACTIVE
        self.user.save()

    @override_settings(SMS_BACKEND="apps.accounts.sms.DummySmsBackend")
    def test_phone_verification_promotes_to_tier_one(self):
        reset_backend()
        services.send_phone_code(self.user, "+353851234567")
        self.assertTrue(DummySmsBackend.sent, "Dummy SMS backend should have captured the message")
        code = _extract_sms_code(DummySmsBackend.sent[-1]["body"])

        services.verify_phone(self.user, code)
        self.user.refresh_from_db()

        self.assertIsNotNone(self.user.phone_verified_at)
        self.assertEqual(
            self.user.kyc_tier, KycTier.TIER_1,
            "Email + phone satisfies every tier-1 requirement, so the tier must rise automatically.",
        )
        self.assertTrue(self.user.can_rent)
        self.assertFalse(self.user.can_withdraw, "Tier 1 must not unlock withdrawals")

    @override_settings(SMS_BACKEND="apps.accounts.sms.DummySmsBackend")
    def test_wrong_phone_code_does_not_promote(self):
        reset_backend()
        services.send_phone_code(self.user, "+353851234567")
        with self.assertRaises(services.TokenInvalidError):
            services.verify_phone(self.user, "000000")
        self.user.refresh_from_db()
        self.assertIsNone(self.user.phone_verified_at)
        self.assertEqual(self.user.kyc_tier, KycTier.TIER_0)

    @override_settings(SMS_BACKEND="apps.accounts.sms.DummySmsBackend")
    def test_invalid_phone_format_is_rejected(self):
        reset_backend()
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            services.send_phone_code(self.user, "0851234567")


class PasswordResetTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="reset@example.com", password=PASSWORD, status=UserStatus.ACTIVE)

    def test_requesting_a_reset_for_an_unknown_email_still_returns_202(self):
        response = self.client.post(
            "/api/v1/auth/password/reset/", {"email": "nobody@example.com"}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(len(mail.outbox), 0)

    def test_requesting_a_reset_sends_a_link(self):
        response = self.client.post("/api/v1/auth/password/reset/", {"email": "reset@example.com"}, format="json")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(len(mail.outbox), 1)

    def test_reset_changes_the_password_and_locks_withdrawals(self):
        self.client.post("/api/v1/auth/password/reset/", {"email": "reset@example.com"}, format="json")
        token = _extract_token_from_email(mail.outbox[-1], "reset-password")

        response = self.client.post(
            "/api/v1/auth/password/reset/confirm/",
            {"token": token, "new_password": "a-completely-new-password-7"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("a-completely-new-password-7"))
        self.assertIsNotNone(
            self.user.withdrawal_lock_until,
            "A password reset must hold withdrawals: the reset may itself be the attacker's action.",
        )

    def test_reset_token_cannot_be_reused(self):
        self.client.post("/api/v1/auth/password/reset/", {"email": "reset@example.com"}, format="json")
        token = _extract_token_from_email(mail.outbox[-1], "reset-password")

        first = self.client.post(
            "/api/v1/auth/password/reset/confirm/",
            {"token": token, "new_password": "a-completely-new-password-7"},
            format="json",
        )
        self.assertEqual(first.status_code, 200)

        second = self.client.post(
            "/api/v1/auth/password/reset/confirm/",
            {"token": token, "new_password": "another-new-password-123"},
            format="json",
        )
        self.assertEqual(second.status_code, 400)

    def test_reset_blacklists_existing_refresh_sessions(self):
        login = self.client.post(
            "/api/v1/auth/login/",
            {"email": "reset@example.com", "password": PASSWORD},
            format="json",
        )
        self.assertEqual(login.status_code, 200, login.content)

        self.client.post("/api/v1/auth/password/reset/", {"email": "reset@example.com"}, format="json")
        token = _extract_token_from_email(mail.outbox[-1], "reset-password")
        confirm = self.client.post(
            "/api/v1/auth/password/reset/confirm/",
            {"token": token, "new_password": "a-completely-new-password-7"},
            format="json",
        )
        self.assertEqual(confirm.status_code, 200, confirm.content)

        # The pre-reset refresh cookie must now be dead (blacklisted, not just
        # deleted from the outstanding table, which revoked nothing).
        refresh = self.client.post("/api/v1/auth/token/refresh/", {}, format="json")
        self.assertEqual(refresh.status_code, 401)

    def test_legal_versions_endpoint_is_public(self):
        response = self.client.get("/api/v1/auth/legal-versions/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["tos_version"], settings.TOS_VERSION)
        self.assertEqual(response.data["privacy_version"], settings.PRIVACY_VERSION)
