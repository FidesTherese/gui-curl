"""Serve the built Vue page and accept HTTP requests from that page only."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import socket
from threading import BoundedSemaphore
from typing import NotRequired, TypedDict

from .request import parse_request
from .transport import HttpResponse, RequestTimeout, TransferError, send_request


LOOPBACK = "127.0.0.1"
MAX_API_BYTES = 7 * 1024 * 1024
ASSET_PATH = re.compile(r"/assets/([A-Za-z0-9_-]+\.(js|css))")
MEDIA_TYPES = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}
CONTENT_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
)


class ApiError(TypedDict):
    """Return a machine-readable error and text that the browser can show.

    `code` and `message` are required strings. Transport errors also provide
    string `url`, integer `port`, numeric `timeout_seconds`, and nullable integer
    `status`. An optional `tcp_latency_ms` is numeric when available, otherwise null.
    """

    code: str
    message: str
    url: NotRequired[str]
    port: NotRequired[int]
    timeout_seconds: NotRequired[float]
    status: NotRequired[int | None]
    tcp_latency_ms: NotRequired[float | None]


class LocalServer(ThreadingHTTPServer):
    """Serve one app instance on an IPv4 address reachable only from this machine.

    The server owns its build directory and four transfer slots. Its handler
    checks the actual bound address before trusting a browser request.

    Args:
        port: Local port from 0 to 65535. Zero asks the OS for a free port.
        assets_dir: Directory containing the compiled index and its assets.
    """

    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def __init__(self, port: int, assets_dir: Path) -> None:
        """Bind a local listener and compute its exact browser origin.

        The server does not start a worker until its owner serves the listener.

        Args:
            port: Local port from 0 through 65535; zero selects a free port.
            assets_dir: Path to the compiled index and assets directory.

        Raises:
            OSError: If the server cannot bind the requested local port.
        """
        self.assets_dir = assets_dir.resolve()
        self.transfer_slots = BoundedSemaphore(4)
        super().__init__((LOOPBACK, port), RequestHandler)
        self.authority = f"{LOOPBACK}:{self.server_port}"
        self.origin = f"http://{self.authority}"

    def server_bind(self) -> None:
        """Claim the local address without sharing it with another instance.

        Windows permits overlapping listeners with address reuse enabled, so
        the socket asks for exclusive use before Python binds it there.

        Raises:
            OSError: If the exclusive option fails or the port is unavailable.
        """
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class RequestHandler(BaseHTTPRequestHandler):
    """Serve fixed build paths and validate the form's JSON request envelope.

    Each handler reads one local HTTP request. It does not log contents or keep
    a transfer slot while it writes the response back to the browser.
    """

    server: LocalServer
    timeout = 5

    def log_message(self, format: str, *args: object) -> None:
        """Avoid recording access logs that may contain request contents.

        The single-user application shows errors in its page instead.

        Args:
            format: Log format supplied by the base HTTP handler.
            *args: Values used to format the message, which are ignored.
        """

    def do_GET(self) -> None:
        """Serve the entry page or a compiled script or stylesheet.

        Only expected build paths are allowed; directory listings and user files
        are never served by this handler.
        """
        if not self._check_host():
            return
        match = ASSET_PATH.fullmatch(self.path)
        if self.path == "/":
            root = self.server.assets_dir
            asset = root / "index.html"
            media_type = "text/html; charset=utf-8"
        elif match:
            root = self.server.assets_dir / "assets"
            asset = root / match[1]
            media_type = MEDIA_TYPES[match[2]]
        else:
            self._send_error(404, "not_found", "This local path does not exist.")
            return

        try:
            if asset.resolve().parent != root:
                raise FileNotFoundError
            content = asset.read_bytes()
        except (OSError, RuntimeError):
            self._send_error(404, "not_found", "The built file was not found.")
            return
        self._send_content(200, media_type, content)

    def do_POST(self) -> None:
        """Send the request described in a verified same-origin JSON envelope.

        The app rejects another browser origin before parsing its input or opening
        an outbound connection. A busy instance declines rather than queues work.
        """
        if not self._check_host():
            return
        if self.path != "/api/request":
            self._send_error(404, "not_found", "This local path does not exist.")
            return
        if self.headers.get_all("Origin", []) != [self.server.origin]:
            self._send_error(
                403, "forbidden", "Open the page at the printed local address."
            )
            return
        length = self._check_envelope()
        if length is None:
            return
        if not self.server.transfer_slots.acquire(blocking=False):
            self._send_error(
                503,
                "busy",
                "Four requests are already running. Try again when one ends.",
            )
            return
        try:
            status, result = self._run_transfer(length)
        finally:
            self.server.transfer_slots.release()
        self._send_json(status, result)

    def _check_host(self) -> bool:
        """Check that this connection uses the app's exact loopback authority.

        The check also rejects duplicates so the browser and server agree on
        which site is receiving the request. On failure, this method sends 403.

        Returns:
            True for the expected Host value; otherwise false.
        """
        if self.headers.get_all("Host", []) == [self.server.authority]:
            return True
        self._send_error(
            403, "forbidden", "Use the loopback address printed by GUI Curl."
        )
        return False

    def _check_envelope(self) -> int | None:
        """Check format and size without reading untrusted body bytes.

        The service needs one nonnegative decimal length and the JSON media type.
        It does not decode streamed transfer framing in its local API.

        Returns:
            The body length in bytes, or None after sending an error to the browser.
        """
        if (
            len(self.headers.get_all("Content-Type", [])) != 1
            or self.headers.get_content_type() != "application/json"
        ):
            self._send_error(
                415, "invalid_request", "Send the request as application/json."
            )
            return None
        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get_all("Transfer-Encoding")
            or len(lengths) != 1
            or not re.fullmatch(r"[0-9]+", lengths[0])
        ):
            self._send_error(
                400, "invalid_request", "Send a single valid Content-Length header."
            )
            return None
        digits = lengths[0].lstrip("0") or "0"
        if len(digits) > 7 or int(digits) > MAX_API_BYTES:
            self._send_error(413, "invalid_request", "The JSON request exceeds 7 MiB.")
            return None
        return int(digits)

    def _run_transfer(self, length: int) -> tuple[int, HttpResponse | ApiError]:
        """Read a bounded envelope and translate validated transfers into API results.

        An upstream HTTP error status is data. Only failures of the local request
        or the upstream transfer become non-200 local responses.

        Args:
            length: Validated body length in bytes, from zero to 7 MiB.

        Returns:
            Local integer HTTP status and either the HttpResponse (target status,
            final URL, headers, encoded bytes, timings and redirects) or ApiError
            (code, message, and any available target details).
        """
        try:
            incoming = self.rfile.read(length)
        except OSError:
            return 400, {
                "code": "invalid_request",
                "message": "The request body could not be read.",
            }
        if len(incoming) != length:
            return 400, {
                "code": "invalid_request",
                "message": "The request body is incomplete.",
            }
        try:
            payload = json.loads(incoming.decode("utf-8"))
        except (ValueError, RecursionError):
            return 400, {
                "code": "invalid_request",
                "message": "Send a valid UTF-8 JSON object.",
            }
        try:
            request = parse_request(payload)
        except ValueError as error:
            return 400, {"code": "invalid_request", "message": str(error)}
        try:
            return 200, send_request(request)
        except RequestTimeout as error:
            return 504, {
                "code": "timeout",
                "message": "The request timed out.",
                "url": error.url,
                "port": error.port,
                "status": error.status,
                "timeout_seconds": error.timeout_seconds,
            }
        except TransferError as error:
            return 502, {
                "code": error.code,
                "message": str(error),
                "url": error.url,
                "port": error.port,
                "status": error.status,
                "timeout_seconds": error.timeout_seconds,
                "tcp_latency_ms": error.tcp_latency_ms,
            }

    def _send_error(self, status: int, code: str, message: str) -> None:
        """Send a local request error in the API's regular JSON format.

        The form can show the message without parsing an HTML error page.

        Args:
            status: Local HTTP error status code.
            code: Stable string identifying the failure.
            message: Readable text explaining what prevented the request.
        """
        self._send_json(status, {"code": code, "message": message})

    def _send_json(self, status: int, payload: HttpResponse | ApiError) -> None:
        """Encode a result as JSON without sending remote headers to the browser.

        Both response types use the same local content type and browser protections.

        Args:
            status: Local HTTP status code, independent of the target's status.
            payload: HttpResponse with target status, URL, headers, body and timing,
                or ApiError with a code, message and optional target details.
        """
        self._send_content(
            status,
            "application/json; charset=utf-8",
            json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        )

    def _send_content(self, status: int, media_type: str, content: bytes) -> None:
        """Write a local response without caching or allowing browser embedding.

        If the browser has already closed the connection, there is nothing to send.

        Args:
            status: HTTP status code for the browser connection.
            media_type: Trusted local Content-Type, not taken from the destination.
            content: Final response bytes, possibly empty.
        """
        try:
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CONTENT_POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(content)
        except OSError:
            pass


def create_server(port: int, assets_dir: Path) -> LocalServer:
    """Create a bound GUI Curl listener that the caller owns.

    The caller starts request handling and shuts the server down when done.

    Args:
        port: Loopback port from 0 through 65535, using zero for a free port.
        assets_dir: Directory containing the built index and its assets.

    Returns:
        A LocalServer bound to 127.0.0.1, with its origin available as a string.

    Raises:
        OSError: If the requested port is unavailable or the listener cannot bind.
    """
    return LocalServer(port, assets_dir)
