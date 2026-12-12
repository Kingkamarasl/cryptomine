from django.urls import path
from rest_framework_simplejwt.views import TokenVerifyView

from .views import (
    ChangePasswordView,
    DocumentVersionsView,
    LoginView,
    LogoutView,
    MeView,
    MfaBeginView,
    MfaConfirmView,
    MfaDisableView,
    OnboardingStateView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    PreferencesView,
    RegisterView,
    SendEmailVerificationView,
    SendPhoneCodeView,
    TokenBlacklistView,
    TokenRefreshView,
    VerifyEmailView,
    VerifyPhoneView,
)

app_name = "accounts"

urlpatterns = [
    # Session
    path("register/", RegisterView.as_view(), name="register"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("me/", MeView.as_view(), name="me"),
    path("preferences/", PreferencesView.as_view(), name="preferences"),
    path("onboarding/", OnboardingStateView.as_view(), name="onboarding"),
    path("legal-versions/", DocumentVersionsView.as_view(), name="legal-versions"),
    # Email / phone verification
    path("email/send/", SendEmailVerificationView.as_view(), name="email-send"),
    path("email/verify/", VerifyEmailView.as_view(), name="email-verify"),
    path("phone/send/", SendPhoneCodeView.as_view(), name="phone-send"),
    path("phone/verify/", VerifyPhoneView.as_view(), name="phone-verify"),
    # Password
    path("password/change/", ChangePasswordView.as_view(), name="password-change"),
    path("password/reset/", PasswordResetRequestView.as_view(), name="password-reset"),
    path("password/reset/confirm/", PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    # MFA
    path("mfa/begin/", MfaBeginView.as_view(), name="mfa-begin"),
    path("mfa/confirm/", MfaConfirmView.as_view(), name="mfa-confirm"),
    path("mfa/disable/", MfaDisableView.as_view(), name="mfa-disable"),
    # JWT maintenance. Login/register issue the pair; these rotate and inspect it.
    path("token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("token/verify/", TokenVerifyView.as_view(), name="token-verify"),
    path("token/blacklist/", TokenBlacklistView.as_view(), name="token-blacklist"),
]
