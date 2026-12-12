from decimal import Decimal

from django.test import SimpleTestCase

from apps.common.formatting import format_decimal


class FormatDecimalTests(SimpleTestCase):
    def test_strips_trailing_zeros(self):
        self.assertEqual(format_decimal(Decimal("0.250000000000000000")), "0.25")

    def test_never_uses_scientific_notation(self):
        self.assertEqual(format_decimal(Decimal("0.00000001")), "0.00000001")
        self.assertEqual(format_decimal(Decimal("0E-18")), "0")

    def test_negative_amounts_keep_their_sign(self):
        self.assertEqual(format_decimal(Decimal("-1.5000")), "-1.5")
