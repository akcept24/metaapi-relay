#!/usr/bin/env python3
"""Trading relay: forwards signed requests from this server's network
to the trading bridge. Since 2026-11-16 the upstream is our own MT4
terminal bridge (container mt4-shadow on the coolify network); MetaApi
was retired after its subscription lapsed. UPSTREAM can be overridden
by env. Callers authenticate with X-Relay-Key. Request/response bodies
are never logged.
"""
import hmac
import json
import os
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = os.environ.get("UPSTREAM", "http://mt4-shadow:8080")
TOKEN = os.environ.get("METAAPI_TOKEN", "")
RELAY_KEY = os.environ.get("RELAY_KEY", "")
PORT = int(os.environ.get("PORT", "8080"))


MAX_REQUEST_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 20_000
ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect())


def allowed_path(path):
    if not isinstance(path, str) or not path.startswith("/users/current/accounts/"):
        return False
    parts = urlsplit(path)
    if parts.netloc or parts.scheme or parts.fragment:
        return False
    decoded = parts.path
    # Refuse ambiguous normalization rather than letting the upstream interpret it.
    for _ in range(2):
        next_path = unquote(decoded)
        if next_path == decoded:
            break
        decoded = next_path
    pieces = decoded.split("/")
    return (
        "%" not in decoded and "\\" not in decoded
        and all(ord(ch) >= 32 and ord(ch) != 127 for ch in decoded)
        and all(piece not in (".", "..") for piece in pieces)
        and pieces[:4] == ["", "users", "current", "accounts"]
        and len(pieces) > 4 and bool(pieces[4])
    )


def forward(method, path, body):
    data = None
    headers = {"auth-token": TOKEN}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
        import uuid

        headers["transaction-id"] = uuid.uuid4().hex
    req = urllib.request.Request(UPSTREAM + path, data=data, method=method, headers=headers)
    try:
        with OPENER.open(req, timeout=60) as resp:
            return resp.status, resp.read(MAX_RESPONSE_BYTES).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(MAX_RESPONSE_BYTES).decode("utf-8", "replace")
    except (OSError, ValueError):
        return 502, json.dumps({"relay_error": "upstream_unavailable"})


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, text):
        payload = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, json.dumps({"ok": True, "token_set": bool(TOKEN)}))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if self.path != "/call":
            self._send(404, json.dumps({"error": "not found"}))
            return
        provided_key = self.headers.get("X-Relay-Key", "").encode()
        if not RELAY_KEY or not hmac.compare_digest(provided_key, RELAY_KEY.encode()):
            self._send(401, json.dumps({"error": "unauthorized"}))
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1:
                raise ValueError("request required")
            if length > MAX_REQUEST_BYTES:
                self._send(413, json.dumps({"error": "body_too_large"}))
                return
            spec = json.loads(self.rfile.read(length))
            if not isinstance(spec, dict):
                raise ValueError("object required")
            method = spec.get("method")
            path = spec.get("path")
            if not isinstance(method, str) or method.upper() not in ALLOWED_METHODS or not allowed_path(path):
                raise ValueError("unsupported request")
        except (ValueError, OSError):
            self._send(400, json.dumps({"error": "invalid_request"}))
            return
        status, text = forward(method.upper(), path, spec.get("body"))
        print(f"relay {method.upper()} -> {status}", flush=True)
        self._send(200, json.dumps({"status": status, "body": text}))



if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
