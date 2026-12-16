"""Mail sending with control-panel overrides.

The effective backend and sender can be changed in /cpanel (PlatformSetting
keys `email.backend` / `email.from_address`) without a redeploy; blank values
fall back to the server-env Django settings. Credentials (SMTP host/user/
password, provider keys) deliberately stay in server env/KMS - they are
never typed into or stored by the control panel.
"""

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.mail import get_connection as _django_get_connection

from .platform_settings import get_platform_setting

BACKEND_ALIASES = {
    "console": "django.core.mail.backends.console.EmailBackend",
    "smtp": "django.core.mail.backends.smtp.EmailBackend",
    "locmem": "django.core.mail.backends.locmem.EmailBackend",
    "dummy": "django.core.mail.backends.dummy.EmailBackend",
    "filebased": "django.core.mail.backends.filebased.EmailBackend",
}


def email_backend_override() -> str:
    return str(get_platform_setting("email.backend", "") or "").strip()


def effective_email_backend() -> str:
    override = email_backend_override()
    if override in BACKEND_ALIASES:
        return BACKEND_ALIASES[override]
    if override:  # full dotted path
        return override
    return settings.EMAIL_BACKEND


def _provider_config():
    try:
        from apps.backoffice.models import ProviderConfig

        return ProviderConfig.get_solo()
    except Exception:  # noqa: BLE001 - table may not exist during migrations/boot
        return None


def effective_from_email() -> str:
    cfg = _provider_config()
    if cfg is not None and cfg.email_from_address.strip():
        return cfg.email_from_address.strip()
    override = str(get_platform_setting("email.from_address", "") or "").strip()
    return override or settings.DEFAULT_FROM_EMAIL


def get_connection():
    backend = effective_email_backend()
    if backend == "django.core.mail.backends.smtp.EmailBackend":
        cfg = _provider_config()
        if cfg is not None and cfg.smtp_host.strip():
            return _django_get_connection(
                backend=backend,
                host=cfg.smtp_host.strip(),
                port=cfg.smtp_port,
                username=cfg.smtp_username or None,
                password=cfg.smtp_password or None,
                use_tls=cfg.smtp_use_tls,
                use_ssl=cfg.smtp_use_ssl,
                timeout=10,
                fail_silently=False,
            )
    return _django_get_connection(backend=backend, fail_silently=False)


def send_mail(subject: str, message: str, recipient_list, from_email: str | None = None) -> int:
    email = EmailMessage(
        subject=subject,
        body=message,
        from_email=from_email or effective_from_email(),
        to=list(recipient_list),
        connection=get_connection(),
    )
    return email.send()
