"""Send validated HTTP requests through libcurl and report their results."""

from base64 import b64encode
from math import ceil
from threading import Event
from typing import TypedDict

import certifi
import pycurl

from .request import Header, HttpRequest


MAX_RESPONSE_BODY = 2 * 1024 * 1024
MAX_RESPONSE_HEADERS = 128 * 1024
HTTP_PROTOCOLS = pycurl.PROTO_HTTP | pycurl.PROTO_HTTPS
CA_BUNDLE = certifi.contents().encode("utf-8")
# PycURL exposes FOLLOWLOCATION but does not name libcurl's enum values yet.
FOLLOW_OBEY_STATUS = 2


class HttpResponse(TypedDict):
    """Describe a complete response without losing its original body bytes.

    `status` is the integer HTTP status, `url` the final URL string, and `headers`
    the ordered list of name/value string pairs. `body_base64` is a non-null string,
    empty for a body of zero bytes. `elapsed_ms` and `tcp_latency_ms` are numbers in
    milliseconds; only the TCP time can be null. `redirect_count` is a nonnegative
    integer. All fields must be present.
    """

    status: int
    url: str
    headers: list[Header]
    body_base64: str
    elapsed_ms: float
    tcp_latency_ms: float | None
    redirect_count: int


class RequestTimeout(TimeoutError):
    """Report the original destination and any status received before a timeout.

    The desktop bridge reads the details directly instead of parsing the text.

    Args:
        request: Validated HttpRequest carrying the target and configured seconds.
        status: HTTP status received before the timeout, or None if unavailable.
    """

    def __init__(self, request: HttpRequest, status: int | None) -> None:
        """Keep timeout details available to both code and a person reading the error.

        The URL and port identify the original target, even after a redirect.

        Args:
            request: Validated request whose transfer timed out.
            status: Received integer HTTP status, or None if not received.
        """
        self.url = request.url
        self.port = request.port
        self.timeout_seconds = request.timeout_seconds
        self.status = status
        status_text = "not received" if status is None else str(status)
        super().__init__(
            f"Request timed out after {self.timeout_seconds:g} seconds. "
            f"HTTP status: {status_text}; URL: {self.url}; port: {self.port}."
        )


class RequestCancelled(Exception):
    """Report that the caller chose to stop the transfer.

    This does not imply that the destination received nothing or made no changes.
    """


class TransferError(Exception):
    """Describe an unfinished transfer other than a timeout.

    The desktop bridge uses `code` to distinguish a response limit from other
    failures. The timing and status fields describe only what was received.

    Args:
        code: `transfer_error` or `response_limit`.
        message: A readable description of the failure.
        request: Validated HttpRequest carrying the target and configured seconds.
        status: HTTP status if known; otherwise None.
        tcp_latency_ms: TCP connection time in milliseconds if known; otherwise None.
    """

    def __init__(
        self,
        code: str,
        message: str,
        request: HttpRequest,
        status: int | None,
        tcp_latency_ms: float | None,
    ) -> None:
        """Preserve the request details that help the user diagnose a transfer failure.

        No request body or request header values are kept on the exception.

        Args:
            code: Stable error label for the client (`transfer_error` or `response_limit`).
            message: A human-readable failure message.
            request: Validated request with the original URL, port and timeout.
            status: Integer HTTP status received, or None if unavailable.
            tcp_latency_ms: TCP time in milliseconds, or None if unavailable.
        """
        super().__init__(message)
        self.code = code
        self.url = request.url
        self.port = request.port
        self.timeout_seconds = request.timeout_seconds
        self.status = status
        self.tcp_latency_ms = tcp_latency_ms


class ResponseCapture:
    """Collect the final header block and body with fixed memory limits.

    One libcurl handle owns these callbacks for one transfer. A new HTTP status
    line resets the displayed response; the header budget covers all hops.
    """

    def __init__(self) -> None:
        """Start with empty buffers and no known size failure.

        Each send gets its own buffers so simultaneous requests cannot mix data.
        """
        self.headers: list[Header] = []
        self.body = bytearray()
        self.header_bytes = 0
        self.limit_message: str | None = None

    def collect_header(self, line: bytes) -> int:
        """Store header fields from one HTTP response in arrival order.

        An HTTP status line starts a new block. An empty line marks the header
        boundary. Header values use Latin-1 to retain each received byte.

        Args:
            line: A header or status line as delivered by libcurl, including its newline.

        Returns:
            The number of bytes accepted, or zero if the 128 KiB budget is exceeded.
        """
        self.header_bytes += len(line)
        if self.header_bytes > MAX_RESPONSE_HEADERS:
            self.limit_message = "Response headers exceed 128 KiB."
            return 0
        if line.startswith(b"HTTP/"):
            self.headers.clear()
            self.body.clear()
        else:
            name, separator, value = line.partition(b":")
            if separator:
                self.headers.append(
                    {
                        "name": name.decode("latin-1"),
                        "value": value.strip(b" \t\r\n").decode("latin-1"),
                    }
                )
        return len(line)

    def collect_body(self, chunk: bytes) -> int:
        """Collect decoded body bytes up to the response size limit.

        Returning zero tells libcurl to abort rather than buffer any more data.

        Args:
            chunk: One byte chunk after libcurl has decoded HTTP transfer and content encoding.

        Returns:
            The bytes accepted, or zero if the final body would exceed 2 MiB.
        """
        if len(self.body) + len(chunk) > MAX_RESPONSE_BODY:
            self.limit_message = "Response body exceeds 2 MiB after decompression."
            return 0
        self.body.extend(chunk)
        return len(chunk)


def send_request(request: HttpRequest, cancel: Event | None = None) -> HttpResponse:
    """Send one HTTP(S) request and return its response and timing information.

    The function uses a fresh libcurl handle and closes it before returning.
    HTTP error statuses still have useful headers and bodies, so they are results.

    Args:
        request: An HttpRequest with a normalized URL, resolved port, method,
            ordered header name/value pairs, UTF-8 bytes or None, numeric timeout,
            and a Boolean redirect choice. Use parse_request to validate inputs.
        cancel: Optional event that, when set, stops the transfer at a progress check.

    Returns:
        An HttpResponse with integer `status`, final `url`, ordered `headers`
        name/value objects, `body_base64`, numeric `elapsed_ms`, nullable numeric
        `tcp_latency_ms`, and integer `redirect_count`. The request is unchanged.

    Raises:
        RequestTimeout: If the configured time expires before transfer completion.
        RequestCancelled: If the caller sets the cancellation event.
        TransferError: If libcurl cannot complete the transfer or a size limit is exceeded.
    """
    if cancel is not None and cancel.is_set():
        raise RequestCancelled
    curl = pycurl.Curl()
    capture = ResponseCapture()
    try:
        _configure_transfer(curl, request, capture)
        if cancel is not None:
            curl.setopt(pycurl.NOPROGRESS, 0)
            curl.setopt(pycurl.XFERINFOFUNCTION, lambda *_: int(cancel.is_set()))
        curl.perform()
        return {
            "status": curl.getinfo(pycurl.RESPONSE_CODE),
            "url": curl.getinfo_raw(pycurl.EFFECTIVE_URL).decode(
                "utf-8", errors="replace"
            ),
            "headers": capture.headers,
            "body_base64": b64encode(capture.body).decode("ascii"),
            "elapsed_ms": curl.getinfo(pycurl.TOTAL_TIME_T) / 1000,
            "tcp_latency_ms": _measure_tcp_latency(curl),
            "redirect_count": curl.getinfo(pycurl.REDIRECT_COUNT),
        }
    except pycurl.error as error:
        if (
            error.args[0] == pycurl.E_ABORTED_BY_CALLBACK
            and cancel is not None
            and cancel.is_set()
        ):
            raise RequestCancelled from error
        status = curl.getinfo(pycurl.RESPONSE_CODE) or None
        if error.args[0] == pycurl.E_OPERATION_TIMEDOUT:
            raise RequestTimeout(request, status) from error
        # A failed hop can add a lookup time without adding a connect time.
        latency = (
            None if curl.getinfo(pycurl.REDIRECT_COUNT) else _measure_tcp_latency(curl)
        )
        raise TransferError(
            "response_limit" if capture.limit_message else "transfer_error",
            capture.limit_message or str(error.args[1]),
            request,
            status,
            latency,
        ) from error
    finally:
        curl.close()


def _configure_transfer(
    curl: pycurl.Curl, request: HttpRequest, capture: ResponseCapture
) -> None:
    """Apply validated request settings and attach the response callbacks.

    New handles use direct connections, HTTPS verification, bounded redirects,
    and a total time limit. A provided body must not change the user's method.

    Args:
        curl: Newly opened libcurl handle owned by this transfer.
        request: Validated request with method, URL, ordered headers, optional
            body bytes, timeout seconds, and redirect choice.
        capture: Empty buffers to receive bounded status lines, headers, and body.

    Raises:
        pycurl.error: If libcurl cannot apply an option.
    """
    curl.setopt(pycurl.URL, request.url)
    curl.setopt(pycurl.PROTOCOLS, HTTP_PROTOCOLS)
    curl.setopt(
        pycurl.REDIR_PROTOCOLS,
        (pycurl.PROTO_HTTPS if request.url.startswith("https:") else HTTP_PROTOCOLS),
    )
    curl.setopt(pycurl.PROXY, "")
    curl.setopt(pycurl.NOSIGNAL, 1)
    curl.setopt(pycurl.TIMEOUT_MS, ceil(request.timeout_seconds * 1000))
    curl.setopt(pycurl.SSL_VERIFYPEER, 1)
    curl.setopt(pycurl.SSL_VERIFYHOST, 2)
    # Pass PEM bytes so libcurl never has to open a non-ASCII Windows path.
    curl.setopt(pycurl.CAINFO_BLOB, CA_BUNDLE)
    curl.setopt(pycurl.ACCEPT_ENCODING, "")
    curl.setopt(pycurl.HEADERFUNCTION, capture.collect_header)
    curl.setopt(pycurl.WRITEFUNCTION, capture.collect_body)
    if request.follow_redirects:
        curl.setopt(pycurl.FOLLOWLOCATION, FOLLOW_OBEY_STATUS)
        curl.setopt(pycurl.MAXREDIRS, 10)
    if request.headers:
        curl.setopt(
            pycurl.HTTPHEADER,
            [
                (f"{name}: {value}" if value else f"{name};").encode("utf-8")
                for name, value in request.headers
            ],
        )

    if request.method == "HEAD":
        curl.setopt(pycurl.NOBODY, 1)
    elif request.method == "GET" and request.body is None:
        curl.setopt(pycurl.HTTPGET, 1)
    else:
        if request.body is not None or request.method == "POST":
            curl.setopt(pycurl.POSTFIELDS, request.body or b"")
        if request.method != "POST":
            curl.setopt(pycurl.CUSTOMREQUEST, request.method)


def _measure_tcp_latency(curl: pycurl.Curl) -> float | None:
    """Report the time spent opening a TCP connection, excluding name lookup.

    Libcurl reports cumulative times in microseconds. Redirects can introduce
    additional connections; the result is the sum reported by libcurl.

    Args:
        curl: Open handle after a completed or failed transfer attempt.

    Returns:
        Nonnegative milliseconds, or None if libcurl did not report a connection.
    """
    connected = curl.getinfo(pycurl.CONNECT_TIME_T)
    if not connected:
        return None
    resolved = curl.getinfo(pycurl.NAMELOOKUP_TIME_T)
    return max(0, connected - resolved) / 1000
