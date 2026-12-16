import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import extract_events  # noqa: E402


class ParseJsonBlockTests(unittest.TestCase):
    def test_parses_plain_and_fenced_json(self):
        self.assertEqual(extract_events._parse_json_block('{"a": 1}'), {"a": 1})
        self.assertEqual(
            extract_events._parse_json_block('```json\n{"a": 1}\n```'), {"a": 1}
        )

    def test_parses_json_inside_prose(self):
        raw = 'Here is the result: {"is_israel_concert": true, "title": "Show"} thanks'
        self.assertEqual(
            extract_events._parse_json_block(raw),
            {"is_israel_concert": True, "title": "Show"},
        )

    def test_returns_none_for_invalid_json(self):
        self.assertIsNone(extract_events._parse_json_block(""))
        self.assertIsNone(extract_events._parse_json_block("not json"))
        self.assertIsNone(extract_events._parse_json_block("[1, 2, 3]"))


class NormalizeParsedTests(unittest.TestCase):
    def test_accepts_valid_result_and_normalizes_fields(self):
        parsed = {
            "is_israel_concert": True,
            "title": "  Show  ",
            "date": "2026-12-24",
            "time": "9:05",
            "city": " ירושלים ",
            "venue": " היכל ",
            "ticket_url": "https://tickchak.co.il/1",
            "confidence": "0.9",
        }
        result = extract_events._normalize_parsed(parsed)
        self.assertEqual(result["title"], "Show")
        self.assertEqual(result["time"], "09:05")
        self.assertEqual(result["city"], "ירושלים")
        self.assertEqual(result["venue"], "היכל")
        self.assertEqual(result["confidence"], 0.9)

    def test_rejects_non_concert_low_confidence_and_bad_date(self):
        base = {"is_israel_concert": True, "confidence": 0.8}
        self.assertIsNone(extract_events._normalize_parsed({**base, "is_israel_concert": False}))
        self.assertIsNone(extract_events._normalize_parsed({**base, "confidence": 0.5}))
        self.assertIsNone(extract_events._normalize_parsed({**base, "confidence": "bad"}))
        result = extract_events._normalize_parsed({**base, "date": "24/12/2026", "time": "evening"})
        self.assertEqual(result["date"], "")
        self.assertEqual(result["time"], "")


class ExtractConcertTests(unittest.TestCase):
    def test_disabled_without_api_key(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            self.assertFalse(extract_events.extractor_enabled())
            self.assertIsNone(
                extract_events.extract_concert_from_content("Artist", "text", "https://x")
            )

    def test_success_path_with_fake_genai(self):
        calls = {}

        class FakeModels:
            def generate_content(self, **kwargs):
                calls.update(kwargs)
                return SimpleNamespace(
                    text='{"is_israel_concert": true, "title": "Live", "date": "2027-01-01", '
                    '"time": "20:00", "city": "Tel Aviv", "venue": "Haezor", '
                    '"ticket_url": "https://tickchak.co.il/1", "confidence": 0.95}'
                )

        fake_client = SimpleNamespace(models=FakeModels())
        fake_genai = SimpleNamespace(Client=lambda api_key: fake_client)
        fake_types = SimpleNamespace(
            GenerateContentConfig=lambda **kwargs: kwargs,
            Part=SimpleNamespace(from_bytes=lambda **kwargs: kwargs),
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": ""}):
            with patch.object(extract_events, "genai", fake_genai), patch.object(
                extract_events, "types", fake_types
            ):
                result = extract_events.extract_concert_from_content(
                    artist_name="Artist",
                    text="Post text",
                    source_url="https://instagram.com/p/abc",
                    today_iso="2026-12-15",
                )
        self.assertEqual(result["title"], "Live")
        self.assertEqual(result["date"], "2027-01-01")
        self.assertEqual(result["venue"], "Haezor")
        self.assertEqual(calls["model"], "gemini-3.5-flash-lite")
        self.assertEqual(calls["config"]["response_mime_type"], "application/json")

    def test_image_flyer_is_sent_to_gemini(self):
        calls = {}

        class FakeModels:
            def generate_content(self, **kwargs):
                calls.update(kwargs)
                return SimpleNamespace(
                    text='{"is_israel_concert": true, "title": "Flyer show", '
                    '"date": "2027-01-02", "time": "20:30", "city": "Jerusalem", '
                    '"venue": "Terminal", "ticket_url": "", "confidence": 0.9}'
                )

        fake_genai = SimpleNamespace(
            Client=lambda api_key: SimpleNamespace(models=FakeModels())
        )
        fake_types = SimpleNamespace(
            GenerateContentConfig=lambda **kwargs: kwargs,
            Part=SimpleNamespace(from_bytes=lambda **kwargs: kwargs),
        )
        image_resp = SimpleNamespace(
            ok=True,
            headers={"content-type": "image/jpeg"},
            content=b"fake-image-bytes",
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch.object(
            extract_events, "genai", fake_genai
        ), patch.object(extract_events, "types", fake_types), patch.object(
            extract_events.requests, "get", return_value=image_resp
        ) as get:
            result = extract_events.extract_concert_from_content(
                "Artist",
                "Post text",
                "https://instagram.com/p/abc",
                image_url="https://img.example/flyer.jpg",
                today_iso="2026-12-15",
            )

        self.assertEqual(result["title"], "Flyer show")
        get.assert_called_once_with("https://img.example/flyer.jpg", timeout=15)
        contents = calls["contents"]
        self.assertEqual(len(contents), 2)
        self.assertEqual(
            contents[1], {"data": b"fake-image-bytes", "mime_type": "image/jpeg"}
        )

    def test_falls_back_to_another_model_on_transient_error(self):
        attempted = []

        class FlakyModels:
            def generate_content(self, **kwargs):
                attempted.append(kwargs["model"])
                if len(attempted) == 1:
                    raise RuntimeError("503 UNAVAILABLE: high demand")
                return SimpleNamespace(
                    text='{"is_israel_concert": true, "title": "Fallback show", '
                    '"date": "2027-01-03", "time": "21:00", "city": "Tel Aviv", '
                    '"venue": "Haezor", "ticket_url": "", "confidence": 0.9}'
                )

        fake_genai = SimpleNamespace(
            Client=lambda api_key: SimpleNamespace(models=FlakyModels())
        )
        fake_types = SimpleNamespace(
            GenerateContentConfig=lambda **kwargs: kwargs,
            Part=SimpleNamespace(from_bytes=lambda **kwargs: kwargs),
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch.object(
            extract_events, "genai", fake_genai
        ), patch.object(extract_events, "types", fake_types), patch.object(
            extract_events.time, "sleep", return_value=None
        ):
            result = extract_events.extract_concert_from_content(
                "Artist", "Post text", "https://instagram.com/p/abc"
            )

        self.assertEqual(result["title"], "Fallback show")
        self.assertEqual(attempted[0], "gemini-3.5-flash-lite")
        self.assertEqual(attempted[1], "gemini-3.1-flash-lite")
        self.assertGreaterEqual(len(attempted), 2)

    def test_gemini_failure_raises_extract_error(self):
        class FailingModels:
            def generate_content(self, **kwargs):
                raise RuntimeError("quota exceeded")

        fake_genai = SimpleNamespace(Client=lambda api_key: SimpleNamespace(models=FailingModels()))
        fake_types = SimpleNamespace(GenerateContentConfig=lambda **kwargs: kwargs)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch.object(extract_events, "genai", fake_genai), patch.object(
                extract_events, "types", fake_types
            ):
                with self.assertRaises(extract_events.ExtractError):
                    extract_events.extract_concert_from_content(
                        "Artist", "Post text", "https://instagram.com/p/abc"
                    )


if __name__ == "__main__":
    unittest.main()
