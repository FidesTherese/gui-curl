"""Validate browser input before it reaches the HTTP engine."""

from dataclasses import dataclass
from ipaddress import IPv6Address
import re
from typing import TypedDict
from urllib.parse import quote, urlsplit, urlunsplit

import idna


MAX_REQUEST_BODY = 1024 * 1024
MAX_REQUEST_HEADERS = 64 * 1024
HTTP_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
URL_HOST = re.compile(r"[0-9A-Za-z_.-]+")
URL_SAFE = "/:@!$&'()*+,;=%-._~[]"
REQUEST_FIELDS = {
    "url",
    "method",
    "headers",
    "body",
    "timeout_seconds",
    "follow_redirects",
}


class Header(TypedDict):
    """Represent one field in an ordered HTTP header list.

    Both fields are required non-null strings. `name` is the header name, and
    `value` is its text, which may be empty. Repeated names stay separate.
    """

    name: str
    value: str


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """Carry one validated HTTP transfer without retaining the original draft.

    The fields are immutable, and body bytes are ready for libcurl to send.

    Args:
        url: Normalized ASCII HTTP(S) URL without credentials or a fragment.
        port: The explicit port or the scheme's default, from 1 to 65535.
        method: Nonempty HTTP method token, with its original case.
        headers: Ordered, possibly empty tuple of `(name, value)` string pairs.
        body: UTF-8 bytes, including empty bytes, or None if not supplied.
        timeout_seconds: Maximum transfer time from 0.001 through 120 seconds.
        follow_redirects: Whether to follow up to ten HTTP(S) redirects.
    """

    url: str
    port: int
    method: str
    headers: tuple[tuple[str, str], ...]
    body: bytes | None
    timeout_seconds: float
    follow_redirects: bool


def parse_request(payload: object) -> HttpRequest:
    """Check JSON input and prepare one HTTP request without changing the input.

    This keeps unsupported schemes, invalid framing fields, and unusable text out
    of the transport layer. It resolves the target's default port before sending.

    Args:
        payload: A JSON-style dictionary. `url` (str) is required. Optional keys
            are `method` (str, defaults to `GET`), `headers` (ordered list of
            objects with required non-null string `name` and `value`, defaults to
            empty), `body` (str or null, defaults to null), `timeout_seconds`
            (number from 0.001 to 120, defaults to 30), and `follow_redirects`
            (bool, defaults to false). No other fields are recognized.

    Returns:
        An immutable HttpRequest with normalized URL, resolved port, HTTP method,
        ordered header pairs, UTF-8 body bytes or None, and the validated options.

    Raises:
        ValueError: If a field is missing, unsupported, malformed, or too large.
    """
    if not isinstance(payload, dict):
        raise ValueError("The request must be a JSON object.")
    if payload.keys() - REQUEST_FIELDS:
        raise ValueError("The request contains an unknown field.")
    url, port = _normalize_url(payload.get("url"))
    method = payload.get("method", "GET")
    if (
        not isinstance(method, str)
        or len(method) > 32
        or not HTTP_TOKEN.fullmatch(method)
    ):
        raise ValueError("Enter a valid HTTP method of 1 to 32 characters.")

    headers = _parse_headers(payload.get("headers", []))
    body = payload.get("body")
    body_bytes = None
    if body is not None:
        if not isinstance(body, str):
            raise ValueError("The request body must be text or null.")
        if method == "HEAD":
            raise ValueError("A HEAD request cannot have a body.")
        body_bytes = _encode_text(body, "The request body")
        if len(body_bytes) > MAX_REQUEST_BODY:
            raise ValueError("The request body exceeds 1 MiB.")

    timeout = payload.get("timeout_seconds", 30)
    if type(timeout) not in (int, float) or not 0.001 <= timeout <= 120:
        raise ValueError("Timeout must be between 0.001 and 120 seconds.")
    follow_redirects = payload.get("follow_redirects", False)
    if not isinstance(follow_redirects, bool):
        raise ValueError("The redirect choice must be true or false.")

    return HttpRequest(
        url, port, method, headers, body_bytes, float(timeout), follow_redirects
    )


def _normalize_url(value: object) -> tuple[str, int]:
    """Return an HTTP(S) URL with a normalized authority, query and path.

    The function drops fragments, encodes Unicode names and paths, and rejects
    user information instead of treating it as credentials.

    Args:
        value: The submitted URL, which must be a string with an explicit scheme.

    Returns:
        The normalized ASCII URL and its network port, in that order.

    Raises:
        ValueError: If the prefix, authority, port, or text is invalid.
    """
    if not isinstance(value, str):
        raise ValueError("Enter a request URL.")
    url = value.strip(" ")
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Prefix should be https or http")
    if len(url) > 8192:
        raise ValueError("The URL exceeds 8,192 characters.")
    if "\\" in url or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url
    ):
        raise ValueError(
            "The URL cannot contain spaces, control characters, or backslashes."
        )

    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError as error:
        raise ValueError("Enter a valid hostname and port.") from error
    if parts.username is not None or parts.password is not None:
        raise ValueError("Enter credentials in a request header, not in the URL.")
    if not host:
        raise ValueError("The URL must include a hostname.")
    if port == 0 or parts.netloc.endswith(":"):
        raise ValueError("The URL port must be between 1 and 65535.")

    try:
        if parts.netloc.startswith("["):
            if not re.fullmatch(r"\[[^\]]+\](?::[0-9]+)?", parts.netloc):
                raise ValueError("Invalid bracketed authority.")
            host.encode("ascii")
            authority = f"[{IPv6Address(host)}]"
        else:
            authority = (
                host
                if host.isascii()
                else idna.encode(host, uts46=True).decode("ascii")
            )
            if not URL_HOST.fullmatch(authority):
                raise ValueError("Invalid hostname characters.")
    except ValueError as error:
        raise ValueError("Enter a valid hostname.") from error
    if port is not None:
        authority += f":{port}"

    try:
        normalized = urlunsplit(
            (
                parts.scheme,
                authority,
                quote(parts.path, safe=URL_SAFE),
                quote(parts.query, safe=URL_SAFE + "?"),
                "",
            )
        )
    except UnicodeError as error:
        raise ValueError("The URL contains invalid Unicode text.") from error
    return normalized, port or (443 if parts.scheme == "https" else 80)


def _parse_headers(value: object) -> tuple[tuple[str, str], ...]:
    """Validate an ordered JSON header list without combining repeated names.

    Libcurl owns message framing. Names must be HTTP tokens, values cannot
    contain line breaks, and an empty value represents an empty header.

    Args:
        value: A list of at most 64 objects. Each object has exactly two required
            strings, `name` (nonempty HTTP token) and `value` (may be empty).

    Returns:
        Ordered `(name, value)` string pairs, or an empty tuple for an empty list.

    Raises:
        ValueError: If a field is invalid or their combined size exceeds 64 KiB.
    """
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError("Provide a list of no more than 64 request headers.")
    headers = []
    size = 0
    for header in value:
        if not isinstance(header, dict) or header.keys() != {"name", "value"}:
            raise ValueError("Each request header must have a name and a value.")
        name, text = header["name"], header["value"]
        if not isinstance(name, str) or not HTTP_TOKEN.fullmatch(name):
            raise ValueError("Each request header needs a valid HTTP name.")
        if name.lower() in {"content-length", "transfer-encoding"}:
            raise ValueError(
                "The HTTP client sets Content-Length and Transfer-Encoding."
            )
        if not isinstance(text, str) or any(
            (ord(char) < 32 and char != "\t") or ord(char) == 127 for char in text
        ):
            raise ValueError(
                "Request header values must be text without control characters."
            )
        size += len(name) + len(_encode_text(text, "A request header")) + 4
        if size > MAX_REQUEST_HEADERS:
            raise ValueError("The request headers exceed 64 KiB.")
        headers.append((name, text))
    return tuple(headers)


def _encode_text(text: str, field: str) -> bytes:
    """Encode request text as UTF-8 and name unusable input in the error.

    The function rejects unpaired Unicode surrogates instead of replacing data.

    Args:
        text: Submitted Unicode text, possibly empty.
        field: Human-readable name of the field being encoded.

    Returns:
        The original text encoded as UTF-8 bytes.

    Raises:
        ValueError: If the text cannot be represented as UTF-8.
    """
    try:
        return text.encode("utf-8")
    except UnicodeError as error:
        raise ValueError(f"{field} contains invalid Unicode text.") from error
