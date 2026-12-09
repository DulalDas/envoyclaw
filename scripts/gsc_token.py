#!/usr/bin/env python3
"""One-time helper: get a read-only Search Console refresh token.

Two ways, both use a Google "Desktop app" OAuth client.

A) On a computer with a browser:
  python3 scripts/gsc_token.py CLIENT_ID CLIENT_SECRET

B) Phone only, run from the server in two steps:
  python3 scripts/gsc_token.py url CLIENT_ID
     prints a consent link. Open it on the phone and sign in. The
     browser then lands on a page that fails to load (http://127.0.0.1...
     "can't connect"): that is expected. Copy the full address from the
     address bar (it contains code=...) and send it back.
  python3 scripts/gsc_token.py exchange CLIENT_ID CLIENT_SECRET "<pasted address or code>"
     prints the refresh token. The code works once and expires in
     minutes, so do step 2 right after step 1.

Nothing is stored or sent anywhere except Google.
Standard library only.
"""
import http.server
import json
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"


MANUAL_REDIRECT = "http://127.0.0.1:8765"


def auth_url(cid, redirect):
    return "https://accounts.google.com/o/oauth2/v2/auth?" + \
        urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": redirect,
            "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent"})


def extract_code(pasted):
    pasted = pasted.strip()
    if "code=" in pasted:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query)
        if not q:  # fragment-less paste like "code=...&scope=..."
            q = urllib.parse.parse_qs(pasted)
        return (q.get("code") or [""])[0]
    return pasted


def exchange(cid, secret, code, redirect):
    data = urllib.parse.urlencode({
        "code": code, "client_id": cid, "client_secret": secret,
        "redirect_uri": redirect, "grant_type": "authorization_code"}
    ).encode()
    with urllib.request.urlopen(urllib.request.Request(
            "https://oauth2.googleapis.com/token", data=data)) as r:
        return json.loads(r.read().decode())


def main(argv):
    if len(argv) == 3 and argv[1] == "url":
        print(auth_url(argv[2], MANUAL_REDIRECT))
        return 0
    if len(argv) == 5 and argv[1] == "exchange":
        try:
            tok = exchange(argv[2], argv[3], extract_code(argv[4]),
                           MANUAL_REDIRECT)
        except urllib.error.HTTPError as e:
            print("Google refused the code (HTTP %d). It is single-use and "
                  "short-lived: run 'url' again and retry quickly." % e.code)
            return 1
        if not tok.get("refresh_token"):
            print("Google gave no refresh token; run 'url' again.")
            return 1
        print("ENVOYCLAW_GSC_REFRESH_TOKEN=" + tok["refresh_token"])
        return 0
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
