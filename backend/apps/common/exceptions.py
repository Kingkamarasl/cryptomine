"""Domain exceptions and a consistent API error envelope.

Every error response has the same shape so the React client can render any
failure without special-casing per endpoint:

    {
      "error": {"code": "insufficient_balance", "message": "...", "details": {}},
      "request_id": "..."
    }

`request_id` is what a user quotes in a support ticket, and what appears in the
audit log line for the same call.
"""
import logging

from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import exceptions as drf_exceptions
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .context import get_request_id

logger = logging.getLogger("apps.common.errors")


class DomainError(Exception):
    """Base class for expected, user-facing business rule failures."""

    code = "domain_error"
    status_code = status.HTTP_400_BAD_REQUEST
    default_message = "The request could not be completed."

    def __init__(self, message: str | None = None, *, details: dict | None = None, code: str | None = None):
        self.message = message or self.default_message
        self.details = details or {}
        if code:
            self.code = code
        super().__init__(self.message)


class InsufficientBalanceError(DomainError):
    code = "insufficient_balance"
    default_message = "Insufficient balance for this operation."


class KycRequiredError(DomainError):
    code = "kyc_required"
    status_code = status.HTTP_403_FORBIDDEN
    default_message = "Identity verification is required before this action."


class TierLimitExceededError(DomainError):
    code = "tier_limit_exceeded"
    default_message = "This action exceeds the limits of your current verification tier."


class RestrictedJurisdictionError(DomainError):
    code = "restricted_jurisdiction"
    status_code = status.HTTP_403_FORBIDDEN
    default_message = "This service is not available in your jurisdiction."


class LedgerImbalanceError(DomainError):
    """Raised when a journal entry does not balance to zero per asset.

    This indicates a bug, not a user error, so it maps to 500 and is logged at
    ERROR. A ledger that silently accepts unbalanced entries is worthless.
    """

    code = "ledger_imbalance"
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_message = "The ledger entry does not balance. The operation was rolled back."


class CustodyProviderError(DomainError):
    code = "custody_provider_error"
    status_code = status.HTTP_502_BAD_GATEWAY
    default_message = "The custody provider could not complete the request."


class CapacityExhaustedError(DomainError):
    code = "capacity_exhausted"
    status_code = status.HTTP_409_CONFLICT
    default_message = "No fleet capacity is available for this miner at present."


class TravelRuleRequiredError(DomainError):
    code = "travel_rule_required"
    default_message = "Beneficiary details are required for a transfer of this size."


class OrderAlreadyPaidError(DomainError):
    code = "order_already_paid"
    status_code = status.HTTP_409_CONFLICT
    default_message = "This order has already been paid."


class IdempotencyConflictError(DomainError):
    code = "idempotency_conflict"
    status_code = status.HTTP_409_CONFLICT
    default_message = "A different request has already used this idempotency key."


def _error_body(code: str, message: str, details=None) -> dict:
    return {
        "error": {"code": code, "message": message, "details": details or {}},
        "request_id": get_request_id(),
    }


def _snake(code: str) -> str:
    return code.replace(" ", "_").lower()


def api_exception_handler(exc, context):
    """DRF exception handler producing the envelope above."""
    if isinstance(exc, DomainError):
        logger.warning("domain_error code=%s detail=%s", exc.code, exc.details or "-")
        return Response(
            _error_body(exc.code, exc.message, exc.details),
            status=exc.status_code,
        )

    if isinstance(exc, DjangoValidationError):
        detail = exc.message_dict if hasattr(exc, "message_dict") else {"detail": list(exc.messages)}
        return Response(
            _error_body("validation_error", "One or more fields are invalid.", detail),
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, Http404):
        exc = drf_exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = drf_exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)
    if response is None:
        logger.exception("unhandled_exception", exc_info=exc)
        return Response(
            _error_body("internal_error", "An unexpected error occurred. Please quote the request id."),
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    raw = response.data
    if isinstance(raw, dict) and "detail" in raw and len(raw) == 1:
        message = str(raw["detail"])
        details = {}
        code = _snake(getattr(exc, "default_code", "") or "error")
    elif isinstance(raw, dict):
        message = "One or more fields are invalid."
        details = raw
        code = "validation_error"
    elif isinstance(raw, list):
        message = "One or more fields are invalid."
        details = {"detail": raw}
        code = "validation_error"
    else:
        message = str(raw)
        details = {}
        code = "error"

    return Response(_error_body(code, message, details), status=response.status_code)
