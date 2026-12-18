"""One-time browser OAuth 2.0 helper to authorize YouTube Shorts uploads."""

from __future__ import annotations

import http.server
import json
import os
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from publishers.youtube_publisher import TOKEN_URL, _load_client_creds

BASE_DIR = Path(__file__).resolve().parent
SCOPE = "https://www.googleapis.com/auth/youtube.upload"
REDIRECT_PORT = 8765
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"


def main() -> None:
    secrets_path = BASE_DIR / os.getenv("YT_CLIENT_SECRETS", "client_secrets.json")
    token_path = BASE_DIR / os.getenv("YT_TOKEN_FILE", "data/youtube_token.json")
    if not secrets_path.exists():
        raise SystemExit(
            f"Missing {secrets_path}.\n"
            "Download a Desktop App OAuth client JSON from Google Cloud Console and save it as client_secrets.json."
        )

    client_id, client_secret = _load_client_creds(secrets_path)
    result: dict = {"code": None, "error": None}
    done = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(204)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs:
                result["code"] = qs["code"][0]
                msg = b"<h2>YouTube authorization complete! You can close this tab and return to your terminal.</h2>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(msg)
                done.set()
            elif "error" in qs:
                result["error"] = qs["error"][0]
                msg = f"<h2>Authorization failed: {result['error']}</h2>".encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(msg)
                done.set()
            else:
                self.send_response(400)
                self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    class _ReusableHTTPServer(http.server.HTTPServer):
        allow_reuse_address = True

    server = _ReusableHTTPServer(("127.0.0.1", REDIRECT_PORT), _CallbackHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    auth_params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{auth_params}"
    print("Opening Google authorization in your browser...")
    print(f"If it doesn't open automatically, visit:\n{auth_url}\n")
    webbrowser.open(auth_url)

    done.wait(timeout=180)
    server.shutdown()
    if result["error"] or not result["code"]:
        raise SystemExit(f"OAuth authorization did not succeed: {result['error'] or 'timed out'}")

    body = urllib.parse.urlencode(
        {
            "code": result["code"],
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        tok = json.loads(resp.read().decode("utf-8"))

    refresh = tok.get("refresh_token")
    if not refresh:
        raise SystemExit(f"No refresh_token returned by Google: {tok}")

    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(
        json.dumps(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh,
                "scope": SCOPE,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"SUCCESS: Saved YouTube refresh token to {token_path}")


if __name__ == "__main__":
    main()
