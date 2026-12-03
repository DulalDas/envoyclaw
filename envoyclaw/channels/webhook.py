"""Inbound WhatsApp: webhook parsing for both routes, plus the HTTP
server that receives them. Parsing is separated from transport so it
is fully testable offline.

Cloud API webhook payload (Route B):
  {"entry": [{"changes": [{"value": {"messages": [
      {"from": "9198...", "type": "text", "text": {"body": "hi"}}]}}]}]}

WAHA webhook payload (Route A):
  {"event": "message", "payload": {"from": "9198...@c.us",
   "body": "hi", "fromMe": false}}

Standard library only.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def parse_cloud_payload(data):
    """Extract (sender, text) pairs from a Cloud API webhook body."""
    out = []
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                sender = msg.get("from", "")
                if msg.get("type") == "text":
                    text = msg.get("text", {}).get("body", "")
                else:
                    text = "[%s message]" % msg.get("type", "unknown")
                if sender:
                    out.append((sender, text))
    return out


def parse_waha_payload(data):
    """Extract (sender, text) pairs from a WAHA webhook body."""
    out = []
    if data.get("event") != "message":
        return out
    payload = data.get("payload", {})
    if payload.get("fromMe"):
        return out  # never answer ourselves
    sender = payload.get("from", "").split("@")[0]
    text = payload.get("body", "") or "[media message]"
    if sender:
        out.append((sender, text))
    return out


def verify_cloud_challenge(params, expected_token):
    """Meta webhook verification: returns the challenge or None."""
    if (params.get("hub.mode") == "subscribe"
            and params.get("hub.verify_token") == expected_token):
        return params.get("hub.challenge", "")
    return None


def make_handler(on_message, verify_token):
    """Build an HTTP handler class bound to a message callback.

    on_message(route, sender, text) is called for every parsed inbound
    message. route is "cloud" or "waha".
    """
    from urllib.parse import urlparse, parse_qs

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass  # quiet; the ledger is the audit trail

        def _json_body(self):
            length = int(self.headers.get("Content-Length", 0))
            try:
                return json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return {}

        def do_GET(self):
            query = parse_qs(urlparse(self.path).query)
            flat = {k: v[0] for k, v in query.items()}
            challenge = verify_cloud_challenge(flat, verify_token)
            if challenge is not None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(challenge.encode("utf-8"))
            else:
                self.send_response(403)
                self.end_headers()

        def do_POST(self):
            data = self._json_body()
            path = urlparse(self.path).path
            if path.endswith("/waha"):
                messages = parse_waha_payload(data)
                route = "waha"
            else:
                messages = parse_cloud_payload(data)
                route = "cloud"
            for sender, text in messages:
                on_message(route, sender, text)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

    return Handler


def serve(port, on_message, verify_token=""):
    """Run the webhook server (blocking)."""
    server = ThreadingHTTPServer(("0.0.0.0", port),
                                 make_handler(on_message, verify_token))
    server.serve_forever()
