"""Create/reset the local test superuser (idempotent).

Usage:
    set TEST_ADMIN_PASSWORD=<strong-password>
    python scripts/create_test_admin.py [email]

The password is read from the environment only — never hard-coded — and the
script refuses to run against production settings. It happily runs against
whatever database DJANGO_SETTINGS_MODULE points at, so only run it where a
known-credential superuser is acceptable (local dev / Docker demo stacks).
On a real VPS, use `manage.py createsuperuser` interactively instead and
enrol MFA immediately.
"""
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

if "prod" in os.environ.get("DJANGO_SETTINGS_MODULE", ""):
    raise SystemExit(
        "create_test_admin refused: production settings. "
        "Use `manage.py createsuperuser` with a strong unique password instead."
    )

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.accounts.models import UserStatus  # noqa: E402

if not settings.DEBUG:
    raise SystemExit("create_test_admin refused: DEBUG is off.")

EMAIL = sys.argv[1] if len(sys.argv) > 1 else "test.admin@example.com"
PASSWORD = os.environ.get("TEST_ADMIN_PASSWORD", "")
if not PASSWORD:
    raise SystemExit(
        "Set TEST_ADMIN_PASSWORD in the environment first, e.g.\n"
        "  $env:TEST_ADMIN_PASSWORD = 'choose-a-strong-password'\n"
        "  python scripts/create_test_admin.py"
    )


def main() -> None:
    User = get_user_model()
    user, created = User.objects.update_or_create(
        email=EMAIL,
        defaults={
            "first_name": "Test",
            "last_name": "Admin",
            "is_staff": True,
            "is_superuser": True,
            "is_active": True,
            "status": UserStatus.ACTIVE,
            "mfa_enabled": False,
            "mfa_required": False,
            "email_verified_at": timezone.now(),
        },
    )
    user.set_password(PASSWORD)
    user.save(update_fields=["password", "updated_at"])
    print(f"{'Created' if created else 'Updated'} test admin: {user.email} (superuser, MFA off)")


if __name__ == "__main__":
    main()
