"""Environment lookup regression tests.

Docker env_file passes variables as written in `.env` (uppercase by
convention) into a case-sensitive Linux os.environ. Mixed-case lookups such
as `Fystack_API_KEY` must still resolve - the prod stack otherwise refuses
to boot claiming secrets are missing when they are set.
"""

import os
from unittest import mock

from django.test import SimpleTestCase

from config.env import env, env_bool, env_list


class EnvLookupTests(SimpleTestCase):
    def test_mixed_case_lookup_falls_back_to_uppercase_env_var(self):
        with mock.patch.dict(os.environ, {"Fystack_API_KEY": "test-key-123"}, clear=False):
            self.assertEqual(env("Fystack_API_KEY"), "test-key-123")

    def test_uppercase_lookup_still_works(self):
        with mock.patch.dict(os.environ, {"FIELD_ENCRYPTION_KEY": "test-fernet"}, clear=False):
            self.assertEqual(env("FIELD_ENCRYPTION_KEY"), "test-fernet")

    def test_default_applies_when_neither_case_is_set(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            # .env defines FYSTACK_API_KEY (blank), so use a name defined nowhere.
            self.assertEqual(env("Fystack_API_KEY_NEVER_SET_XYZ", default="fallback"), "fallback")

    def test_env_bool_default_preserved(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(env_bool("SECURE_SSL_REDIRECT", True))
            self.assertFalse(env_bool("SECURE_SSL_REDIRECT", False))

    def test_env_list_parses(self):
        with mock.patch.dict(os.environ, {"CORS_ORIGINS": "https://a.example, https://b.example"}, clear=False):
            self.assertEqual(env_list("CORS_ORIGINS"), ["https://a.example", "https://b.example"])
