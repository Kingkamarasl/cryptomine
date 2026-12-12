"""Request-scoped context: correlation id and the current actor.

The correlation id is generated per request, echoed to the client, and injected
into every log line, so a support ticket can be traced end to end through the
API and the Celery task it enqueued.
"""
import uuid
from contextvars import ContextVar

_request_id: ContextVar[str] = ContextVar("request_id", default="-")
_current_user_id: ContextVar[str | None] = ContextVar("current_user_id", default=None)


def get_request_id() -> str:
    return _request_id.get()


def set_request_id(value: str | None) -> str:
    resolved = value or uuid.uuid4().hex
    _request_id.set(resolved)
    return resolved


def get_current_user_id() -> str | None:
    return _current_user_id.get()


def set_current_user_id(value) -> None:
    _current_user_id.set(str(value) if value else None)


REQUEST_ID_HEADER = "X-Request-ID"
