import base64
import hashlib
import http.server
import json
import secrets
import sys
import urllib.parse
import webbrowser

import requests

# Quyền quản lý video của kênh: upload (videos.insert) và hẹn giờ đăng (videos.update)
SCOPE = "https://www.googleapis.com/auth/youtube"


def main() -> None:
    """Chạy 1 lần trên máy cá nhân để lấy refresh token cho GitHub secret YOUTUBE_REFRESH_TOKEN.
    Cách dùng: python -m pipeline.youtube_auth <file client_secret_*.json tải từ Google Cloud (OAuth client loại Desktop app)>"""
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m pipeline.youtube_auth <client_secret.json>")
    with open(sys.argv[1], encoding="utf-8") as f:
        client = json.load(f)["installed"]

    code_holder: dict[str, str] = {}
    state = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("state", [""])[0] == state and "code" in query:
                code_holder["code"] = query["code"][0]
                body = "Done. You can close this tab and go back to the terminal."
            elif "error" in query:
                body = f"Authorization failed: {query['error'][0]}"
                code_holder["error"] = body
            else:
                # Request khác của trình duyệt (favicon...) thì bỏ qua, chờ tiếp
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    # Google cho OAuth client loại Desktop app quay về 127.0.0.1 với cổng bất kỳ
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect_uri = f"http://127.0.0.1:{server.server_port}"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
        {
            "client_id": client["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    print("Sign in with the Google account that owns the YouTube channel:\n" + auth_url)
    webbrowser.open(auth_url)
    while "code" not in code_holder and "error" not in code_holder:
        server.handle_request()
    if "error" in code_holder:
        sys.exit(code_holder["error"])

    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "code": code_holder["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        },
        timeout=30,
    )
    if not resp.ok:
        sys.exit(f"Token exchange failed: HTTP {resp.status_code} {resp.text[:500]}")
    refresh_token = resp.json().get("refresh_token")
    if not refresh_token:
        sys.exit("Google returned no refresh token; remove the app at https://myaccount.google.com/permissions and run again")
    print(
        "\nSet these three GitHub secrets (gh secret set <NAME>, then paste the value). Never paste them into a chat.\n"
        f"YOUTUBE_CLIENT_ID      {client['client_id']}\n"
        f"YOUTUBE_CLIENT_SECRET  {client['client_secret']}\n"
        f"YOUTUBE_REFRESH_TOKEN  {refresh_token}"
    )


if __name__ == "__main__":
    main()
