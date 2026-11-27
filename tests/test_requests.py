"""Check the Python request contract against controlled HTTP responses."""

import base64
import json
import unittest

from gui_curl.request import parse_request
from gui_curl.transport import RequestTimeout, TransferError, send_request
from loopback_fixture import create_fixture, run_test_server


class RequestInputTests(unittest.TestCase):
    """Protect field validation and normalized request defaults.

    These tests cover cases that must be decided before the engine sends bytes.
    """

    def test_bad_scheme_raises_the_required_message(self) -> None:
        """Report a misspelled scheme exactly as the requirements specify.

        A curl error would not give the same guidance to the form.
        """
        for url in ("hddp://www.example.com/", "file:///tmp/test", "example.com"):
            with (
                self.subTest(url=url),
                self.assertRaisesRegex(ValueError, "^Prefix should be https or http$"),
            ):
                parse_request({"url": url})

    def test_preserve_target_port_and_encode_international_url(self) -> None:
        """Keep the explicit port and data while removing the fragment.

        This catches normalization that changes the destination or loses query text.
        """
        request = parse_request({"url": "HTTPS://例え.test:8443/日本?a=雪#preview"})
        self.assertEqual(
            request.url, "https://xn--r8jz45g.test:8443/%E6%97%A5%E6%9C%AC?a=%E9%9B%AA"
        )
        self.assertEqual(request.port, 8443)
        self.assertEqual(parse_request({"url": "http://[::1]"}).port, 80)
        self.assertEqual(parse_request({"url": "https://example.test"}).port, 443)

    def test_international_hostname_does_not_change_sharp_s_to_ss(self) -> None:
        """Keep the intended international domain when normalizing its URL.

        The ASCII spelling of this name must not point to a different host.
        """
        self.assertEqual(
            parse_request({"url": "https://faß.example/"}).url,
            "https://xn--fa-hia.example/",
        )

    def test_reject_invalid_shape_and_values(self) -> None:
        """Reject ambiguous request framing and other invalid browser data.

        These inputs should not proceed to curl even if it accepts some of them.
        """
        valid_url = "http://example.test"
        for invalid in (
            [],
            {"url": "http://"},
            {"url": "http://user:pw@example.test"},
            {"url": "http://example.test:0"},
            {"url": "http://example.test:"},
            {"url": "http://exam\tple.test"},
            {"url": valid_url, "method": "BAD METHOD"},
            {"url": valid_url, "method": "HEAD", "body": "text"},
            {"url": valid_url, "headers": [{"name": "X-Test", "value": "bad\nvalue"}]},
            {
                "url": valid_url,
                "headers": [{"name": "Transfer-Encoding", "value": "chunked"}],
            },
            {"url": valid_url, "headers": [{"name": "CONTENT-LENGTH", "value": "1"}]},
            {"url": valid_url, "headers": [{"name": "X-Test", "value": None}]},
            {"url": valid_url, "body": "\udcff"},
            {"url": valid_url, "body": "雪" * 350_000},
            {"url": valid_url, "timeout_seconds": True},
            {"url": valid_url, "timeout_seconds": float("nan")},
            {"url": valid_url, "timeout_seconds": 0},
            {"url": valid_url, "follow_redirects": "yes"},
            {"url": valid_url, "unexpected": "key"},
        ):
            with self.subTest(
                case=list(invalid) if isinstance(invalid, dict) else invalid
            ):
                with self.assertRaises(ValueError):
                    parse_request(invalid)


class TransportTests(unittest.TestCase):
    """Exercise libcurl with one local HTTP fixture for the suite.

    The fixture receives actual network bytes, so these tests can check HTTP
    methods, response ordering, byte limits, and completed connection timing.
    """

    @classmethod
    def setUpClass(cls) -> None:
        """Start a loopback service for these transfer tests.

        The unittest cleanup closes the server after the final test.
        """
        cls.base_url = cls.enterClassContext(run_test_server(create_fixture()))

    def test_get_reports_status_headers_and_connection_time(self) -> None:
        """Return JSON bytes, repeat headers, and the measured TCP time.

        A missing timing value or collapsed headers would lose information.
        """
        response = send_request(parse_request({"url": self.base_url + "/json"}))
        self.assertEqual(response["status"], 200)
        self.assertEqual(base64.b64decode(response["body_base64"]), b'{"ok":true}')
        repeats = [
            item["value"] for item in response["headers"] if item["name"] == "X-Repeat"
        ]
        self.assertEqual(repeats, ["first", "second"])
        self.assertIsNotNone(response["tcp_latency_ms"])
        self.assertGreaterEqual(response["tcp_latency_ms"], 0)
        self.assertGreaterEqual(response["elapsed_ms"], response["tcp_latency_ms"])

    def test_send_explicit_utf8_body_and_headers_for_multiple_methods(self) -> None:
        """Show that GET, POST, and PATCH deliver the given body unchanged.

        This catches curl choosing POST simply because the user provided a body.
        """
        for method in ("GET", "POST", "PATCH"):
            with self.subTest(method=method):
                response = send_request(
                    parse_request(
                        {
                            "url": self.base_url + "/echo?q=a%2Bb",
                            "method": method,
                            "headers": [
                                {"name": "Content-Type", "value": "application/json"},
                                {"name": "X-Custom", "value": "one"},
                                {"name": "X-Custom", "value": "two"},
                                {"name": "X-Empty", "value": ""},
                            ],
                            "body": '{"message":"雪"}',
                        }
                    )
                )
                self.assertEqual(
                    json.loads(base64.b64decode(response["body_base64"])),
                    {
                        "method": method,
                        "path": "/echo?q=a%2Bb",
                        "body": '{"message":"雪"}',
                        "custom": ["one", "two"],
                        "empty": [""],
                        "content_type": "application/json",
                    },
                )

    def test_non_success_status_and_empty_head_are_valid_responses(self) -> None:
        """Keep a 404 body and accept a HEAD with a nonzero advertised length.

        Neither status handling nor response length should turn these into errors.
        """
        response = send_request(parse_request({"url": self.base_url + "/not-found"}))
        self.assertEqual(response["status"], 404)
        self.assertEqual(base64.b64decode(response["body_base64"]), b"not here")
        response = send_request(parse_request({"url": self.base_url, "method": "HEAD"}))
        self.assertEqual((response["status"], response["body_base64"]), (200, ""))

    def test_redirects_are_optional_and_retain_only_final_headers(self) -> None:
        """Follow a redirect only when asked and report the final HTTP response.

        The intermediate header cannot be mistaken for a header at the destination.
        """
        url = self.base_url + "/redirect"
        initial = send_request(parse_request({"url": url}))
        final = send_request(parse_request({"url": url, "follow_redirects": True}))
        self.assertEqual(
            (initial["status"], initial["url"], initial["redirect_count"]),
            (302, url, 0),
        )
        self.assertEqual(
            (final["status"], final["url"], final["redirect_count"]),
            (200, self.base_url + "/json", 1),
        )
        self.assertNotIn("X-Redirect-Hop", [item["name"] for item in final["headers"]])

    def test_303_uses_get_and_does_not_forward_original_body(self) -> None:
        """Respect the destination method for a POST redirected by HTTP 303.

        Resending the original custom body could do something the user did not expect.
        """
        response = send_request(
            parse_request(
                {
                    "url": self.base_url + "/see-other",
                    "method": "POST",
                    "body": "original",
                    "follow_redirects": True,
                }
            )
        )
        echoed = json.loads(base64.b64decode(response["body_base64"]))
        self.assertEqual((echoed["method"], echoed["body"]), ("GET", ""))

    def test_redirect_cannot_change_to_a_non_http_protocol(self) -> None:
        """Keep the HTTP protocol boundary when a destination sends a redirect.

        The engine should report the received 302, not attempt a local file read.
        """
        with self.assertRaises(TransferError) as caught:
            send_request(
                parse_request(
                    {
                        "url": self.base_url + "/blocked-redirect",
                        "follow_redirects": True,
                    }
                )
            )
        self.assertEqual(
            (caught.exception.code, caught.exception.status), ("transfer_error", 302)
        )

    def test_failed_redirect_does_not_report_mixed_connection_times(self) -> None:
        """Omit TCP timing when a later hop does not yield a response.

        The total phase timings may account for different sets of hops.
        """
        with self.assertRaises(TransferError) as caught:
            send_request(
                parse_request(
                    {
                        "url": self.base_url + "/redirect-to-closed",
                        "follow_redirects": True,
                    }
                )
            )
        self.assertIsNone(caught.exception.tcp_latency_ms)

    def test_timeout_details_distinguish_status_received_from_no_status(self) -> None:
        """Keep target details and never invent a remote HTTP status.

        Two fixtures halt at different stages of the same timeout limit.
        """
        for route, expected_status in (("/slow", None), ("/slow-body", 202)):
            url = self.base_url + route
            request = parse_request({"url": url, "timeout_seconds": 0.2})
            with self.subTest(route=route), self.assertRaises(RequestTimeout) as caught:
                send_request(request)
            error = caught.exception
            self.assertIsInstance(error, TimeoutError)
            self.assertEqual(
                (error.timeout_seconds, error.url, error.port, error.status),
                (0.2, url, int(self.base_url.rsplit(":", 1)[1]), expected_status),
            )
            self.assertIn("0.2", str(error))

    def test_compressed_and_binary_bodies_and_the_decoded_size_limit(self) -> None:
        """Return full small bodies but stop a compressed response that expands too far.

        Limiting compressed bytes alone would allow the large fixture through.
        """
        for route, expected in (
            ("/compressed", b'{"uncompressed":true}'),
            ("/binary", b"\x00\xff\x80"),
        ):
            response = send_request(parse_request({"url": self.base_url + route}))
            self.assertEqual(base64.b64decode(response["body_base64"]), expected)
        with self.assertRaises(TransferError) as caught:
            send_request(parse_request({"url": self.base_url + "/large"}))
        self.assertEqual(
            (caught.exception.code, caught.exception.status), ("response_limit", 200)
        )

    def test_connection_closed_without_status_reports_transport_failure(self) -> None:
        """Distinguish a connection with no HTTP response from a remote HTTP error.

        The fixture actively closes the established connection without a response.
        """
        with self.assertRaises(TransferError) as caught:
            send_request(parse_request({"url": self.base_url + "/closed"}))
        self.assertEqual(caught.exception.code, "transfer_error")
        self.assertIsNone(caught.exception.status)
        self.assertIsNotNone(caught.exception.tcp_latency_ms)
