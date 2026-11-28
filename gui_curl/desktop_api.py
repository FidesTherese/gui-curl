"""Validate messages from the desktop form and translate HTTP results."""

import json
from threading import Event
from typing import Literal, NotRequired, TypedDict

from .request import parse_request
from .transport import (
    HttpResponse,
    RequestCancelled,
    RequestTimeout,
    TransferError,
    send_request,
)


MAX_MESSAGE_BYTES = 7 * 1024 * 1024


class DesktopError(TypedDict):
    """Describe why the form cannot display an HTTP response.

    `code` and `message` are required non-null strings. Timeouts and transfer
    errors include `url` (str), `port` (int), and `timeout_seconds` (float). A
    timeout also includes `status` (int or null); a transfer error instead
    includes `tcp_latency_ms` (float or null).
    """

    code: str
    message: str
    url: NotRequired[str]
    port: NotRequired[int]
    timeout_seconds: NotRequired[float]
    status: NotRequired[int | None]
    tcp_latency_ms: NotRequired[float | None]


class CompletedRequest(TypedDict):
    """Carry a complete HTTP response, including non-success status codes.

    `ok` is the literal true. `response` is the required HttpResponse containing
    status, final URL, ordered headers, base64 body, timings, and redirect count.
    """

    ok: Literal[True]
    response: HttpResponse


class RejectedRequest(TypedDict):
    """Carry a validation, transfer, or cancellation error instead of a response.

    `ok` is the literal false. `error` is the required DesktopError with a code,
    message, and optional transfer details.
    """

    ok: Literal[False]
    error: DesktopError


DesktopResult = CompletedRequest | RejectedRequest


def execute_request(text: str, cancel: Event) -> DesktopResult:
    """Execute a single complete message from the Qt bridge.

    This function does blocking network work and does not touch Qt or save data.
    It returns an error value rather than raising for invalid input or a transfer failure.

    Args:
        text: UTF-8 JSON no larger than 7 MiB. The object has required string
            `url` and optional `method` (str), `headers` (ordered list of objects
            with non-null string `name`/`value`), `body` (str or null),
            `timeout_seconds` (number), and `follow_redirects` (bool).
        cancel: Event set by the window when it closes to stop the request.

    Returns:
        `{ok: true, response: HttpResponse}` with status, final URL, ordered headers,
        base64 body, timings and redirect count, or `{ok: false, error: DesktopError}`
        with code, message, and any available target details.
    """
    try:
        if len(text.encode("utf-8")) > MAX_MESSAGE_BYTES:
            return {
                "ok": False,
                "error": {
                    "code": "invalid_request",
                    "message": "The JSON request exceeds 7 MiB.",
                },
            }
        payload = json.loads(text)
    except (ValueError, RecursionError):
        return {
            "ok": False,
            "error": {
                "code": "invalid_request",
                "message": "Send a valid UTF-8 JSON object.",
            },
        }

    try:
        request = parse_request(payload)
    except ValueError as error:
        return {
            "ok": False,
            "error": {"code": "invalid_request", "message": str(error)},
        }
    try:
        return {"ok": True, "response": send_request(request, cancel)}
    except RequestCancelled:
        return {
            "ok": False,
            "error": {"code": "cancelled", "message": "The request was cancelled."},
        }
    except RequestTimeout as error:
        return {
            "ok": False,
            "error": {
                "code": "timeout",
                "message": "The request timed out.",
                "url": error.url,
                "port": error.port,
                "status": error.status,
                "timeout_seconds": error.timeout_seconds,
            },
        }
    except TransferError as error:
        return {
            "ok": False,
            "error": {
                "code": error.code,
                "message": str(error),
                "url": error.url,
                "port": error.port,
                "status": error.status,
                "timeout_seconds": error.timeout_seconds,
                "tcp_latency_ms": error.tcp_latency_ms,
            },
        }
