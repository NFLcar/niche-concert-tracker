import base64
import os
import requests

# Read from environment variables (set them locally; do not paste secrets in chat)
CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
REDIRECT_URI = os.getenv("SPOTIFY_REDIRECT_URI", "https://nflcar.github.io/callback").strip()
CODE = os.getenv("SPOTIFY_AUTH_CODE", "").strip()

if not (CLIENT_ID and CLIENT_SECRET and CODE):
    raise SystemExit("Missing SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET or SPOTIFY_AUTH_CODE")


def main():
    token_url = "https://accounts.spotify.com/api/token"
    auth_header = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()

    data = {
        "grant_type": "authorization_code",
        "code": CODE,
        "redirect_uri": REDIRECT_URI,
    }

    headers = {
        "Authorization": f"Basic {auth_header}",
        "Content-Type": "application/x-www-form-urlencoded",
    }

    resp = requests.post(token_url, data=data, headers=headers)
    if not resp.ok:
        raise SystemExit(f"Token exchange failed ({resp.status_code}): {resp.text[:300]}")
    resp.raise_for_status()
    tokens = resp.json()

    print("Access token:")
    print(tokens["access_token"])
    print("\nRefresh token (use this in GitHub Secrets):")
    print(tokens["refresh_token"])


if __name__ == "__main__":
    main()
