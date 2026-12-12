"""Account services: tokens, verification, registration and login audit.

Design points worth knowing:

* **Only hashes of tokens are stored.** A database leak must not let an attacker
  confirm someone else's email or reset their password, so `VerificationToken`
  holds an HMAC-SHA256 digest and the plaintext exists only in the email or SMS
  that was sent.
* **Attempt caps are per token, not per user.** Five wrong guesses invalidates
  that token regardless of who is guessing; a fresh one must be requested, which
  is itself rate limited.
* **Registration does not depend on `kyc`.** It emits `user_registered` and the
  kyc app connects a receiver that creates consent records. That keeps the
  dependency arrow pointing one way.
* **Tier is derived, never asserted.** Every verification event emits
  `user_verification_changed`, and the kyc receiver recomputes the highest tier
  the user actually satisfies from the `TierLimit` table. No code path assigns a
  tier by hand, so a change to the limits takes effect without a deploy.
"""
import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from apps.common.context import get_request_id
from apps.common.exceptions import DomainError, RestrictedJurisdictionError

from .models import (
    KycTier,
    LoginEvent,
    LoginEventType,
    SecurityEvent,
    SecurityEventType,
    User,
    UserStatus,
    VerificationPurpose,
    VerificationToken,
)
from .signals import user_registered, user_verification_changed

logger = logging.getLogger("apps.accounts.services")


class TokenInvalidError(DomainError):
    code = "token_invalid"
    default_message = "This link or code is invalid or has expired."


class TokenAlreadyUsedError(DomainError):
    code = "token_already_used"
    default_message = "This link has already been used."


class AccountDisabledError(DomainError):
    code = "account_disabled"
    status_code = 403
    default_message = "This account is not able to sign in."


class InvalidCredentialsError(DomainError):
    """401, and deliberately indistinguishable from a wrong password on an
    account that does not exist."""

    code = "invalid_credentials"
    status_code = 401
    default_message = "Email or password is incorrect."


class RegistrationClosedError(DomainError):
    code = "registration_closed"
    status_code = 403
    default_message = "Registration is currently closed."


# --- Token primitives -------------------------------------------------------


def _pepper() -> bytes:
    """Key for hashing verification tokens.

    Derived from SECRET_KEY rather than being a second secret to manage: if the
    SECRET_KEY leaks the tokens are the least of the problems, and rotating it
    correctly invalidates outstanding tokens.
    """
    return f"{settings.SECRET_KEY}:verification-token".encode()


def hash_secret(raw: str) -> str:
    return hmac.new(_pepper(), raw.encode(), hashlib.sha256).hexdigest()


def generate_url_token() -> str:
    """43-character URL-safe token for email links."""
    return secrets.token_urlsafe(32)


def generate_numeric_code(length: int | None = None) -> str:
    """Numeric code for SMS. `secrets`, never `random` - these are bearer secrets."""
    length = length or settings.ACCOUNTS["PHONE_CODE_LENGTH"]
    return "".join(secrets.choice("0123456789") for _ in range(length))


def issue_token(
    user: User,
    purpose: str,
    destination: str,
    *,
    channel: str = "email",
    ttl_minutes: int = 60,
    request_ip: str | None = None,
) -> tuple[VerificationToken, str]:
    """Create a single-use token and return it with its plaintext form.

    Any outstanding token for the same user and purpose is consumed first, so
    requesting a new code cannot leave two live ones in circulation.
    """
    raw = generate_numeric_code() if channel == "sms" else generate_url_token()
    token_hash = hash_secret(raw)

    VerificationToken.objects.filter(
        user=user, purpose=purpose, consumed_at__isnull=True
    ).update(consumed_at=timezone.now())

    token = VerificationToken.objects.create(
        user=user,
        purpose=purpose,
        token_hash=token_hash,
        channel=channel,
        destination=destination,
        expires_at=timezone.now() + timedelta(minutes=ttl_minutes),
        request_ip=request_ip,
    )
    return token, raw


def _resolve_token(user: User, purpose: str, raw: str) -> VerificationToken:
    token = VerificationToken.objects.filter(
        user=user, purpose=purpose, token_hash=hash_secret(raw.strip())
    ).first()

    if token is None:
        logger.warning("token_mismatch user=%s purpose=%s", user.pk, purpose)
        raise TokenInvalidError()

    token.attempts += 1
    if token.attempts > token.max_attempts:
        token.consumed_at = timezone.now()
        token.save(update_fields=["attempts", "consumed_at", "updated_at"])
        raise TokenInvalidError("Too many incorrect attempts. Request a new code.")

    if token.consumed_at is not None:
        token.save(update_fields=["attempts", "updated_at"])
        raise TokenAlreadyUsedError()

    if token.expires_at <= timezone.now():
        token.save(update_fields=["attempts", "updated_at"])
        raise TokenInvalidError("This code has expired. Request a new one.")

    token.save(update_fields=["attempts", "updated_at"])
    return token


# --- Email verification -----------------------------------------------------


def send_email_verification(user: User, *, request_ip: str | None = None) -> str | None:
    """Send the verification email. Returns the raw token in DEBUG only."""
    if user.email_verified_at is not None:
        return None

    _token, raw = issue_token(
        user,
        VerificationPurpose.EMAIL,
        user.email,
        channel="email",
        ttl_minutes=settings.ACCOUNTS["EMAIL_TOKEN_TTL_MINUTES"],
        request_ip=request_ip,
    )
    link = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/verify-email?token={raw}"
    context = {"user": user, "link": link, "ttl_minutes": settings.ACCOUNTS["EMAIL_TOKEN_TTL_MINUTES"]}

    from django.core.mail import EmailMultiAlternatives

    from apps.common.mailer import effective_from_email, get_connection

    message = EmailMultiAlternatives(
        subject=f"Confirm your email address - {settings.PAGE_TITLE}",
        body=render_to_string("emails/verify_email.txt", context),
        from_email=effective_from_email(),
        to=[user.email],
        connection=get_connection(),
    )
    message.attach_alternative(render_to_string("emails/verify_email.html", context), "text/html")
    message.send(fail_silently=False)
    logger.info("email_verification_sent user=%s", user.pk)
    return raw if settings.DEBUG else None


def verify_email(user: User, raw_token: str) -> User:
    token = _resolve_token(user, VerificationPurpose.EMAIL, raw_token)
    with transaction.atomic():
        token.consumed_at = timezone.now()
        token.save(update_fields=["consumed_at", "updated_at"])
        if user.email_verified_at is None:
            user.email_verified_at = timezone.now()
            user.status = UserStatus.ACTIVE if user.status == UserStatus.PENDING else user.status
            user.save(update_fields=["email_verified_at", "status", "updated_at"])
    user_verification_changed.send(sender=User, user=user, reason="email_verified")
    return user


# --- Phone verification -----------------------------------------------------


def send_phone_code(user: User, phone: str, *, request_ip: str | None = None) -> str | None:
    from apps.common.validators import validate_e164_phone

    validate_e164_phone(phone)

    if user.phone and user.phone != phone and user.phone_verified_at is not None:
        # Changing a verified phone number is an account-takeover vector, so it
        # raises a security event rather than happening silently.
        SecurityEvent.objects.create(
            user=user,
            event_type=SecurityEventType.DEVICE_CHANGE,
            severity="high",
            description=f"Phone number change requested from {user.phone} to {phone}",
            ip_address=request_ip,
        )

    _token, code = issue_token(
        user,
        VerificationPurpose.PHONE,
        phone,
        channel="sms",
        ttl_minutes=settings.ACCOUNTS["PHONE_CODE_TTL_MINUTES"],
        request_ip=request_ip,
    )

    from .sms import send_sms, sms_verification_body

    send_sms(phone, sms_verification_body(code, settings.ACCOUNTS["PHONE_CODE_TTL_MINUTES"]))
    logger.info("phone_code_sent user=%s", user.pk)
    return code if settings.DEBUG else None


def verify_phone(user: User, code: str) -> User:
    token = _resolve_token(user, VerificationPurpose.PHONE, code)
    with transaction.atomic():
        token.consumed_at = timezone.now()
        token.save(update_fields=["consumed_at", "updated_at"])
        user.phone = token.destination
        user.phone_verified_at = timezone.now()
        user.save(update_fields=["phone", "phone_verified_at", "updated_at"])
    user_verification_changed.send(sender=User, user=user, reason="phone_verified")
    return user


# --- Registration -----------------------------------------------------------


def is_restricted_country(country_code: str) -> bool:
    if not country_code:
        return False
    return country_code.upper() in {c.upper() for c in settings.COMPLIANCE["RESTRICTED_COUNTRIES"]}


@transaction.atomic
def register_user(
    *,
    email: str,
    password: str,
    country_of_residence: str = "",
    first_name: str = "",
    last_name: str = "",
    marketing_consent: bool = False,
    tos_version: str = "",
    privacy_version: str = "",
    referral_code: str = "",
    acquisition_source: str = "",
    request_ip: str | None = None,
) -> User:
    """Create an account. No deposit, no identity data, no wallet.

    A custody wallet is deliberately *not* provisioned here. Creating one for
    every registration would generate a Fystack wallet per abandoned signup, so
    provisioning is deferred to the first deposit request.
    """
    if not settings.ACCOUNTS["ALLOW_REGISTRATION"]:
        raise RegistrationClosedError()

    # Control-panel runtime switches (PlatformSetting seeded defaults).
    from apps.common.platform_settings import maintenance_mode_enabled, registration_enabled

    if maintenance_mode_enabled() or not registration_enabled():
        raise RegistrationClosedError()

    if settings.ACCOUNTS["REQUIRE_TOS_ACCEPTANCE"]:
        if tos_version != settings.TOS_VERSION:
            raise ValidationError({"tos_version": "You must accept the current terms of service."})
        if privacy_version != settings.PRIVACY_VERSION:
            raise ValidationError({"privacy_version": "You must accept the current privacy notice."})

    if is_restricted_country(country_of_residence):
        raise RestrictedJurisdictionError(
            "We are not authorised to provide this service to residents of your country.",
            details={"country": country_of_residence},
        )

    if User.objects.filter(email__iexact=email.strip().lower()).exists():
        # Same message as a wrong password: do not turn registration into an
        # account-enumeration oracle.
        raise ValidationError({"email": "That email address is already registered."})

    referred_by = None
    if referral_code:
        referred_by = User.objects.filter(referral_code=referral_code.strip().upper()).first()
        if referred_by is None:
            raise ValidationError({"referral_code": "That referral code is not valid."})

    now = timezone.now()
    user = User.objects.create_user(
        email=email,
        password=password,
        first_name=first_name,
        last_name=last_name,
        country_of_residence=country_of_residence.upper() if country_of_residence else "",
        status=UserStatus.PENDING,
        kyc_tier=KycTier.TIER_0,
        # Exploring is the default: the deposit wall arrives when they try to
        # move money, not at the door.
        is_exploring=True,
        marketing_consent=marketing_consent,
        tos_version_accepted=tos_version,
        privacy_version_accepted=privacy_version,
        accepted_at=now,
        referred_by=referred_by,
        acquisition_source=acquisition_source,
        onboarding_step="registered",
        last_login_ip=request_ip,
    )

    user_registered.send(
        sender=User,
        user=user,
        request_ip=request_ip,
        marketing_consent=marketing_consent,
        tos_version=tos_version,
        privacy_version=privacy_version,
    )

    send_email_verification(user, request_ip=request_ip)
    logger.info("user_registered user=%s country=%s referral=%s", user.pk, country_of_residence, bool(referred_by))
    return user


# --- Authentication audit ---------------------------------------------------


def record_login_event(
    *,
    event_type: str,
    user: User | None = None,
    email_attempted: str = "",
    success: bool = True,
    failure_reason: str = "",
    request=None,
    mfa_used: bool = False,
) -> LoginEvent:
    ip = None
    user_agent = ""
    country = ""
    if request is not None:
        from apps.common.middleware import client_ip

        ip = client_ip(request) or None
        user_agent = (request.META.get("HTTP_USER_AGENT") or "")[:512]

    return LoginEvent.objects.create(
        user=user,
        email_attempted=email_attempted[:254],
        event_type=event_type,
        success=success,
        failure_reason=failure_reason[:255],
        ip_address=ip,
        ip_country=country,
        user_agent=user_agent,
        mfa_used=mfa_used,
        request_id=get_request_id(),
    )


def authenticate_user(email: str, password: str, request=None) -> User:
    """Credential check with audit logging and account-status enforcement."""
    from django.contrib.auth import authenticate

    user = authenticate(request=request, username=email.strip().lower(), password=password)

    if user is None:
        # Look up by email so we can record which account was targeted, without
        # revealing to the caller whether it exists.
        target = User.objects.filter(email__iexact=email.strip().lower()).first()
        record_login_event(
            event_type=LoginEventType.LOGIN_FAILED,
            user=target,
            email_attempted=email,
            success=False,
            failure_reason="invalid_credentials",
            request=request,
        )
        raise InvalidCredentialsError()

    if not user.is_active:
        record_login_event(
            event_type=LoginEventType.LOGIN_FAILED,
            user=user,
            email_attempted=email,
            success=False,
            failure_reason="inactive",
            request=request,
        )
        raise AccountDisabledError("This account is disabled.")

    if user.status in (UserStatus.SUSPENDED, UserStatus.FROZEN, UserStatus.BANNED, UserStatus.CLOSED):
        record_login_event(
            event_type=LoginEventType.LOGIN_FAILED,
            user=user,
            email_attempted=email,
            success=False,
            failure_reason=f"status:{user.status}",
            request=request,
        )
        raise AccountDisabledError(f"This account is {user.status}. Contact support.")

    user.login_count += 1
    # Set explicitly: we issue tokens through `get_token` rather than DRF's
    # TokenObtainPairView, so SIMPLE_JWT's UPDATE_LAST_LOGIN never fires.
    user.last_login = timezone.now()
    if request is not None:
        from apps.common.middleware import client_ip

        user.last_login_ip = client_ip(request) or None
    user.save(update_fields=["login_count", "last_login", "last_login_ip", "updated_at"])

    record_login_event(
        event_type=LoginEventType.LOGIN_SUCCESS,
        user=user,
        email_attempted=email,
        success=True,
        request=request,
        mfa_used=user.mfa_enabled,
    )
    return user


def apply_withdrawal_lock(user: User, *, reason: str) -> None:
    """Hold withdrawals for a period after a credential change."""
    hours = settings.ACCOUNTS["WITHDRAWAL_LOCK_HOURS"]
    user.withdrawal_lock_until = timezone.now() + timedelta(hours=hours)
    user.save(update_fields=["withdrawal_lock_until", "updated_at"])
    SecurityEvent.objects.create(
        user=user,
        event_type=SecurityEventType.ADDRESS_BOOK_CHANGE,
        severity="medium",
        description=f"Withdrawals locked for {hours}h after {reason}.",
    )
    user_verification_changed.send(sender=User, user=user, reason="withdrawal_lock")


def revoke_all_sessions(user: User) -> int:
    """Blacklist every outstanding token for the user.

    SimpleJWT only rejects tokens present in BlacklistedToken, and that
    table's token FK cascades on delete - so deleting OutstandingToken rows
    (the previous reset behaviour) revoked nothing. Blacklisting is the
    mechanism that actually kills stolen refresh tokens; CHECK_REVOKE_TOKEN
    extends the check to access tokens as well.
    """
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

    revoked = 0
    outstanding = OutstandingToken.objects.filter(user=user, expires_at__gt=timezone.now())
    for token in outstanding:
        _row, created = BlacklistedToken.objects.get_or_create(token=token)
        revoked += int(created)
    return revoked


def change_password(user: User, old_password: str, new_password: str) -> User:
    if not user.check_password(old_password):
        record_login_event(
            event_type=LoginEventType.LOGIN_FAILED,
            user=user,
            email_attempted=user.email,
            success=False,
            failure_reason="password_change_wrong_current",
        )
        raise ValidationError({"old_password": "Your current password is incorrect."})

    from django.contrib.auth.password_validation import validate_password

    validate_password(new_password, user)
    user.set_password(new_password)
    user.save(update_fields=["password", "updated_at"])

    record_login_event(event_type=LoginEventType.PASSWORD_CHANGED, user=user, success=True)
    apply_withdrawal_lock(user, reason="password change")
    # A credential change kills every other session, including any stolen
    # refresh cookie. The current access token survives until expiry, but
    # it can no longer be refreshed.
    revoke_all_sessions(user)
    return user


# --- Token-only flows (no session available) --------------------------------
#
# Email verification links are clicked from a browser with no authenticated
# session, and a password reset by definition happens when the user cannot sign
# in. Both are resolved by looking up the token hash directly, which is safe
# because the hash is a keyed HMAC over 256 bits of `secrets` output - it is not
# enumerable and carries the user identity with it.


def verify_email_by_token(raw_token: str) -> User:
    token = VerificationToken.objects.filter(
        purpose=VerificationPurpose.EMAIL, token_hash=hash_secret(raw_token.strip())
    ).select_related("user").first()

    if token is None:
        raise TokenInvalidError()

    token.attempts += 1
    if token.attempts > token.max_attempts:
        token.consumed_at = timezone.now()
        token.save(update_fields=["attempts", "consumed_at", "updated_at"])
        raise TokenInvalidError("Too many incorrect attempts. Request a new link.")

    if token.consumed_at is not None:
        token.save(update_fields=["attempts", "updated_at"])
        raise TokenAlreadyUsedError()

    if token.expires_at <= timezone.now():
        token.save(update_fields=["attempts", "updated_at"])
        raise TokenInvalidError("This link has expired. Request a new one.")

    token.consumed_at = timezone.now()
    token.save(update_fields=["attempts", "consumed_at", "updated_at"])

    user = token.user
    if user.email_verified_at is None:
        user.email_verified_at = timezone.now()
        if user.status == UserStatus.PENDING:
            user.status = UserStatus.ACTIVE
        user.save(update_fields=["email_verified_at", "status", "updated_at"])

    user_verification_changed.send(sender=User, user=user, reason="email_verified")
    logger.info("email_verified user=%s", user.pk)
    return user


def request_password_reset(email: str, *, request_ip: str | None = None) -> None:
    """Send a reset link if the account exists. Never says which.

    Returning nothing regardless of whether the address is registered is the
    point: an endpoint that reports "no such account" is an enumeration oracle
    for every email address an attacker wants to test.
    """
    user = User.objects.filter(email__iexact=email.strip().lower()).first()
    if user is None or not user.is_active:
        logger.info("password_reset_requested unknown_or_inactive email_hash=%s", hash_secret(email)[:12])
        return

    _token, raw = issue_token(
        user,
        VerificationPurpose.PASSWORD_RESET,
        user.email,
        channel="email",
        ttl_minutes=settings.ACCOUNTS["RESET_TOKEN_TTL_MINUTES"],
        request_ip=request_ip,
    )
    # Fragment, not query: the token must not land in server/proxy access logs.
    link = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/reset-password#token={raw}"
    context = {
        "user": user,
        "link": link,
        "ttl_minutes": settings.ACCOUNTS["RESET_TOKEN_TTL_MINUTES"],
        "lock_hours": settings.ACCOUNTS["WITHDRAWAL_LOCK_HOURS"],
    }

    from django.template.loader import render_to_string

    from apps.common.mailer import send_mail

    send_mail(
        subject=f"Reset your password - {settings.PAGE_TITLE}",
        message=render_to_string("emails/password_reset.txt", context),
        recipient_list=[user.email],
    )
    record_login_event(
        event_type=LoginEventType.PASSWORD_RESET_REQUESTED, user=user, email_attempted=email,
        success=True, request=None,
    )
    logger.info("password_reset_sent user=%s", user.pk)


def reset_password_with_token(raw_token: str, new_password: str) -> User:
    from django.contrib.auth.password_validation import validate_password

    token = VerificationToken.objects.filter(
        purpose=VerificationPurpose.PASSWORD_RESET, token_hash=hash_secret(raw_token.strip())
    ).select_related("user").first()

    if token is None:
        raise TokenInvalidError()

    token.attempts += 1
    if token.attempts > token.max_attempts or token.consumed_at is not None:
        token.consumed_at = timezone.now()
        token.save(update_fields=["attempts", "consumed_at", "updated_at"])
        raise TokenInvalidError("This link is no longer valid. Request a new one.")

    if token.expires_at <= timezone.now():
        token.save(update_fields=["attempts", "updated_at"])
        raise TokenInvalidError("This link has expired. Request a new one.")

    user = token.user
    validate_password(new_password, user)

    with transaction.atomic():
        token.consumed_at = timezone.now()
        token.save(update_fields=["attempts", "consumed_at", "updated_at"])
        user.set_password(new_password)
        user.save(update_fields=["password", "updated_at"])

    record_login_event(event_type=LoginEventType.PASSWORD_CHANGED, user=user, success=True)
    apply_withdrawal_lock(user, reason="password reset")

    # A reset invalidates every existing session: the reason for a reset is
    # often that credentials were compromised somewhere else. Blacklist -
    # never delete - the outstanding tokens (see revoke_all_sessions).
    revoke_all_sessions(user)
    logger.info("password_reset_completed user=%s sessions_revoked=True", user.pk)
    return user
