"""Global country support: canonical ISO list, validator, and /meta/ payload."""

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.common.countries import COUNTRIES, SANCTIONED_COUNTRY_CODES
from apps.common.validators import validate_iso_country


class CountryValidatorTests(TestCase):
    def test_accepts_countries_worldwide(self):
        for code in ("IE", "GB", "US", "JP", "AE", "NG", "BR", "IN", "AU", "ZA"):
            validate_iso_country(code)  # must not raise

    def test_accepts_lowercase_and_whitespace(self):
        validate_iso_country("jp")
        validate_iso_country(" NG ")

    def test_rejects_invented_or_malformed_codes(self):
        for code in ("XX", "ZZ", "USA", "1A", "", "U"):
            with self.assertRaises(ValidationError, msg=code):
                validate_iso_country(code)


class MetaCountriesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_meta_publishes_the_global_country_list(self):
        response = self.client.get("/api/v1/meta/")
        self.assertEqual(response.status_code, 200, response.content)
        countries = response.json()["countries"]
        self.assertGreaterEqual(len(countries), 240)
        by_code = {entry["code"]: entry["name"] for entry in countries}
        self.assertEqual(by_code["US"], "United States")
        self.assertIn("JP", by_code)
        self.assertIn("NG", by_code)
        # Every published entry is a well-formed code/name pair.
        for entry in countries:
            self.assertEqual(len(entry["code"]), 2)
            self.assertTrue(entry["name"])

    def test_meta_restricted_countries_come_from_settings(self):
        # The view is cache_page(60)-decorated; clear so the override applies.
        cache.clear()
        from django.conf import settings

        compliance = {**settings.COMPLIANCE, "RESTRICTED_COUNTRIES": ["KP", "IR"]}
        with override_settings(COMPLIANCE=compliance):
            response = self.client.get("/api/v1/meta/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["compliance"]["restricted_countries"], ["KP", "IR"])

    def test_dataset_includes_sanctioned_codes(self):
        # Sanctioned codes remain valid ISO codes (they are restricted by
        # policy at registration, not by pretending they do not exist).
        codes = {entry["code"] for entry in COUNTRIES}
        self.assertTrue(SANCTIONED_COUNTRY_CODES.issubset(codes))
