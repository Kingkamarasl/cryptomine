import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from .mfa import begin_enrolment, confirm_enrolment, verify_login_factor, verify_totp

User = get_user_model()
PASSWORD = "Test-password-2026!"


class MfaTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="mfa@example.com", password=PASSWORD)

    def current_code(self, secret: str) -> str:
        import base64

        padded = secret + ("=" * ((8 - len(secret) % 8) % 8))
        raw = base64.b32decode(padded.upper())
        return TOTP(raw, 6, hashes.SHA1(), 30).generate(time.time()).decode("ascii")

    def test_enrolment_confirmed_and_recovery_codes_generated(self):
        device, secret, uri = begin_enrolment(self.user)
        code = self.current_code(secret)
        recovery = confirm_enrolment(self.user, str(device.pk), code)

        self.user.refresh_from_db()
        device.refresh_from_db()
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertTrue(self.user.mfa_enabled)
        self.assertTrue(self.user.mfa_required)
        self.assertEqual(len(recovery), 10)
        self.assertIsNotNone(device.confirmed_at)

    def test_wrong_totp_rejected(self):
        device, secret, _uri = begin_enrolment(self.user)
        self.assertFalse(verify_totp(secret, "000000"))
        self.assertIsNone(device.confirmed_at)

    def test_login_requires_and_accepts_mfa(self):
        device, secret, _uri = begin_enrolment(self.user)
        confirm_enrolment(self.user, str(device.pk), self.current_code(secret))

        challenge = self.client.post("/api/v1/auth/login/", {
            "email": "mfa@example.com",
            "password": PASSWORD,
        }, format="json")
        self.assertEqual(challenge.status_code, 200)
        self.assertTrue(challenge.data["mfa_required"])
        self.assertNotIn("access", challenge.data)

        code = self.current_code(secret)
        complete = self.client.post("/api/v1/auth/login/", {
            "email": "mfa@example.com",
            "password": PASSWORD,
            "mfa_code": code,
        }, format="json")
        self.assertEqual(complete.status_code, 200, complete.content)
        self.assertNotIn("access", complete.data)
        self.assertNotIn("refresh", complete.data)
        self.assertIn("cryptomine_access", complete.cookies)
        self.assertIn("cryptomine_refresh", complete.cookies)
        self.assertTrue(complete.cookies["cryptomine_access"]["httponly"])
        self.assertEqual(self.client.get("/api/v1/auth/me/").status_code, 200)

    def test_recovery_code_consumed_once(self):
        device, secret, _uri = begin_enrolment(self.user)
        recovery = confirm_enrolment(self.user, str(device.pk), self.current_code(secret))
        self.assertTrue(verify_login_factor(self.user, recovery[0]))
        self.assertFalse(verify_login_factor(self.user, recovery[0]))
