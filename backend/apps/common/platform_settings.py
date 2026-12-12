"""Runtime platform settings: DB-backed values managed from /cpanel.

`PlatformSetting` rows (apps.backoffice) are the operator control surface.
This module is the read path used by business code, so a value changed in
the control panel takes effect without a redeploy. Reads are cached for 60s
and explicitly invalidated by the backoffice settings endpoints on change;
a missing/unparseable row falls back to the server-env default passed in.
"""

from django.conf import settings
from django.core.cache import cache

_CACHE_PREFIX = "platform-setting:"


def get_platform_setting(key: str, default=None):
    """Typed value of an active PlatformSetting, or `default` when unset."""
    cache_key = f"{_CACHE_PREFIX}{key}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached[1]

    value = default
    try:
        from apps.backoffice.models import PlatformSetting

        row = PlatformSetting.objects.filter(key=key, is_active=True).first()
        if row is not None:
            value = row.typed_value()
    except Exception:  # noqa: BLE001 - DB may not exist yet during migrations/boot checks
        value = default

    cache.set(cache_key, (True, value), 60)
    return value


def invalidate_platform_setting(key: str) -> None:
    cache.delete(f"{_CACHE_PREFIX}{key}")


def maintenance_mode_enabled() -> bool:
    return bool(get_platform_setting("maintenance_mode", False))


def registration_enabled() -> bool:
    return bool(get_platform_setting("registration_enabled", True))


def travel_rule_threshold_eur() -> int:
    """Runtime travel-rule threshold (EUR), falling back to server settings."""
    raw = get_platform_setting("travel_rule_threshold_eur", None)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return int(settings.COMPLIANCE.get("TRAVEL_RULE_THRESHOLD_EUR", 1000))
