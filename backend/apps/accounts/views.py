"""Authentication, registration and onboarding endpoints.

Security properties that are easy to lose and are therefore explicit here:

* **No account enumeration.** Login, password reset and registration all return
  the same shape whether or not the address exists. The only signal an attacker
  gets is the rate limit.
* **Every auth endpoint is throttled**, on both IP and target identity where
  relevant, because a single combined key can be evaded by rotating either.
* **Token-only flows work unauthenticated.** Email verification and password
  reset resolve the user from the token hash; a browser clicking a link has no
  session.
* **Login returns the profile with the tokens.** The SPA needs tier and
  capability flags before it can render anything, and a second request would
  leave a window where it holds a token but does not know what the user may do.
"""
import logging

from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from apps.common.middleware import client_ip

from . import services
from .authentication import REFRESH_TOKEN_COOKIE, clear_auth_cookies, set_auth_cookies
from .models import LoginEventType, TierLimit, User, UserPreference, UserStatus
from .permissions import IsAccountActive
from .serializers import (
    ChangePasswordSerializer,
    LoginSerializer,
    LogoutSerializer,
    MfaEnrolmentConfirmSerializer,
    MfaVerifySerializer,
    OnboardingStateSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PreferencesSerializer,
    ProfileUpdateSerializer,
    RegisterSerializer,
    SendEmailVerificationSerializer,
    SendPhoneCodeSerializer,
    UserSerializer,
    VerifyEmailSerializer,
    VerifyPhoneSerializer,
    issue_token_pair,
)
from .throttles import (
    LoginEmailThrottle,
    LoginIpThrottle,
    RegisterIpThrottle,
    TokenSendIpThrottle,
    TokenSendUserThrottle,
    TokenVerifyIpThrottle,
    TokenVerifyUserThrottle,
)

logger = logging.getLogger("apps.accounts.views")


@extend_schema(tags=["auth"])
class RegisterView(generics.CreateAPIView):
    """Create an account. No deposit, no identity data, no custody wallet."""

    serializer_class = RegisterSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (RegisterIpThrottle,)

    @extend_schema(
        summary="Register",
        description=(
            "Creates an account at tier 0. The deposit wall is enforced later by the tier "
            "limits, not here - a user may register and explore without funding anything."
        ),
        responses={201: UserSerializer, 400: OpenApiResponse(description="Validation failed")},
    )
    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        payload = UserSerializer(user, context={"request": request}).data
        return Response(payload, status=status.HTTP_201_CREATED)


@extend_schema(tags=["auth"])
class LoginView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (LoginIpThrottle, LoginEmailThrottle)

    @extend_schema(
        summary="Sign in",
        request=LoginSerializer,
        responses={200: LoginSerializer, 401: OpenApiResponse(description="Invalid credentials or disabled account")},
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = services.authenticate_user(
            serializer.validated_data["email"],
            serializer.validated_data["password"],
            request=request,
        )
        if user.mfa_enabled:
            code = serializer.validated_data.get("mfa_code", "").strip()
            if not code:
                return Response({"mfa_required": True, "detail": "A 2FA code is required."})
            from .mfa import verify_login_factor
            if not verify_login_factor(user, code):
                return Response(
                    {"error": {"code": "mfa_code_invalid", "message": "The 2FA code is incorrect.", "details": {}}},
                    status=status.HTTP_401_UNAUTHORIZED,
                )
        tokens = issue_token_pair(user)
        response = Response(
            {
                "user": UserSerializer(user, context={"request": request}).data,
            }
        )
        set_auth_cookies(response, tokens["access"], tokens["refresh"], request=request)
        return response


@extend_schema(tags=["auth"])
class MeView(generics.RetrieveUpdateAPIView):
    """The authenticated user's profile and computed capabilities."""

    serializer_class = ProfileUpdateSerializer
    permission_classes = (IsAuthenticated,)
    queryset = User.objects.all()

    def get_object(self) -> User:
        return self.request.user

    @extend_schema(summary="Current user", responses={200: UserSerializer})
    def retrieve(self, request, *args, **kwargs):
        return Response(UserSerializer(request.user, context={"request": request}).data)

    @extend_schema(summary="Update profile", responses={200: UserSerializer})
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @extend_schema(summary="Update profile (partial)", responses={200: UserSerializer})
    def partial_update(self, request, *args, **kwargs):
        serializer = self.get_serializer(instance=request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        request.user.refresh_from_db()
        return Response(UserSerializer(request.user, context={"request": request}).data)


@extend_schema(tags=["auth"])
class PreferencesView(generics.RetrieveUpdateAPIView):
    serializer_class = PreferencesSerializer
    permission_classes = (IsAuthenticated,)

    def get_object(self) -> UserPreference:
        preference, _created = UserPreference.objects.get_or_create(user=self.request.user)
        return preference


@extend_schema(tags=["auth"])
class OnboardingStateView(APIView):
    """Single call describing what the onboarding wizard should show next.

    `deposit_required_to_continue` is always False: a deposit is never a
    precondition for using the platform, only for having funds to spend.
    """

    permission_classes = (IsAuthenticated, IsAccountActive)
    throttle_classes = ()

    @extend_schema(summary="Onboarding state", responses={200: OnboardingStateSerializer})
    def get(self, request):
        user = request.user

        # Deferred import: `kyc` sits above `accounts` in the dependency order.
        from apps.kyc.models import CaseStatus, VerificationCase

        case = (
            VerificationCase.objects.filter(user=user)
            .exclude(status__in=(CaseStatus.NOT_STARTED,))
            .order_by("-tier", "-created_at")
            .first()
        )

        tier = user.kyc_tier
        next_limit = TierLimit.objects.filter(tier=tier + 1, is_active=True).first()
        remaining: list[str] = []
        if next_limit is not None:
            if next_limit.requires_email_verification and user.email_verified_at is None:
                remaining.append("email_verification")
            if next_limit.requires_phone_verification and user.phone_verified_at is None:
                remaining.append("phone_verification")
            if next_limit.requires_identity_document:
                remaining.append("identity_document")
            if next_limit.requires_liveness_check:
                remaining.append("liveness_check")
            if next_limit.requires_proof_of_address:
                remaining.append("proof_of_address")
            if next_limit.requires_source_of_funds:
                remaining.append("source_of_funds")

        return Response(
            {
                "tier": tier,
                "is_exploring": user.is_exploring,
                "onboarding_step": user.onboarding_step,
                "email_verified": user.email_verified_at is not None,
                "phone_verified": user.phone_verified_at is not None,
                "kyc_case_status": case.status if case else "",
                "kyc_case_tier": case.tier if case else None,
                "deposit_required_to_continue": False,
                "remaining_steps": remaining,
                "tier_limits": [
                    {
                        "tier": limit.tier,
                        "label": limit.label,
                        "description": limit.description,
                        "deposit_cap_eur": limit.deposit_cap_eur,
                        "single_withdraw_limit_eur": limit.single_withdraw_limit_eur,
                        "daily_withdraw_limit_eur": limit.daily_withdraw_limit_eur,
                        "monthly_withdraw_limit_eur": limit.monthly_withdraw_limit_eur,
                        "rent_enabled": limit.rent_enabled,
                        "withdraw_enabled": limit.withdraw_enabled,
                        "upgrade_enabled": limit.upgrade_enabled,
                        "requires_email_verification": limit.requires_email_verification,
                        "requires_phone_verification": limit.requires_phone_verification,
                        "requires_identity_document": limit.requires_identity_document,
                        "requires_liveness_check": limit.requires_liveness_check,
                        "requires_proof_of_address": limit.requires_proof_of_address,
                        "requires_source_of_funds": limit.requires_source_of_funds,
                        "requires_enhanced_due_diligence": limit.requires_enhanced_due_diligence,
                    }
                    for limit in TierLimit.objects.filter(is_active=True).order_by("tier")
                ],
            }
        )


@extend_schema(tags=["auth"])
class SendEmailVerificationView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (TokenSendUserThrottle, TokenSendIpThrottle)

    @extend_schema(
        summary="Send a verification email",
        request=SendEmailVerificationSerializer,
        responses={202: OpenApiResponse(description="Sent, or already verified")},
    )
    def post(self, request):
        services.send_email_verification(request.user, request_ip=client_ip(request))
        return Response({"detail": "If your email is not yet verified, a confirmation link is on its way."}, status=202)


@extend_schema(tags=["auth"])
class VerifyEmailView(APIView):
    """Token-only: works without a session, because links are clicked from email."""

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (TokenVerifyIpThrottle,)

    @extend_schema(
        summary="Verify an email address",
        request=VerifyEmailSerializer,
        responses={200: UserSerializer, 400: OpenApiResponse(description="Token invalid, used or expired")},
    )
    def post(self, request):
        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.verify_email_by_token(serializer.validated_data["token"])
        return Response(UserSerializer(user, context={"request": request}).data)


@extend_schema(tags=["auth"])
class SendPhoneCodeView(APIView):
    permission_classes = (IsAuthenticated,)
    # Two throttles: per account, and per IP. The IP limit is the SMS-pumping
    # ceiling - each message costs real money.
    throttle_classes = (TokenSendUserThrottle, TokenSendIpThrottle)

    @extend_schema(
        summary="Send an SMS verification code",
        request=SendPhoneCodeSerializer,
        responses={202: OpenApiResponse(description="Code sent")},
    )
    def post(self, request):
        serializer = SendPhoneCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.send_phone_code(
            request.user, serializer.validated_data["phone"], request_ip=client_ip(request)
        )
        return Response({"detail": "A verification code has been sent."}, status=202)


@extend_schema(tags=["auth"])
class VerifyPhoneView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (TokenVerifyUserThrottle, TokenVerifyIpThrottle)

    @extend_schema(
        summary="Verify a phone number",
        request=VerifyPhoneSerializer,
        responses={200: UserSerializer},
    )
    def post(self, request):
        serializer = VerifyPhoneSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.verify_phone(request.user, serializer.validated_data["code"])
        return Response(UserSerializer(user, context={"request": request}).data)


@extend_schema(tags=["auth"])
class ChangePasswordView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (TokenVerifyUserThrottle,)

    @extend_schema(
        summary="Change password",
        description=(
            "Locks withdrawals for the configured hold period. An attacker who has taken over a "
            "session should not be able to change the password and immediately drain the balance."
        ),
        request=ChangePasswordSerializer,
        responses={200: OpenApiResponse(description="Password changed")},
    )
    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        services.change_password(
            request.user,
            serializer.validated_data["old_password"],
            serializer.validated_data["new_password"],
        )
        return Response(
            {
                "detail": "Password changed. Withdrawals are temporarily locked.",
                "withdrawal_locked_until": request.user.withdrawal_lock_until,
            }
        )


@extend_schema(tags=["auth"])
class PasswordResetRequestView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (TokenSendIpThrottle,)

    @extend_schema(
        summary="Request a password reset",
        description="Always returns 202. Whether the address exists is never disclosed.",
        request=PasswordResetRequestSerializer,
        responses={202: OpenApiResponse(description="If the account exists, a link was sent")},
    )
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.request_password_reset(
            serializer.validated_data["email"], request_ip=client_ip(request)
        )
        return Response(
            {"detail": "If an account exists for that address, a reset link is on its way."},
            status=202,
        )


@extend_schema(tags=["auth"])
class PasswordResetConfirmView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (TokenVerifyIpThrottle,)

    @extend_schema(
        summary="Complete a password reset",
        description="Revokes every outstanding session for the account.",
        request=PasswordResetConfirmSerializer,
        responses={200: OpenApiResponse(description="Password reset")},
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.reset_password_with_token(
            serializer.validated_data["token"], serializer.validated_data["new_password"]
        )
        response = Response({"detail": "Password reset. All sessions have been signed out."})
        clear_auth_cookies(response)
        return response


@extend_schema(tags=["auth"])
class LogoutView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = ()

    @extend_schema(summary="Sign out", request=LogoutSerializer, responses={205: None})
    def post(self, request):
        raw = request.COOKIES.get(REFRESH_TOKEN_COOKIE) or request.data.get("refresh")
        if raw:
            try:
                RefreshToken(raw).blacklist()
            except Exception:  # noqa: BLE001 - an invalid token is already logged out
                logger.info("logout_ignored_invalid_refresh user=%s", request.user.pk)
        services.record_login_event(
            event_type=LoginEventType.LOGOUT, user=request.user, success=True, request=request
        )
        response = Response(status=status.HTTP_205_RESET_CONTENT)
        clear_auth_cookies(response)
        return response


@extend_schema(tags=["auth"], request=TokenRefreshSerializer)
class TokenRefreshView(APIView):
    """Refresh the access cookie, optionally rotating the refresh cookie."""

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (TokenVerifyIpThrottle,)

    @extend_schema(request=TokenRefreshSerializer, responses={200: {"type": "object"}})
    def post(self, request):
        raw = request.COOKIES.get(REFRESH_TOKEN_COOKIE) or request.data.get("refresh", "")
        if not raw:
            return Response(
                {"error": {"code": "token_invalid", "message": "A refresh token is required.", "details": {}}},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        serializer = TokenRefreshSerializer(data={"refresh": raw})
        try:
            valid = serializer.is_valid()
        except TokenError:
            valid = False
        if not valid:
            response = Response(
                {"error": {"code": "token_invalid", "message": "This session has expired. Sign in again.", "details": {}}},
                status=status.HTTP_401_UNAUTHORIZED,
            )
            clear_auth_cookies(response)
            return response
        # A suspended/frozen account must not be able to rotate its way back
        # to life with a still-valid refresh cookie.
        token_user_id = RefreshToken(raw, verify=False).get("user_id")
        account = User.objects.filter(pk=token_user_id).first() if token_user_id else None
        if account is None or not account.is_active or account.status in (UserStatus.SUSPENDED, UserStatus.FROZEN):
            if account is not None:
                services.revoke_all_sessions(account)
            response = Response(
                {"error": {"code": "account_inactive", "message": "This account is not active.", "details": {}}},
                status=status.HTTP_401_UNAUTHORIZED,
            )
            clear_auth_cookies(response)
            return response
        access_token = serializer.validated_data["access"]
        refresh_token = serializer.validated_data.get("refresh", raw)
        response = Response({"detail": "Session refreshed."})
        set_auth_cookies(response, access_token, refresh_token, request=request)
        return response


@extend_schema(tags=["auth"], request=LogoutSerializer)
class TokenBlacklistView(APIView):
    """Blacklist the cookie refresh token, or a body token for API clients."""

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (TokenVerifyIpThrottle,)

    @extend_schema(request=LogoutSerializer, responses={200: {"type": "object"}})
    def post(self, request):
        raw = request.COOKIES.get(REFRESH_TOKEN_COOKIE) or request.data.get("refresh", "")
        if not raw:
            return Response(
                {"error": {"code": "token_invalid", "message": "A refresh token is required.", "details": {}}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            RefreshToken(raw).blacklist()
        except TokenError:
            response = Response(
                {"error": {"code": "token_invalid", "message": "This session has expired. Sign in again.", "details": {}}},
                status=status.HTTP_401_UNAUTHORIZED,
            )
            clear_auth_cookies(response)
            return response
        response = Response({"detail": "Signed out."})
        clear_auth_cookies(response)
        return response


@extend_schema(tags=["auth"], request=None)
class MfaBeginView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(request=None, responses={200: {"type": "object"}})
    def post(self, request):
        from .mfa import begin_enrolment

        _device, secret, otpauth = begin_enrolment(request.user)
        return Response({"device_id": str(_device.pk), "secret": secret, "otpauth_uri": otpauth})


@extend_schema(tags=["auth"], request=MfaEnrolmentConfirmSerializer)
class MfaConfirmView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(request=MfaEnrolmentConfirmSerializer, responses={200: {"type": "object"}})
    def post(self, request):
        from .mfa import MfaError, confirm_enrolment

        serializer = MfaEnrolmentConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            recovery_codes = confirm_enrolment(
                request.user,
                str(serializer.validated_data["device_id"]),
                serializer.validated_data["code"],
            )
        except MfaError as exc:
            return Response(
                {"error": {"code": exc.code, "message": exc.message, "details": {}}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"enabled": True, "recovery_codes": recovery_codes})


@extend_schema(tags=["auth"], request=MfaVerifySerializer)
class MfaDisableView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(request=MfaVerifySerializer, responses={200: {"type": "object"}})
    def post(self, request):
        from .mfa import MfaError, disable_mfa

        serializer = MfaVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            disable_mfa(request.user, serializer.validated_data["code"])
        except MfaError as exc:
            return Response(
                {"error": {"code": exc.code, "message": exc.message, "details": {}}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"enabled": False})


@extend_schema(tags=["auth"])
class DocumentVersionsView(APIView):
    """Current TOS and privacy versions.

    The SPA must send these back on registration; hardcoding them in the client
    would silently record acceptance of a version the user never saw.
    """

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = ()

    @extend_schema(summary="Legal document versions", responses={200: OpenApiResponse()})
    def get(self, _request):
        return Response(
            {
                "tos_version": settings.TOS_VERSION,
                "privacy_version": settings.PRIVACY_VERSION,
                "server_time": timezone.now(),
                "jurisdiction": settings.COMPLIANCE["HOME_JURISDICTION"],
            }
        )
