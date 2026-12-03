# WhatsApp setup: both routes

EnvoyClaw supports two ways to talk to your Envoy over WhatsApp. Pick
one; you can switch later by changing `config.json` and restarting.

## Route B: Meta WhatsApp Business Cloud API (official)

**Trade-offs:** no ban risk; real setup work; not unlimited-free.

Since Meta's 2026-10-01 pricing change, each business number gets
1,000 free *service* messages per month (service = replies inside the
24-hour customer service window that your own message opens). Beyond
that, Meta's per-message rates apply. Messages you want the Envoy to
start *outside* a window (proactive check-ins) require pre-approved
templates, which are billed per message. For personal use — you message
first, the Envoy replies — 1,000/month is often enough.

Setup:

1. Create a Meta developer account and an app at
   <https://developers.facebook.com/>, add the **WhatsApp** product.
2. Get a test number or register your own business number; note the
   **Phone Number ID** and generate an access token.
3. Set environment variables on the machine running envoyd:

   ```bash
   export WA_PHONE_NUMBER_ID="1234567890"
   export WA_CLOUD_TOKEN="EAAG..."
   ```

4. In `~/.envoyclaw/config.json` set:

   ```json
   {"whatsapp": {"route": "cloud_api"}}
   ```

5. Run `python3 -m envoyclaw run --port 8080 --verify-token SOMETHING`
   on a machine Meta can reach (a VPS, or a tunnel such as
   `cloudflared` for testing).
6. In the Meta app's webhook settings, subscribe the callback URL
   `https://YOUR-HOST/webhook` with the same verify token.
7. `python3 -m envoyclaw pair +91XXXXXXXXXX` so your number is an
   owner. Message the business number; try `status`.

## Route A: WAHA sidecar (unofficial, free software)

[WAHA](https://waha.devlike.pro/) (Apache-2.0) runs WhatsApp Web in
Docker and exposes an HTTP API; all features are in the free image
since 2026.6.1.

**Trade-offs:** zero Meta setup and no per-message fees, but it links
your number as a WhatsApp Web device, which Meta does not authorize
for automation. **Your number can be restricted or banned.** Use a
secondary number if that risk matters to you; keep volume low and
human-paced. There is no public data showing one unofficial library is
safer than another.

Setup:

1. Run WAHA on the same machine (or network) as envoyd:

   ```bash
   docker run -d -p 3000:3000 --name waha devlikeapro/waha
   ```

2. Open WAHA's dashboard, start a session, scan the QR code with the
   WhatsApp app (linked devices).
3. Point WAHA's webhook at envoyd: `http://localhost:8080/webhook/waha`.
4. Optionally set `WAHA_URL`, `WAHA_SESSION`, `WAHA_API_KEY` in the
   environment (defaults: `http://localhost:3000`, `default`, none).
5. In `~/.envoyclaw/config.json` set:

   ```json
   {"whatsapp": {"route": "waha"}}
   ```

6. `python3 -m envoyclaw run --port 8080`, then
   `python3 -m envoyclaw pair +91XXXXXXXXXX`.

## No WhatsApp yet?

`python3 -m envoyclaw chat` gives you the same brain in your terminal
with zero setup. Every feature except actual WhatsApp delivery works.
