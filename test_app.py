import io
import json
import unittest
from unittest.mock import patch

import app


class RelaySafety(unittest.TestCase):
    def test_account_path_supports_query(self):
        self.assertTrue(app.allowed_path("/users/current/accounts/sample/orders?limit=5"))
        self.assertFalse(app.allowed_path("/health"))
        self.assertFalse(app.allowed_path(None))

    def test_redirects_are_not_followed(self):
        self.assertIsNone(app.NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.test/"))

    def test_health_does_not_use_request_forwarder(self):
        handler = app.Handler.__new__(app.Handler)
        handler.path = "/health"
        results = []
        handler._send = lambda code, body: results.append((code, json.loads(body)))
        handler.do_GET()
        self.assertEqual(results[0][0], 200)
        self.assertTrue(results[0][1]["ok"])

    def test_oversized_request_is_refused_before_read_or_forward(self):
        handler = app.Handler.__new__(app.Handler)
        handler.path = "/call"
        handler.headers = {"X-Relay-Key": "test-key", "Content-Length": str(app.MAX_REQUEST_BYTES + 1)}
        handler.rfile = io.BytesIO()
        results = []
        handler._send = lambda code, body: results.append((code, json.loads(body)))
        with patch.object(app, "RELAY_KEY", "test-key"), patch.object(app, "forward") as forward:
            handler.do_POST()
            forward.assert_not_called()
        self.assertEqual(results[0][0], 413)
        self.assertEqual(handler.rfile.tell(), 0)

    def test_upstream_transport_error_returns_generic_message(self):
        with patch.object(app.OPENER, "open", side_effect=OSError("private detail")):
            code, body = app.forward("GET", "/users/current/accounts/sample", None)
        self.assertEqual(code, 502)
        self.assertEqual(json.loads(body), {"relay_error": "upstream_unavailable"})
