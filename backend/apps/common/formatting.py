"""Stable string formatting for money values crossing the API boundary.

`Decimal.normalize()` strips trailing zeros but switches to scientific notation
for small magnitudes (`1E-8`), which a client cannot safely parse as a token
amount. Formatting with `"f"` keeps plain decimal notation.
"""
from decimal import Decimal


def format_decimal(value: Decimal) -> str:
    normalized = Decimal(value).normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")
