"""Provide deterministic HTTP responses without using the public network."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time


class FixtureHandler(BaseHTTPRequestHandler):
    """Return test responses that isolate request and response behavior.

    Each connection serves one fixture route. It never records request contents
    to disk or depends on an external service.
    """

    def log_message(self, format: str, *args: object) -> None:
        """Keep the fixture quiet during tests.

        The fixture requests have no useful access logs.

        Args:
            format: The base HTTP handler's log message format.
            *args: The values for that format, ignored by the fixture.
        """

    def do_GET(self) -> None:
        """Return the GET fixture selected by the incoming path.

        Some routes wait before or after the headers so the tests can tell
        whether the client knows the HTTP status when its timer runs out.
        """
        with suppress(ConnectionError):
            if self.path == "/slow":
                time.sleep(0.6)
            if self.path == "/slow-body":
                self.send_response(202)
                self.send_header("Content-Length", "3")
                self.end_headers()
                time.sleep(0.6)
                self.wfile.write(b"end")
            elif self.path in ("/redirect", "/redirect-to-closed"):
                self.send_response(302)
                self.send_header(
                    "Location", "/json" if self.path == "/redirect" else "/closed"
                )
                self.send_header("X-Redirect-Hop", "first")
                self.end_headers()
            elif self.path == "/blocked-redirect":
                self.send_response(302)
                self.send_header("Location", "file:///gui-curl-nonexistent-test-file")
                self.end_headers()
            elif self.path == "/compressed":
                self.send_fixture_body(
                    200,
                    gzip.compress(b'{"uncompressed":true}'),
                    "application/json",
                    "gzip",
                )
            elif self.path == "/large":
                self.send_fixture_body(
                    200,
                    gzip.compress(b"a" * (2 * 1024 * 1024 + 1)),
                    "text/plain",
                    "gzip",
                )
            elif self.path == "/binary":
                self.send_fixture_body(200, b"\x00\xff\x80", "application/octet-stream")
            elif self.path == "/not-found":
                self.send_fixture_body(404, b"not here", "text/plain")
            elif self.path == "/closed":
                self.close_connection = True
            elif self.path.startswith("/echo"):
                self.send_echo_body()
            else:
                self.send_fixture_body(200, b'{"ok":true}', "application/json")

    def do_POST(self) -> None:
        """Echo a POST or instruct its client to request a result with GET.

        The redirect fixture exercises the HTTP 303 method change without
        performing any actions on the server.
        """
        if self.path == "/see-other":
            self.send_response(303)
            self.send_header("Location", "/echo")
            self.end_headers()
        else:
            self.send_echo_body()

    def do_PATCH(self) -> None:
        """Echo the PATCH without changing any fixture state.

        The echo lets the test check that an explicit verb and body reach the
        destination together.
        """
        self.send_echo_body()

    def do_HEAD(self) -> None:
        """Describe a fixture response without writing any body bytes.

        The length describes the hypothetical GET body, not a HEAD body.
        """
        self.send_response(200)
        self.send_header("Content-Length", "11")
        self.end_headers()

    def send_echo_body(self) -> None:
        """Show exactly what the fixture received in a JSON response.

        Method and path are strings, the body is decoded as UTF-8, and
        each selected header reports its matching values in wire order.
        """
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        result = {
            "method": self.command,
            "path": self.path,
            "body": body.decode("utf-8"),
            "custom": self.headers.get_all("X-Custom", []),
            "empty": self.headers.get_all("X-Empty", []),
            "content_type": self.headers.get("Content-Type"),
        }
        self.send_fixture_body(200, json.dumps(result).encode(), "application/json")

    def send_fixture_body(
        self, status: int, body: bytes, media_type: str, encoding: str | None = None
    ) -> None:
        """Send a fixed fixture body with byte length and repeated headers.

        The repeated headers let the client tests distinguish an ordered
        header list from a dictionary that discards duplicate fields.

        Args:
            status: HTTP status code to send.
            body: Response bytes to write without transformation.
            media_type: Value of the Content-Type response header.
            encoding: Optional Content-Encoding header value.
        """
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Repeat", "first")
        self.send_header("X-Repeat", "second")
        if encoding is not None:
            self.send_header("Content-Encoding", encoding)
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def run_test_server(server: ThreadingHTTPServer) -> Iterator[str]:
    """Run a loopback server until the test exits its context.

    A worker runs the server while tests use the address normally. The context
    stops the worker and closes its listener even when an assertion fails.

    Args:
        server: An already bound loopback HTTP server.

    Yields:
        The server URL including the port allocated by the operating system.
    """
    with server:
        worker = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


def create_fixture() -> ThreadingHTTPServer:
    """Allocate a private listener for HTTP fixture requests.

    Each test suite obtains a free port so parallel local runs do not conflict.

    Returns:
        A loopback listener ready to serve the fixture routes.
    """
    return ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
