"""Verify the local browser API and how it serves the built interface."""

import base64
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

from gui_curl.server import create_server
from loopback_fixture import create_fixture, run_test_server


class LocalServiceTests(unittest.TestCase):
    """Send real browser-style requests to the loopback listener.

    The tests use a small substitute build so backend checks do not need Node.
    Requests that pass the service boundary reach a real local HTTP fixture.
    """

    @classmethod
    def setUpClass(cls) -> None:
        """Start the local service and its independent HTTP destination fixture.

        The temporary build directory and both listeners close at suite teardown.
        """
        assets = Path(cls.enterClassContext(TemporaryDirectory()))
        (assets / "index.html").write_text("<title>GUI Curl</title>", encoding="utf-8")
        (assets / "assets").mkdir()
        (assets / "assets" / "preview.js").write_text(
            "console.log('fixture')", encoding="utf-8"
        )
        cls.assets = assets
        cls.origin = cls.enterClassContext(run_test_server(create_server(0, assets)))
        cls.target = cls.enterClassContext(run_test_server(create_fixture()))

    def call_local_service(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        """Make one loopback HTTP call and read its response without a proxy.

        Each test owns and closes this connection, so one request cannot leave
        state that alters the next one.

        Args:
            method: The local HTTP method, such as GET or POST.
            path: The local service path, starting with a slash.
            body: Optional request bytes; None omits a body.
            headers: Optional mapping of string header names to string values.

        Returns:
            Local HTTP status, mapping of lowercased response header names to
            text values, and the unchanged response body bytes, in that order.
        """
        connection = HTTPConnection("127.0.0.1", urlsplit(self.origin).port, timeout=4)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return (
                response.status,
                {k.lower(): v for k, v in response.getheaders()},
                response.read(),
            )
        finally:
            connection.close()

    def post_request(self, payload: object) -> tuple[int, dict]:
        """Send the same JSON envelope that the browser submits.

        The exact Origin header distinguishes this request from another site.

        Args:
            payload: Any JSON-compatible object. Valid requests require a string
                `url`; tested optional fields are string `method` and `body`,
                and numeric `timeout_seconds`.

        Returns:
            Local HTTP status and parsed JSON dictionary. A success has target
            status, URL, headers, timings, body_base64, and redirect_count.
            A failure has string code/message and can include target details.
        """
        status, _, content = self.call_local_service(
            "POST",
            "/api/request",
            json.dumps(payload).encode("utf-8"),
            {"Content-Type": "application/json", "Origin": self.origin},
        )
        return status, json.loads(content)

    def test_returns_remote_not_found_as_a_readable_response(self) -> None:
        """Treat a remote 404 as data instead of losing it at the local boundary.

        The browser should be able to inspect the target's error body.
        """
        local_status, result = self.post_request({"url": self.target + "/not-found"})
        self.assertEqual((local_status, result["status"]), (200, 404))
        self.assertEqual(base64.b64decode(result["body_base64"]), b"not here")

    def test_second_instance_cannot_take_the_first_instances_port(self) -> None:
        """Reject a fixed port already owned by the running application.

        The second launch must not share a listener with the first one.
        """
        with (
            self.assertRaises(OSError),
            create_server(urlsplit(self.origin).port, self.assets),
        ):
            pass

    def test_timeout_has_separate_local_status_and_remote_details(self) -> None:
        """Keep the target's 202 separate from the local 504 timeout.

        A remote status does not mean the body arrived on time.
        """
        url = self.target + "/slow-body"
        local_status, result = self.post_request({"url": url, "timeout_seconds": 0.2})
        self.assertEqual(local_status, 504)
        self.assertEqual(result["code"], "timeout")
        self.assertEqual(
            (
                result["url"],
                result["port"],
                result["status"],
                result["timeout_seconds"],
            ),
            (url, urlsplit(url).port, 202, 0.2),
        )

    def test_invalid_url_returns_the_required_message(self) -> None:
        """Carry the invalid scheme message through to the browser unchanged.

        The app does not perform an outbound request for invalid input.
        """
        local_status, result = self.post_request({"url": "hddp://www.example.com/"})
        self.assertEqual(
            (local_status, result["code"], result["message"]),
            (400, "invalid_request", "Prefix should be https or http"),
        )

    def test_cross_origin_and_mismatched_host_are_rejected(self) -> None:
        """Deny another website access to the request relay.

        Neither a missing Origin nor a wrong Host may reach the transport.
        """
        for headers in (
            {},
            {"Origin": "https://unrelated.invalid"},
            {"Origin": self.origin, "Host": "unrelated.invalid"},
        ):
            with self.subTest(headers=headers):
                status, response_headers, _ = self.call_local_service(
                    "POST",
                    "/api/request",
                    b"{}",
                    {"Content-Type": "application/json", **headers},
                )
                self.assertEqual(status, 403)
                self.assertNotIn("access-control-allow-origin", response_headers)

    def test_checks_json_media_type_size_and_parse_errors(self) -> None:
        """Reject invalid request envelopes by the reason that prevents them being read.

        The oversized case never sends its promised body bytes.
        """
        for body, overrides, expected in (
            (b"{}", {"Content-Type": "text/plain"}, 415),
            (b"{", {}, 400),
            (b"[]", {}, 400),
            (b"", {"Content-Length": "7340033"}, 413),
            (b"", {"Transfer-Encoding": "chunked", "Content-Length": "0"}, 400),
        ):
            with self.subTest(expected=expected, overrides=overrides):
                status, _, _ = self.call_local_service(
                    "POST",
                    "/api/request",
                    body,
                    {
                        "Origin": self.origin,
                        "Content-Type": "application/json",
                        **overrides,
                    },
                )
                self.assertEqual(status, expected)

    def test_only_serves_project_assets_and_sets_browser_protections(self) -> None:
        """Serve the compiled app without granting access to arbitrary files.

        The browser may load this server's script but cannot embed the app.
        """
        status, headers, body = self.call_local_service("GET", "/")
        self.assertEqual((status, body), (200, b"<title>GUI Curl</title>"))
        self.assertIn("frame-ancestors 'none'", headers["content-security-policy"])
        self.assertEqual(headers["cache-control"], "no-store")
        status, headers, body = self.call_local_service("GET", "/assets/preview.js")
        self.assertEqual((status, body), (200, b"console.log('fixture')"))
        self.assertTrue(headers["content-type"].startswith("text/javascript"))
        for path in (
            "/assets/../index.html",
            "/assets/",
            "/does-not-exist",
            "/assets/missing.css",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.call_local_service("GET", path)[0], 404)
