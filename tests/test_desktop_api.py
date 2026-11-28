"""Check the desktop bridge's request contract without a graphical session."""

from base64 import b64decode
import json
from threading import Event, Timer
import unittest

from gui_curl.desktop_api import execute_request
from loopback_fixture import create_fixture, run_test_server


class DesktopRequestTests(unittest.TestCase):
    """Send desktop messages through the real HTTP engine.

    A local fixture supplies status and body bytes without a public network.
    """

    @classmethod
    def setUpClass(cls) -> None:
        """Start the loopback target for the bridge tests.

        The unittest cleanup stops it after the last test.
        """
        cls.target = cls.enterClassContext(run_test_server(create_fixture()))

    def test_returns_remote_http_errors_for_display(self) -> None:
        """Keep the body and status of a completed request with status 404.

        The Vue result should not confuse a remote HTTP error with a failed transfer.
        """
        outcome = execute_request(
            json.dumps({"url": self.target + "/not-found"}), Event()
        )
        self.assertTrue(outcome["ok"])
        self.assertEqual(outcome["response"]["status"], 404)
        self.assertEqual(b64decode(outcome["response"]["body_base64"]), b"not here")

    def test_preserves_timeout_details(self) -> None:
        """Return the target's status when the body arrives too late.

        The desktop interface uses the same timeout details as the HTTP engine.
        """
        url = self.target + "/slow-body"
        outcome = execute_request(
            json.dumps({"url": url, "timeout_seconds": 0.2}), Event()
        )
        self.assertFalse(outcome["ok"])
        self.assertEqual(
            outcome["error"],
            {
                "code": "timeout",
                "message": "The request timed out.",
                "url": url,
                "port": int(self.target.rsplit(":", 1)[1]),
                "status": 202,
                "timeout_seconds": 0.2,
            },
        )

    def test_rejects_oversize_malformed_and_invalid_request_messages(self) -> None:
        """Reject bad bridge messages before attempting any network activity.

        The renderer receives a useful message even when JSON cannot be parsed.
        """
        for text, expected in (
            ("{", "Send a valid UTF-8 JSON object."),
            ('{"url":"hddp://www.example.com/"}', "Prefix should be https or http"),
            (" " * (7 * 1024 * 1024 + 1), "The JSON request exceeds 7 MiB."),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(
                    execute_request(text, Event()),
                    {
                        "ok": False,
                        "error": {"code": "invalid_request", "message": expected},
                    },
                )

    def test_closing_cancels_the_pending_transfer(self) -> None:
        """Return cancellation instead of success when the window closes mid-request.

        The fixture waits long enough for the cancellation event to reach libcurl.
        """
        cancelled = Event()
        timer = Timer(0.08, cancelled.set)
        timer.start()
        try:
            outcome = execute_request(
                json.dumps({"url": self.target + "/slow"}), cancelled
            )
        finally:
            timer.cancel()
            timer.join()
        self.assertFalse(outcome["ok"])
        self.assertEqual(outcome["error"]["code"], "cancelled")
