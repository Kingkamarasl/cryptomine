"""Tests for the low-level Fystack client: signing, retries and audit."""
from __future__ import annotations

import json
from unittest.mock import patch

from django.test import TestCase

from apps.wallets.fystack import FystackAPIError, FystackClient, build_signature
from apps.wallets.models import CustodyApiCall


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}
        self.text = json.dumps(self._payload)

    def json(self):
        return self._payload


class FakeHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method, url, headers, content, timeout):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "content": content, "timeout": timeout}
        )
        return self.responses.pop(0)


def make_client(http, *, retries: int = 0) -> FystackClient:
    return FystackClient(
        base_url="http://fystack.test/api/v1",
        api_key="test-key",
        api_secret="test-secret",
        max_retries=retries,
        http=http,
    )

class SignatureTests(TestCase):
    def test_known_vector(self):
        """Pins the canonical form: method&path&timestamp&body, hex HMAC, base64."""
        signature = build_signature("test-secret", "GET", "/api/v1/wallets", "1667836889")
        self.assertEqual(
            signature,
            "YjBlNDc0Njc0ZGM3NmNkODFkYzBjZjU5NTU3NTFiOTdjMjNmODUwYjYwMjgyYjE1OGU4NDU0NjBiYzZkMzRiOQ==",
        )

    def test_query_string_is_not_signed(self):
        """Fystack signs the decoded pathname only; the query is transport data."""
        http = FakeHTTP([FakeResponse(payload={"success": True, "data": {"address": "0xabc"}})])
        client = make_client(http)
        client.get_deposit_address("wallet-1", "asset-1", "evm")

        call = http.calls[0]
        timestamp = call["headers"]["ACCESS-TIMESTAMP"]
        expected = build_signature("test-secret", "GET", "/api/v1/wallets/wallet-1/deposit-address", timestamp)
        self.assertEqual(call["headers"]["ACCESS-SIGN"], expected)
        self.assertIn("?asset_id=asset-1&address_type=evm", call["url"])


class RequestTests(TestCase):
    def test_signs_exactly_the_body_it_sends_and_audits(self):
        http = FakeHTTP(
            [FakeResponse(payload={"success": True, "message": "success", "data": {"wallet_id": "w-1", "status": "success"}})]
        )
        client = make_client(http)
        result = client.create_wallet(name="Test wallet")

        self.assertEqual(result, {"wallet_id": "w-1", "status": "success"})
        call = http.calls[0]
        body = call["content"].decode()
        timestamp = call["headers"]["ACCESS-TIMESTAMP"]
        expected = build_signature("test-secret", "POST", "/api/v1/wallets", timestamp, body)
        self.assertEqual(call["headers"]["ACCESS-SIGN"], expected)
        self.assertIn('"name":"Test wallet"', body)
        self.assertIn('"wallet_type":"standard"', body)
        self.assertEqual(call["url"], "http://fystack.test/api/v1/wallets")
        self.assertEqual(json.loads(body)["name"], "Test wallet")

        audit = CustodyApiCall.objects.get()
        self.assertTrue(audit.succeeded)
        self.assertEqual(audit.status_code, 200)
        self.assertEqual(audit.endpoint, "/api/v1/wallets")

    def test_retries_transient_failures_with_the_same_body(self):
        http = FakeHTTP(
            [
                FakeResponse(status_code=503, payload={"message": "unavailable"}),
                FakeResponse(payload={"success": True, "data": {"wallet_id": "w-2", "status": "success"}}),
            ]
        )
        client = make_client(http, retries=1)
        with patch("apps.wallets.fystack.time.sleep"):
            result = client.create_wallet(name="Retry me")

        self.assertEqual(result["wallet_id"], "w-2")
        self.assertEqual(len(http.calls), 2)
        self.assertEqual(http.calls[0]["content"], http.calls[1]["content"])

    def test_client_errors_raise_with_provider_detail(self):
        http = FakeHTTP([FakeResponse(status_code=422, payload={"message": "invalid asset"})])
        client = make_client(http)

        with self.assertRaises(FystackAPIError) as caught:
            client.create_wallet(name="Bad")

        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.payload["message"], "invalid asset")

    def test_unwraps_success_envelope(self):
        http = FakeHTTP([FakeResponse(payload={"success": True, "data": [{"symbol": "BTC"}]})])
        client = make_client(http)
        self.assertEqual(client.get_wallet_balances("w-1"), [{"symbol": "BTC"}])
