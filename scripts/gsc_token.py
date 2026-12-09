#!/usr/bin/env python3
"""One-time helper: get a read-only Search Console refresh token.

Run on your own computer (needs a browser), not on the server:
  python3 scripts/gsc_token.py CLIENT_ID CLIENT_SECRET
It opens Google's consent page, catches the redirect on 127.0.0.1 and
prints the refresh token. Nothing is stored or sent anywhere else.
Standard library only.
"""
import http.server
import json
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    cid, secret = argv[1], argv[2]
    box = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            box["code"] = (q.get("code") or [""])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab.")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = "http://127.0.0.1:%d" % srv.server_port
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + \
        urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": redirect,
            "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent"})
    print("Open this if the browser does not start:\n" + url)
    webbrowser.open(url)
    t = threading.Thread(target=srv.handle_request)
    t.start()
    t.join(300)
    if not box.get("code"):
        print("No authorisation received.")
        return 1
    data = urllib.parse.urlencode({
        "code": box["code"], "client_id": cid, "client_secret": secret,
        "redirect_uri": redirect, "grant_type": "authorization_code"}
    ).encode()
    with urllib.request.urlopen(urllib.request.Request(
            "https://oauth2.googleapis.com/token", data=data)) as r:
        tok = json.loads(r.read().decode())
    if not tok.get("refresh_token"):
        print("Google gave no refresh token; retry.")
        return 1
    print("\nENVOYCLAW_GSC_REFRESH_TOKEN=" + tok["refresh_token"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
