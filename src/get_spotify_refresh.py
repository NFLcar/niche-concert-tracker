"""Exchange a Spotify authorization code for a refresh token.

Local use: writes the refresh token to a git-ignored file.
GitHub Actions use: when GITHUB_REPOSITORY is set, stores it directly as the
SPOTIFY_REFRESH_TOKEN repository secret using a fine-grained token with
Secrets read/write access (GH_SECRETS_PAT). The token is never printed.
"""

import base64
import os
import re
from pathlib import Path
from typing import Optional, Tuple

import requests

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / ".spotify_refresh_token"
DEFAULT_REDIRECT_URI = "https://nflcar.github.io/callback"
TOKEN_URL = "https://accounts.spotify.com/api/token"
GITHUB_API = "https://api.github.com"
SECRET_NAME = "SPOTIFY_REFRESH_TOKEN"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def exchange_code(client_id: str, client_secret: str, code: str, redirect_uri: str) -> str:
    auth_header = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    try:
        resp = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={
                "Authorization": f"Basic {auth_header}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=20,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Token exchange request failed ({type(exc).__name__})") from None
    if not resp.ok:
        raise RuntimeError(f"Token exchange failed (HTTP {resp.status_code})")
    try:
        payload = resp.json()
    except ValueError:
        raise RuntimeError("Token exchange returned invalid JSON") from None
    refresh_token = str(payload.get("refresh_token") or "").strip() if isinstance(payload, dict) else ""
    if not refresh_token:
        raise RuntimeError("Spotify response did not include a refresh token.")
    return refresh_token


def _github_headers(pat: str) -> dict:
    return {
        "Authorization": f"Bearer {pat}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def fetch_repo_public_key(repo: str, pat: str) -> Tuple[str, str]:
    try:
        resp = requests.get(
            f"{GITHUB_API}/repos/{repo}/actions/secrets/public-key",
            headers=_github_headers(pat),
            timeout=20,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"GitHub public key request failed ({type(exc).__name__})") from None
    if not resp.ok:
        raise RuntimeError(
            f"Could not read repository secrets (HTTP {resp.status_code}); "
            "check GH_SECRETS_PAT has Secrets: Read and write on this repository"
        )
    try:
        data = resp.json()
        key_id = str(data["key_id"]).strip()
        public_key = str(data["key"]).strip()
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("GitHub returned an unexpected public key response") from None
    if not (key_id and public_key):
        raise RuntimeError("GitHub returned an empty public key response")
    return key_id, public_key


def encrypt_secret(public_key_b64: str, value: str) -> str:
    from nacl import encoding, public

    key = public.PublicKey(public_key_b64.encode("ascii"), encoding.Base64Encoder())
    sealed = public.SealedBox(key).encrypt(value.encode("utf-8"))
    return base64.b64encode(sealed).decode("ascii")


def save_github_secret(
    repo: str,
    pat: str,
    name: str,
    value: str,
    key_id: Optional[str] = None,
    public_key: Optional[str] = None,
) -> None:
    if not (key_id and public_key):
        key_id, public_key = fetch_repo_public_key(repo, pat)
    encrypted = encrypt_secret(public_key, value)
    try:
        resp = requests.put(
            f"{GITHUB_API}/repos/{repo}/actions/secrets/{name}",
            headers=_github_headers(pat),
            json={"encrypted_value": encrypted, "key_id": key_id},
            timeout=20,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"GitHub secret update failed ({type(exc).__name__})") from None
    if not resp.ok:
        raise RuntimeError(f"Could not save {name} to GitHub Secrets (HTTP {resp.status_code})")


def main() -> None:
    client_id = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
    client_secret = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("SPOTIFY_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()
    code = os.getenv("SPOTIFY_AUTH_CODE", "").strip()

    if not (client_id and client_secret and code):
        raise SystemExit("Missing SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET or SPOTIFY_AUTH_CODE")

    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    if repo:
        if not _REPO_RE.fullmatch(repo):
            raise SystemExit("Invalid GITHUB_REPOSITORY value")
        pat = os.getenv("GH_SECRETS_PAT", "").strip()
        if not pat:
            raise SystemExit(
                "Missing GH_SECRETS_PAT secret (fine-grained token with Secrets: Read and write)"
            )
        # Check the GitHub token before spending the single-use authorization code.
        key_id, public_key = fetch_repo_public_key(repo, pat)
        refresh_token = exchange_code(client_id, client_secret, code, redirect_uri)
        save_github_secret(
            repo, pat, SECRET_NAME, refresh_token, key_id=key_id, public_key=public_key
        )
        print(f"Saved {SECRET_NAME} to GitHub Secrets for {repo}. No token was printed.")
        return

    refresh_token = exchange_code(client_id, client_secret, code, redirect_uri)
    out = Path(os.getenv("SPOTIFY_REFRESH_TOKEN_OUT", str(DEFAULT_OUT))).expanduser()
    out.write_text(refresh_token + "\n", encoding="utf-8")
    try:
        out.chmod(0o600)
    except OSError:
        pass
    print(
        f"Refresh token saved to {out}. Add it to GitHub Secrets as "
        f"{SECRET_NAME}, then delete the file."
    )


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(f"Error: {exc}")
