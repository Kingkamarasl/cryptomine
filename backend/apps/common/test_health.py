from django.test import TestCase, override_settings


class HealthAndMetricsTests(TestCase):
    def test_healthz_is_live_without_external_dependencies(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_readyz_reports_database_and_deep_cache(self):
        response = self.client.get("/readyz?deep=1")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ready")
        self.assertTrue(payload["checks"]["database"])
        self.assertTrue(payload["checks"]["cache"])

    @override_settings(METRICS_TOKEN="test-metrics-token", DEBUG=False)
    def test_metrics_requires_token_in_production_mode(self):
        denied = self.client.get("/metrics")
        self.assertEqual(denied.status_code, 403)

        allowed = self.client.get("/metrics", HTTP_AUTHORIZATION="Bearer test-metrics-token")
        self.assertEqual(allowed.status_code, 200)
        self.assertIn("cryptomine_database_up 1", allowed.content.decode())
        self.assertIn("cryptomine_users_total", allowed.content.decode())

    @override_settings(METRICS_TOKEN="test-metrics-token", DEBUG=False)
    def test_metrics_accepts_header_token(self):
        response = self.client.get("/metrics", HTTP_X_METRICS_TOKEN="test-metrics-token")
        self.assertEqual(response.status_code, 200)
