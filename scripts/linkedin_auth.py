###سكريبت مستقل بتشغله مرة واحدة (أو عند تجديد الصلاحية) لعمل مصادقة OAuth مع LinkedIn واستخراج الـ Access Token عشان تحطه في .env.


"""Get a LinkedIn access token for the agent (run this on your own computer).

1. Create an app at https://www.linkedin.com/developers/apps
2. In the app's "Products" tab add "Share on LinkedIn" and
   "Sign In with LinkedIn using OpenID Connect".
3. In the "Auth" tab add this redirect URL:  http://localhost:8765/callback
4. Run:
       LINKEDIN_CLIENT_ID=... LINKEDIN_CLIENT_SECRET=... python scripts/linkedin_auth.py
5. Approve in the browser. The script prints LINKEDIN_ACCESS_TOKEN and
   LINKEDIN_AUTHOR_URN to put in your .env file.

Tokens last 60 days; run the script again when the bot tells you it expired.
"""

from __future__ import annotations

import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx

REDIRECT = "http://localhost:8765/callback"
SCOPES = "openid profile w_member_social"


def main() -> None:
    client_id = os.getenv("LINKEDIN_CLIENT_ID")
    client_secret = os.getenv("LINKEDIN_CLIENT_SECRET")
    if not client_id or not client_secret:
        sys.exit("Set LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET first.")

    state = secrets.token_urlsafe(16)
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"State mismatch, try again.")
                return
            if "error" in query:
                result["error"] = query.get("error_description", query["error"])[0]
            else:
                result["code"] = query["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Done, you can close this tab.</h2>".encode())
            done.set()

        def log_message(self, *args):
            pass

    server = HTTPServer(("localhost", 8765), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    url = "https://www.linkedin.com/oauth/v2/authorization?" + urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "state": state,
            "scope": SCOPES,
        }
    )
    print("Opening the browser. If it doesn't open, visit:\n" + url)
    webbrowser.open(url)
    done.wait(timeout=300)
    server.shutdown()

    if "error" in result or "code" not in result:
        sys.exit(f"Login failed: {result.get('error', 'timed out')}")

    resp = httpx.post(
        "https://www.linkedin.com/oauth/v2/accessToken",
        data={
            "grant_type": "authorization_code",
            "code": result["code"],
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        timeout=30,
    )
    resp.raise_for_status()
    token_data = resp.json()
    token = token_data["access_token"]
    days = int(token_data.get("expires_in", 0)) // 86400

    me = httpx.get(
        "https://api.linkedin.com/v2/userinfo",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    me.raise_for_status()
    info = me.json()

    print(f"\nLogged in as {info.get('name')}. Token valid for ~{days} days.\n")
    print("Add these to your .env:\n")
    print(f"LINKEDIN_ACCESS_TOKEN={token}")
    print(f"LINKEDIN_AUTHOR_URN=urn:li:person:{info['sub']}")


if __name__ == "__main__":
    main()
