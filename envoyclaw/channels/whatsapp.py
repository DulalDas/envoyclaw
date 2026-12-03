"""WhatsApp senders for both supported routes.

Route B - Cloud API (official, no ban risk):
  Meta's WhatsApp Business Platform. Sending is one HTTPS POST with an
  access token from env. Replies inside the 24-hour customer service
  window use free-form messages; since 2026-10-01 the first 1,000
  service messages per month per number are free, then Meta's
  per-message rates apply. Proactive messages outside the window need
  approved templates (paid). See docs/whatsapp-setup.md.

Route A - WAHA sidecar (free software, ban risk):
  WAHA (WhatsApp HTTP API, Apache-2.0) runs in Docker and links a
  personal number as a WhatsApp Web device. Unofficial: Meta can
  restrict numbers used this way. README says so plainly.

Keys and tokens come from environment variables, never from files in
this repo. Standard library only.
"""

import json
import os
import urllib.error
import urllib.request

GRAPH_API_VERSION = "v21.0"


class SendError(Exception):
    pass


class CloudAPISender:
    """Route B: send via Meta's WhatsApp Business Cloud API."""

    def __init__(self, phone_number_id=None, token=None):
        self.phone_number_id = phone_number_id or os.environ.get(
            "WA_PHONE_NUMBER_ID", "")
        self.token = token or os.environ.get("WA_CLOUD_TOKEN", "")
        if not self.phone_number_id or not self.token:
            raise SendError("Cloud API needs WA_PHONE_NUMBER_ID and"
                            " WA_CLOUD_TOKEN in the environment")

    def send(self, to_number, text):
        url = ("https://graph.facebook.com/%s/%s/messages"
               % (GRAPH_API_VERSION, self.phone_number_id))
        body = json.dumps({
            "messaging_product": "whatsapp",
            "to": to_number.lstrip("+"),
            "type": "text",
            "text": {"body": text[:4096]},
        }).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.token,
            })
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise SendError("Cloud API HTTP %s" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise SendError("Cloud API: %s" % e)


class WAHASender:
    """Route A: send via a WAHA sidecar (unofficial, ban risk)."""

    def __init__(self, base_url=None, session=None, api_key=None):
        self.base_url = (base_url or os.environ.get(
            "WAHA_URL", "http://localhost:3000")).rstrip("/")
        self.session = session or os.environ.get("WAHA_SESSION",
                                                 "default")
        self.api_key = api_key or os.environ.get("WAHA_API_KEY", "")

    def send(self, to_number, text):
        url = "%s/api/sendText" % self.base_url
        body = json.dumps({
            "chatId": "%s@c.us" % to_number.lstrip("+"),
            "text": text[:4096],
            "session": self.session,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise SendError("WAHA HTTP %s" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise SendError("WAHA: %s" % e)


def sender_from_config(cfg):
    """Build the sender for the configured route."""
    route = (cfg.get("whatsapp") or {}).get("route", "cloud_api")
    if route == "waha":
        return WAHASender()
    return CloudAPISender()
