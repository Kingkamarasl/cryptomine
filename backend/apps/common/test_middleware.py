"""Client IP resolution through the trusted proxy chain.

These tests pin the right-to-left selection rule that the auth throttles and
the AMLR audit trail both depend on. Getting it wrong in either direction is
a security bug: first-entry selection lets clients spoof their throttle key,
last-entry selection returns the load balancer's IP and collapses every
per-IP limit into one shared platform-wide bucket.
"""
from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.accounts.throttles import _ident
from apps.common.middleware import client_ip

# What prod.py sets: the load balancer forwards the original scheme.
PROXY = ("HTTP_X_FORWARDED_PROTO", "https")


@override_settings(SECURE_PROXY_SSL_HEADER=PROXY, TRUSTED_PROXY_HOPS=1)
class ClientIpTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_ignores_forwarded_chain_without_proxy_config(self):
        # Outside the proxy config (dev/runserver) XFF is client-controlled,
        # so the socket address is the only trustworthy value.
        request = self.factory.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6")
        with override_settings(SECURE_PROXY_SSL_HEADER=None):
            self.assertEqual(client_ip(request), "127.0.0.1")

    def test_single_hop_takes_the_last_entry(self):
        # nginx appends last: anything the client sent precedes the real IP.
        request = self.factory.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.7")
        self.assertEqual(client_ip(request), "203.0.113.7")

    @override_settings(TRUSTED_PROXY_HOPS=2)
    def test_two_hops_take_the_client_behind_the_load_balancer(self):
        # client -> TLS-terminating LB (appends) -> nginx (appends): the real
        # client sits two entries from the right.
        request = self.factory.get(
            "/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.7, 10.0.0.9"
        )
        self.assertEqual(client_ip(request), "203.0.113.7")

    @override_settings(TRUSTED_PROXY_HOPS=5)
    def test_hops_clamp_to_the_available_chain(self):
        # A short chain must not IndexError; mirrors DRF's get_ident rule.
        request = self.factory.get("/", HTTP_X_FORWARDED_FOR="203.0.113.7")
        self.assertEqual(client_ip(request), "203.0.113.7")

    def test_falls_back_to_real_ip_then_remote_addr(self):
        request = self.factory.get("/", HTTP_X_REAL_IP="203.0.113.9")
        self.assertEqual(client_ip(request), "203.0.113.9")
        self.assertEqual(client_ip(self.factory.get("/")), "127.0.0.1")

    def test_forwarded_chain_is_capped(self):
        # A hostile client can inflate XFF with thousands of entries; the
        # value recorded in audit rows stays bounded.
        chain = ", ".join(["6.6.6.6"] * 500 + ["203.0.113.7"])
        request = self.factory.get("/", HTTP_X_FORWARDED_FOR=chain)
        self.assertEqual(client_ip(request), "203.0.113.7")

    def test_throttle_ident_uses_the_resolved_client_ip(self):
        # The auth throttles must key on the same resolved address, not on
        # REMOTE_ADDR (which behind nginx is the web container for everyone).
        request = self.factory.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.7")
        self.assertEqual(_ident(request), "203.0.113.7")
