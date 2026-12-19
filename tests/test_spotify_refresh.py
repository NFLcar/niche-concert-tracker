import base64
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests
from nacl import public as nacl_public

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import get_spotify_refresh  # noqa: E402


def _keypair():
    private = nacl_public.PrivateKey.generate()
    public_b64 = base64.b64encode(bytes(private.public_key)).decode("ascii")
    return private, public_b64


class ExchangeCodeTests(unittest.TestCase):
    def test_exchange_returns_refresh_token(self):
        resp = SimpleNamespace(
            ok=True, status_code=200, json=lambda: {"refresh_token": "ref-123"}
        )
        with patch.object(
            get_spotify_refresh.requests, "post", return_value=resp
        ) as post:
            token = get_spotify_refresh.exchange_code(
                "client-id", "client-secret", "auth-code", "https://cb"
            )
        self.assertEqual(token, "ref-123")
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["data"]["code"], "auth-code")
        self.assertIn("Basic ", kwargs["headers"]["Authorization"])

    def test_exchange_errors_do_not_include_secrets(self):
        failed = SimpleNamespace(ok=False, status_code=400)
        with patch.object(get_spotify_refresh.requests, "post", return_value=failed):
            with self.assertRaises(RuntimeError) as ctx:
                get_spotify_refresh.exchange_code(
                    "client-id", "client-secret", "auth-code", "https://cb"
                )
        self.assertIn("HTTP 400", str(ctx.exception))
        self.assertNotIn("client-secret", str(ctx.exception))
        self.assertNotIn("auth-code", str(ctx.exception))

        missing = SimpleNamespace(
            ok=True, status_code=200, json=lambda: {"access_token": "only-access"}
        )
        with patch.object(get_spotify_refresh.requests, "post", return_value=missing):
            with self.assertRaises(RuntimeError):
                get_spotify_refresh.exchange_code(
                    "client-id", "client-secret", "auth-code", "https://cb"
                )

        with patch.object(
            get_spotify_refresh.requests,
            "post",
            side_effect=requests.ConnectionError("https://accounts.spotify.com?code=secret"),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                get_spotify_refresh.exchange_code(
                    "client-id", "client-secret", "auth-code", "https://cb"
                )
        self.assertNotIn("auth-code", str(ctx.exception))
        self.assertNotIn("code=secret", str(ctx.exception))


class GitHubSecretTests(unittest.TestCase):
    def test_encrypt_secret_roundtrip(self):
        private, public_b64 = _keypair()
        cipher = get_spotify_refresh.encrypt_secret(public_b64, "refresh-token-123")
        plain = nacl_public.SealedBox(private).decrypt(base64.b64decode(cipher))
        self.assertEqual(plain, b"refresh-token-123")

    def test_save_github_secret_fetches_key_encrypts_and_puts(self):
        private, public_b64 = _keypair()
        get_resp = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {"key_id": "key-1", "key": public_b64},
        )
        put_resp = SimpleNamespace(ok=True, status_code=201)
        with patch.object(
            get_spotify_refresh.requests, "get", return_value=get_resp
        ) as get, patch.object(
            get_spotify_refresh.requests, "put", return_value=put_resp
        ) as put:
            get_spotify_refresh.save_github_secret(
                "NFLcar/niche-concert-tracker",
                "pat-123",
                "SPOTIFY_REFRESH_TOKEN",
                "refresh-token-123",
            )
        self.assertTrue(
            get.call_args.args[0].endswith(
                "/repos/NFLcar/niche-concert-tracker/actions/secrets/public-key"
            )
        )
        payload = put.call_args.kwargs["json"]
        self.assertEqual(payload["key_id"], "key-1")
        decrypted = nacl_public.SealedBox(private).decrypt(
            base64.b64decode(payload["encrypted_value"])
        )
        self.assertEqual(decrypted, b"refresh-token-123")

    def test_save_github_secret_failure_hides_secret(self):
        _private, public_b64 = _keypair()
        put_resp = SimpleNamespace(ok=False, status_code=403)
        with patch.object(get_spotify_refresh.requests, "put", return_value=put_resp):
            with self.assertRaises(RuntimeError) as ctx:
                get_spotify_refresh.save_github_secret(
                    "NFLcar/niche-concert-tracker",
                    "pat-123",
                    "SPOTIFY_REFRESH_TOKEN",
                    "refresh-token-123",
                    key_id="key-1",
                    public_key=public_b64,
                )
        self.assertIn("HTTP 403", str(ctx.exception))
        self.assertNotIn("refresh-token-123", str(ctx.exception))
        self.assertNotIn("pat-123", str(ctx.exception))


class MainTests(unittest.TestCase):
    def test_remote_mode_saves_secret_without_printing_or_writing_file(self):
        private, public_b64 = _keypair()
        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token.txt"
            env = {
                "SPOTIFY_CLIENT_ID": "client-id",
                "SPOTIFY_CLIENT_SECRET": "client-secret",
                "SPOTIFY_AUTH_CODE": "auth-code",
                "GITHUB_REPOSITORY": "NFLcar/niche-concert-tracker",
                "GH_SECRETS_PAT": "pat-123",
                "SPOTIFY_REFRESH_TOKEN_OUT": str(token_path),
            }
            get_resp = SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {"key_id": "key-1", "key": public_b64},
            )
            token_resp = SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {"refresh_token": "top-secret-refresh"},
            )
            put_resp = SimpleNamespace(ok=True, status_code=201)
            out, err = io.StringIO(), io.StringIO()
            with patch.dict(os.environ, env, clear=True), patch.object(
                get_spotify_refresh.requests, "get", return_value=get_resp
            ), patch.object(
                get_spotify_refresh.requests, "post", return_value=token_resp
            ), patch.object(
                get_spotify_refresh.requests, "put", return_value=put_resp
            ) as put, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                get_spotify_refresh.main()
            combined = out.getvalue() + err.getvalue()
            self.assertIn("Saved SPOTIFY_REFRESH_TOKEN", combined)
            self.assertNotIn("top-secret-refresh", combined)
            self.assertNotIn("pat-123", combined)
            self.assertNotIn("auth-code", combined)
            self.assertNotIn("client-secret", combined)
            self.assertFalse(token_path.exists())
            payload = put.call_args.kwargs["json"]
            decrypted = nacl_public.SealedBox(private).decrypt(
                base64.b64decode(payload["encrypted_value"])
            )
            self.assertEqual(decrypted, b"top-secret-refresh")

    def test_remote_mode_missing_pat_fails_before_exchanging_code(self):
        env = {
            "SPOTIFY_CLIENT_ID": "client-id",
            "SPOTIFY_CLIENT_SECRET": "client-secret",
            "SPOTIFY_AUTH_CODE": "auth-code",
            "GITHUB_REPOSITORY": "NFLcar/niche-concert-tracker",
        }
        with patch.dict(os.environ, env, clear=True), patch.object(
            get_spotify_refresh, "exchange_code"
        ) as exchange:
            with self.assertRaises(SystemExit) as ctx:
                get_spotify_refresh.main()
            exchange.assert_not_called()
        self.assertIn("GH_SECRETS_PAT", str(ctx.exception))

    def test_local_mode_writes_file_without_printing_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token.txt"
            env = {
                "SPOTIFY_CLIENT_ID": "client-id",
                "SPOTIFY_CLIENT_SECRET": "client-secret",
                "SPOTIFY_AUTH_CODE": "auth-code",
                "SPOTIFY_REFRESH_TOKEN_OUT": str(token_path),
            }
            token_resp = SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {"refresh_token": "local-secret-refresh"},
            )
            out = io.StringIO()
            with patch.dict(os.environ, env, clear=True), patch.object(
                get_spotify_refresh.requests, "post", return_value=token_resp
            ), contextlib.redirect_stdout(out):
                get_spotify_refresh.main()
            self.assertEqual(token_path.read_text(encoding="utf-8"), "local-secret-refresh\n")
            self.assertNotIn("local-secret-refresh", out.getvalue())
            self.assertIn(str(token_path), out.getvalue())


class RefreshWorkflowTests(unittest.TestCase):
    def test_workflow_passes_code_via_env_and_stays_minimal(self):
        text = (
            ROOT / ".github" / "workflows" / "spotify-refresh-token.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("permissions:\n  contents: read", text)
        self.assertNotIn("contents: write", text)
        self.assertIn("SPOTIFY_AUTH_CODE: ${{ inputs.code }}", text)
        self.assertRegex(text, r"actions/checkout@[0-9a-f]{40} #")
        self.assertRegex(text, r"actions/setup-python@[0-9a-f]{40} #")
        for line in text.splitlines():
            if line.strip().startswith("run:"):
                self.assertNotIn("${{", line)


if __name__ == "__main__":
    unittest.main()
