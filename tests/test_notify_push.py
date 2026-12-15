import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import notify_push  # noqa: E402


class TopicTests(unittest.TestCase):
    def test_normalizes_topic_names_and_urls(self):
        self.assertEqual(notify_push._normalize_topic("my-topic_1"), "my-topic_1")
        self.assertEqual(notify_push._normalize_topic("https://ntfy.sh/my-topic/"), "my-topic")
        self.assertEqual(notify_push._normalize_topic(" https://ntfy.sh/my-topic "), "my-topic")
        self.assertEqual(notify_push._normalize_topic(""), "")
        self.assertEqual(notify_push._normalize_topic("bad topic!"), "")
        self.assertEqual(notify_push._normalize_topic("a/b"), "")
        self.assertEqual(notify_push._normalize_topic("x" * 65), "")

    def test_configured_state(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(notify_push.is_push_configured())
        with patch.dict(os.environ, {"NTFY_TOPIC": "my-topic"}, clear=True):
            self.assertTrue(notify_push.is_push_configured())
        # Invalid values still count as "configured" so poll.py retries instead of
        # treating a typo as dry-run and dropping the notification.
        with patch.dict(os.environ, {"NTFY_TOPIC": "bad topic!"}, clear=True):
            self.assertTrue(notify_push.is_push_configured())


class SendPushTests(unittest.TestCase):
    def test_dry_run_when_topic_unset(self):
        out = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), patch.object(
            notify_push.requests, "post"
        ) as post, contextlib.redirect_stdout(out):
            result = notify_push.send_push_notification("Hello 🎤")
        self.assertFalse(result)
        post.assert_not_called()
        self.assertIn("[Push DRY-RUN] Would send:", out.getvalue())
        self.assertIn("Hello 🎤", out.getvalue())

    def test_posts_message_to_ntfy(self):
        with patch.dict(os.environ, {"NTFY_TOPIC": "https://ntfy.sh/my-topic/"}, clear=True):
            with patch.object(
                notify_push.requests, "post", return_value=SimpleNamespace(status_code=200)
            ) as post:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    result = notify_push.send_push_notification("Hello 🎤")
        self.assertTrue(result)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://ntfy.sh/my-topic")
        self.assertEqual(kwargs["data"], "Hello 🎤".encode("utf-8"))
        self.assertEqual(kwargs["headers"]["Title"], "Niche Concert Tracker")
        self.assertEqual(kwargs["timeout"], 20)
        self.assertIn("[Push SENT]", out.getvalue())
        self.assertNotIn("my-topic", out.getvalue())

    def test_http_error_and_request_exception_do_not_leak_topic(self):
        with patch.dict(os.environ, {"NTFY_TOPIC": "secret-topic"}, clear=True):
            with patch.object(
                notify_push.requests, "post", return_value=SimpleNamespace(status_code=500, text="secret-topic")
            ):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    result = notify_push.send_push_notification("Hello")
            self.assertFalse(result)
            self.assertIn("[Push ERROR] HTTP 500", out.getvalue())
            self.assertNotIn("secret-topic", out.getvalue())

            with patch.object(
                notify_push.requests,
                "post",
                side_effect=requests.ConnectionError("https://ntfy.sh/secret-topic timeout"),
            ):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    result = notify_push.send_push_notification("Hello")
            self.assertFalse(result)
            self.assertIn("[Push ERROR] Request failed (ConnectionError)", out.getvalue())
            self.assertNotIn("secret-topic", out.getvalue())

    def test_invalid_topic_returns_false(self):
        with patch.dict(os.environ, {"NTFY_TOPIC": "bad topic!"}, clear=True), patch.object(
            notify_push.requests, "post"
        ) as post:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = notify_push.send_push_notification("Hello")
        self.assertFalse(result)
        post.assert_not_called()
        self.assertIn("NTFY_TOPIC is invalid", out.getvalue())

    def test_old_alias_still_works(self):
        import notify_whatsapp

        with patch.dict(os.environ, {"NTFY_TOPIC": "my-topic"}, clear=True), patch.object(
            notify_push.requests, "post", return_value=SimpleNamespace(status_code=200)
        ):
            self.assertTrue(notify_whatsapp.send_whatsapp_message("Hello"))


class FormatTests(unittest.TestCase):
    def test_concert_and_release_formatting(self):
        concert = notify_push.format_concert_alert(
            {
                "artist_name": "Artist",
                "title": "Live",
                "date": "2027-01-01",
                "time": "20:00",
                "venue": "Haezor",
                "city": "Tel Aviv",
                "ticket_url": "https://tickchak.co.il/1",
            }
        )
        self.assertIn("New Show: Artist", concert)
        self.assertIn("2027-01-01 at 20:00", concert)
        self.assertIn("Haezor, Tel Aviv", concert)
        self.assertIn("https://tickchak.co.il/1", concert)
        self.assertNotIn("*", concert)

        release = notify_push.format_release_alert(
            {
                "artist_name": "Artist",
                "title": "Single",
                "release_type": "single",
                "release_date": "2027-01-01",
                "url": "https://open.spotify.com/track/1",
            }
        )
        self.assertIn("New Release: Artist", release)
        self.assertIn("Single (single, 2027-01-01)", release)
        self.assertIn("https://open.spotify.com/track/1", release)
        self.assertNotIn("*", release)


if __name__ == "__main__":
    unittest.main()
