import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import poll  # noqa: E402
from extract_events import ExtractError  # noqa: E402


class IcsTests(unittest.TestCase):
    def test_escape(self):
        self.assertEqual(
            poll._ics_escape("A, B; C\\D\nE"),
            "A\\, B\\; C\\\\D\\nE",
        )

    def test_fold_short_line_unchanged(self):
        self.assertEqual(poll.fold_ics_line("SUMMARY:Hello"), ["SUMMARY:Hello"])

    def test_fold_ascii_line_limit(self):
        line = "DESCRIPTION:" + "a" * 200
        folded = poll.fold_ics_line(line)
        self.assertGreater(len(folded), 1)
        for part in folded:
            self.assertLessEqual(len(part.encode("utf-8")), 75)
        self.assertTrue(all(part.startswith(" ") for part in folded[1:]))
        rebuilt = folded[0] + "".join(part[1:] for part in folded[1:])
        self.assertEqual(rebuilt, line)

    def test_fold_hebrew_without_splitting_characters(self):
        line = "SUMMARY:" + "שלום עולם " * 20
        folded = poll.fold_ics_line(line)
        for part in folded:
            self.assertLessEqual(len(part.encode("utf-8")), 75)
        rebuilt = folded[0] + "".join(part[1:] for part in folded[1:])
        self.assertEqual(rebuilt, line)

    def test_build_ics_escapes_adds_dtstamp_and_skips_invalid_dates(self):
        events = [
            {
                "id": "later",
                "artist_name": "Artist, Two",
                "title": "Show; Live",
                "date": "2027-01-05",
                "time": "20:30",
                "venue": "Haezor, Tel Aviv",
                "city": "Tel Aviv",
                "ticket_url": "https://tickchak.co.il/1?a=1&b=2",
                "discovered_at": "2026-12-11T08:00:00+02:00",
            },
            {
                "id": "earlier",
                "artist_name": "Artist One",
                "title": "מופע",
                "date": "2027-01-01",
                "city": "ירושלים",
                "discovered_at": "not-a-date",
            },
            {"id": "bad-date", "artist_name": "X", "title": "Y", "date": "TBA"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "feed.ics"
            poll.build_ics(events, path=path)
            raw = path.read_bytes()
        text = raw.decode("utf-8")
        self.assertTrue(text.endswith("\r\n"))
        lines = text.split("\r\n")
        self.assertIn("BEGIN:VCALENDAR", lines)
        self.assertIn("END:VCALENDAR", lines)
        self.assertLess(text.index("UID:earlier"), text.index("UID:later"))
        self.assertNotIn("UID:bad-date", text)
        self.assertIn("DTSTAMP:20261211T060000Z", lines)
        self.assertIn("DTSTART;VALUE=DATE:20270105", lines)
        self.assertIn("SUMMARY:Artist\\, Two: Show\\; Live", lines)
        self.assertIn("LOCATION:Haezor\\, Tel Aviv\\, Tel Aviv", lines)
        self.assertIn("URL:https://tickchak.co.il/1?a=1&b=2", lines)
        self.assertIn("DESCRIPTION:Time: 20:30 — https://tickchak.co.il/1?a=1&b=2", lines)
        for line in lines[:-1]:
            self.assertLessEqual(len(line.encode("utf-8")), 75)


class ReleaseWindowTests(unittest.TestCase):
    def test_recent_release(self):
        self.assertTrue(poll.is_recent_release("2026-12-15", "2026-12-15", 14))
        self.assertTrue(poll.is_recent_release("2026-12-01", "2026-12-15", 14))
        self.assertTrue(poll.is_recent_release("2027-01-01", "2026-12-15", 14))
        self.assertFalse(poll.is_recent_release("2026-11-30", "2026-12-15", 14))
        self.assertFalse(poll.is_recent_release("2026", "2026-12-15", 14))
        self.assertFalse(poll.is_recent_release("", "2026-12-15", 14))

    def test_stable_id_is_case_insensitive(self):
        self.assertEqual(
            poll.stable_id("Artist", "2026-12-15", "Tel Aviv"),
            poll.stable_id(" artist ", "2026-12-15", "TEL AVIV"),
        )

    def test_catalogue_window_is_configurable(self):
        with patch.dict(os.environ, {"RELEASE_CATALOGUE_DAYS": "45"}):
            self.assertEqual(poll.release_catalogue_days(), 45)
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                poll.release_catalogue_days(), poll.DEFAULT_RELEASE_CATALOGUE_DAYS
            )

    def test_spotify_poll_skips_old_catalogue_releases(self):
        def album(rid, date):
            return {
                "id": rid,
                "name": rid,
                "album_type": "single",
                "release_date": date,
                "external_urls": {"spotify": f"https://open.spotify.com/album/{rid}"},
            }

        response = SimpleNamespace(
            ok=True,
            json=lambda: {
                "items": [album("old", "2020-01-01"), album("recent", "2026-10-01")]
            },
        )
        artists = [{"id": "a", "name_en": "Artist", "spotify_id": "sid"}]
        releases = []
        with patch.dict(
            os.environ, {"SPOTIFY_CLIENT_ID": "x", "SPOTIFY_CLIENT_SECRET": "y"}
        ), patch.object(
            poll, "get_spotify_access_token", return_value="token"
        ), patch.object(poll.requests, "get", return_value=response):
            new = poll.poll_spotify_releases(artists, releases, "2026-12-16")
        self.assertEqual([r["id"] for r in releases], ["sp-recent"])
        self.assertEqual(new, [])

    def test_spotify_poll_sets_image_url_from_album_images(self):
        def album(rid, date):
            return {
                "id": rid,
                "name": rid,
                "album_type": "single",
                "release_date": date,
                "external_urls": {"spotify": f"https://open.spotify.com/album/{rid}"},
                "images": [{"url": f"https://i.scdn.co/image/{rid}"}],
            }

        response = SimpleNamespace(
            ok=True,
            json=lambda: {"items": [album("recent", "2026-12-10")]},
        )
        artists = [{"id": "a", "name_en": "Artist", "spotify_id": "sid"}]
        releases = []
        with patch.dict(
            os.environ, {"SPOTIFY_CLIENT_ID": "x", "SPOTIFY_CLIENT_SECRET": "y"}
        ), patch.object(
            poll, "get_spotify_access_token", return_value="token"
        ), patch.object(poll.requests, "get", return_value=response):
            new = poll.poll_spotify_releases(artists, releases, "2026-12-16")
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["image_url"], "https://i.scdn.co/image/recent")


class ReleaseImageTests(unittest.TestCase):
    def test_spotify_album_id_from_url(self):
        self.assertEqual(
            poll.spotify_album_id_from_url("https://open.spotify.com/album/abc123"),
            "abc123",
        )
        self.assertEqual(
            poll.spotify_album_id_from_url("https://open.spotify.com/album/"),
            "",
        )
        self.assertEqual(poll.spotify_album_id_from_url("https://example.com/x"), "")
        self.assertEqual(poll.spotify_album_id_from_url(""), "")

    def test_backfill_release_images_fills_missing_urls(self):
        response = SimpleNamespace(
            ok=True,
            json=lambda: {"images": [{"url": "https://i.scdn.co/image/abc"}]},
        )
        releases = [
            {"id": "r1", "url": "https://open.spotify.com/album/abc", "image_url": ""},
            {"id": "r2", "url": "https://example.com", "image_url": ""},
        ]
        with patch.dict(
            os.environ, {"SPOTIFY_CLIENT_ID": "x", "SPOTIFY_CLIENT_SECRET": "y"}
        ), patch.object(
            poll, "get_spotify_access_token", return_value="token"
        ), patch.object(poll.requests, "get", return_value=response) as mock_get:
            poll.backfill_release_images(releases)
        self.assertEqual(releases[0]["image_url"], "https://i.scdn.co/image/abc")
        self.assertEqual(releases[1].get("image_url", ""), "")
        called = mock_get.call_args_list
        self.assertEqual(len(called), 1)
        self.assertIn("api.spotify.com/v1/albums/abc", called[0].args[0])

    def test_backfill_release_images_skips_when_credentials_missing(self):
        releases = [{"id": "r1", "url": "https://open.spotify.com/album/abc", "image_url": ""}]
        with patch.dict(os.environ, {}, clear=True):
            poll.backfill_release_images(releases)
        self.assertEqual(releases[0].get("image_url", ""), "")


class EventQualityTests(unittest.TestCase):
    def test_rejects_vague_undated_events(self):
        zusha = {"title": "Zusha", "venue": "", "city": "Israel", "date": ""}
        eitan = {
            "title": "Eitan Katz - Live in Jerusalem",
            "venue": "",
            "city": "Jerusalem",
            "date": "",
        }
        self.assertTrue(
            poll.event_quality_issue(zusha, "Zusha", "ticketing", "https://eventer.co.il/x", "2026-12-16")
        )
        self.assertTrue(
            poll.event_quality_issue(eitan, "Eitan Katz", "instagram", "https://instagram.com/reel/x/", "2026-12-16")
        )

    def test_requires_date_even_for_specific_events(self):
        dated = {"title": "Show", "venue": "Haezor", "city": "Tel Aviv", "date": "2026-12-20"}
        undated = {
            "title": "Sholom - G-d of Me at Lightfest JLM",
            "venue": "Lightfest JLM",
            "city": "Jerusalem",
            "date": "",
        }
        self.assertEqual(
            poll.event_quality_issue(dated, "Artist", "ticketing", "https://tickchak.co.il/x", "2026-12-16"),
            "",
        )
        self.assertEqual(
            poll.event_quality_issue(undated, "Sholom", "instagram", "https://instagram.com/reel/x/", "2026-12-16"),
            "missing event date",
        )

    def test_shortener_ticket_links_fall_back_to_source(self):
        self.assertEqual(
            poll.usable_ticket_url("https://vt.tiktok.com/ZSGLs5Ker/", "https://instagram.com/reel/x/"),
            "https://instagram.com/reel/x/",
        )

    def test_event_country_classification(self):
        self.assertEqual(poll.event_country("Israel", "", ""), "Israel")
        self.assertEqual(poll.event_country("", "Jerusalem", "Zappa"), "Israel")
        self.assertEqual(poll.event_country("", "New York", "Brooklyn"), "Global")
        self.assertEqual(poll.event_country("USA", "", ""), "USA")


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.artists = {
            "instant": {"id": "instant", "alert_mode": "instant"},
            "digest": {"id": "digest", "alert_mode": "digest"},
            "muted": {"id": "muted", "alert_mode": "muted"},
        }

    def test_deliver_instant_respects_mode_dates_and_failures(self):
        events = [
            {"id": "ok", "artist_id": "instant", "artist_name": "A", "title": "Future", "date": "2026-12-20", "notified": False},
            {"id": "past", "artist_id": "instant", "artist_name": "A", "title": "Past", "date": "2026-12-01", "notified": False},
            {"id": "digest", "artist_id": "digest", "artist_name": "B", "title": "Digest", "date": "2026-12-20", "notified": False},
            {"id": "muted", "artist_id": "muted", "artist_name": "C", "title": "Muted", "date": "2026-12-20", "notified": False},
            {"id": "fail", "artist_id": "instant", "artist_name": "D", "title": "Fail", "date": "2026-12-21", "notified": False},
        ]
        releases = [
            {"id": "new", "artist_id": "instant", "artist_name": "A", "title": "New", "release_type": "single", "release_date": "2026-12-14", "url": "https://x", "notified": False},
            {"id": "old", "artist_id": "instant", "artist_name": "A", "title": "Old", "release_type": "album", "release_date": "2025-01-01", "url": "https://x", "notified": False},
            {"id": "digest-rel", "artist_id": "digest", "artist_name": "B", "title": "Digest Rel", "release_type": "single", "release_date": "2026-12-14", "url": "https://x", "notified": False},
            {"id": "muted-rel", "artist_id": "muted", "artist_name": "C", "title": "Muted Rel", "release_type": "single", "release_date": "2026-12-14", "url": "https://x", "notified": False},
        ]

        def fake_send(message):
            return "Fail" not in message

        with patch.dict(os.environ, {}, clear=True), patch.object(
            poll, "is_push_configured", return_value=True
        ), patch.object(poll, "send_push_notification", side_effect=fake_send) as send:
            poll.deliver_instant_notifications(events, releases, self.artists, "2026-12-15")

        by_id = {item["id"]: item for item in events + releases}
        self.assertTrue(by_id["ok"]["notified"])
        self.assertTrue(by_id["past"]["notified"])
        self.assertFalse(by_id["digest"]["notified"])
        self.assertFalse(by_id["muted"]["notified"])
        self.assertFalse(by_id["fail"]["notified"])
        self.assertTrue(by_id["new"]["notified"])
        self.assertTrue(by_id["old"]["notified"])
        self.assertFalse(by_id["digest-rel"]["notified"])
        self.assertFalse(by_id["muted-rel"]["notified"])
        # ok, new and fail are the only instant messages attempted.
        self.assertEqual(send.call_count, 3)

    def test_dry_run_marks_instant_items_as_handled(self):
        events = [{"id": "e", "artist_id": "instant", "artist_name": "A", "title": "T", "date": "2026-12-20", "notified": False}]
        with patch.dict(os.environ, {}, clear=True), patch.object(
            poll, "is_push_configured", return_value=False
        ), patch.object(poll, "send_push_notification", return_value=False):
            poll.deliver_instant_notifications(events, [], self.artists, "2026-12-15")
        self.assertTrue(events[0]["notified"])

    def test_global_events_are_not_alerted(self):
        events = [{
            "id": "global", "artist_id": "instant", "artist_name": "A",
            "title": "Abroad", "date": "2026-12-20", "country": "Global",
            "notified": False,
        }]
        with patch.dict(os.environ, {}, clear=True), patch.object(
            poll, "is_push_configured", return_value=True
        ), patch.object(poll, "send_push_notification", return_value=True) as send:
            poll.deliver_instant_notifications(events, [], self.artists, "2026-12-15")
        self.assertTrue(events[0]["notified"])
        send.assert_not_called()

    def test_digest_message(self):
        self.assertEqual(poll.build_digest_message([], []), "")
        message = poll.build_digest_message(
            [{"date": "2026-12-20", "artist_name": "A", "title": "Show", "venue": "Haezor", "city": "Tel Aviv", "ticket_url": "https://t.co/1"}],
            [{"artist_name": "B", "title": "Single", "release_type": "single", "release_date": "2026-12-14", "url": "https://s.co/1"}],
        )
        self.assertIn("Upcoming shows:", message)
        self.assertIn("A: Show", message)
        self.assertIn("Haezor, Tel Aviv", message)
        self.assertIn("https://t.co/1", message)
        self.assertIn("New releases:", message)
        self.assertIn("B — Single", message)
        self.assertIn("https://s.co/1", message)
        self.assertNotIn("*", message)


class UsableTicketUrlTests(unittest.TestCase):
    def test_keeps_working_link(self):
        response = SimpleNamespace(status_code=200, close=lambda: None)
        with patch.object(poll.requests, "get", return_value=response) as get:
            result = poll.usable_ticket_url(
                "https://tickchak.co.il/a", "https://fallback.example"
            )
        self.assertEqual(result, "https://tickchak.co.il/a")
        get.assert_called_once()

    def test_falls_back_on_404_or_invalid_link(self):
        response = SimpleNamespace(status_code=404, close=lambda: None)
        with patch.object(poll.requests, "get", return_value=response):
            self.assertEqual(
                poll.usable_ticket_url("https://x.example/404", "https://fallback.example"),
                "https://fallback.example",
            )
        self.assertEqual(
            poll.usable_ticket_url("not a url", "https://fallback.example"),
            "https://fallback.example",
        )
        self.assertEqual(
            poll.usable_ticket_url("", "https://fallback.example"),
            "https://fallback.example",
        )


class PollInstagramTests(unittest.TestCase):
    def setUp(self):
        self.artists = [{"id": "a", "name_en": "Artist", "ig_handle": "artistig"}]
        self.hits = [
            {"title": "redirect", "snippet": "", "url": "https://www.google.com/goto?url=abc"},
            {"title": "old", "snippet": "", "url": "https://www.instagram.com/p/old/"},
            {"title": "fail", "snippet": "", "url": "https://www.instagram.com/p/fail/"},
            {"title": "not-a-show", "snippet": "", "url": "https://www.instagram.com/p/plain/"},
            {
                "title": "show",
                "snippet": "",
                "url": "https://www.instagram.com/p/show/",
                "image": "https://img.example/show.jpg",
            },
            {"title": "other", "snippet": "", "url": "https://example.com/p/other/"},
        ]

    def test_filters_non_instagram_and_retries_failed_extractions(self):
        state = {
            "seen_instagram_urls": [
                "https://www.google.com/goto?url=abc",
                "https://www.instagram.com/p/old/",
            ]
        }

        def fake_extract(artist_name, text, source_url, today_iso="", **kwargs):
            if "/fail/" in source_url:
                raise ExtractError("temporary Gemini failure")
            if "/plain/" in source_url:
                return None
            return {
                "title": "Show",
                "date": "2026-12-20",
                "time": "20:00",
                "city": "Tel Aviv",
                "venue": "Haezor",
                "ticket_url": "",
                "confidence": 0.9,
            }

        with patch.dict(os.environ, {"SERPER_API_KEY": "test"}, clear=True), patch.object(
            poll, "extractor_enabled", return_value=True
        ), patch.object(poll, "search_web", return_value=self.hits) as search, patch.object(
            poll, "extract_concert_from_content", side_effect=fake_extract
        ) as extract, patch.object(poll.time, "sleep", return_value=None):
            found = poll.poll_instagram(self.artists, state, "2026-12-15")

        search.assert_called_once()
        query = search.call_args.args[0]
        self.assertIn('site:instagram.com "artistig"', query)
        self.assertEqual(len(found), 1)
        artist, extracted, source_type, url = found[0]
        self.assertEqual(artist["id"], "a")
        self.assertEqual(extracted["title"], "Show")
        self.assertEqual(source_type, "instagram")
        self.assertEqual(url, "https://www.instagram.com/p/show/")
        self.assertEqual(
            state["seen_instagram_urls"],
            [
                "https://www.instagram.com/p/old/",
                "https://www.instagram.com/p/plain/",
                "https://www.instagram.com/p/show/",
            ],
        )
        show_call = next(
            c
            for c in extract.call_args_list
            if c.kwargs.get("source_url") == "https://www.instagram.com/p/show/"
        )
        self.assertEqual(show_call.kwargs["image_url"], "https://img.example/show.jpg")

    def test_skips_without_marking_seen_when_gemini_missing(self):
        state = {"seen_instagram_urls": ["https://www.instagram.com/p/old/"]}
        with patch.dict(os.environ, {"SERPER_API_KEY": "test"}, clear=True), patch.object(
            poll, "extractor_enabled", return_value=False
        ), patch.object(poll, "extract_concert_from_content") as extract, patch.object(
            poll, "search_web"
        ) as search:
            found = poll.poll_instagram(self.artists, state, "2026-12-15")
        self.assertEqual(found, [])
        self.assertEqual(state["seen_instagram_urls"], ["https://www.instagram.com/p/old/"])
        extract.assert_not_called()
        search.assert_not_called()


class PollTicketingTests(unittest.TestCase):
    def setUp(self):
        self.artists = [{"id": "a", "name_en": "Artist", "name_he": "אמן", "aliases": []}]
        self.hits = [
            {"title": "redirect", "snippet": "", "url": "https://www.google.com/goto?url=abc"},
            {"title": "old", "snippet": "", "url": "https://tickchak.co.il/old"},
            {"title": "new1", "snippet": "", "url": "https://tickchak.co.il/new1"},
            {"title": "new2", "snippet": "", "url": "https://tickchak.co.il/new2"},
            {"title": "new3", "snippet": "", "url": "https://tickchak.co.il/new3"},
            {"title": "other", "snippet": "", "url": "https://example.com/new4"},
        ]

    def test_filters_redirects_and_retries_failed_extractions(self):
        state = {
            "seen_urls": [
                "https://www.google.com/goto?url=abc",
                "https://tickchak.co.il/old",
            ]
        }

        def fake_extract(artist_name, text, source_url, today_iso="", **kwargs):
            if "new2" in source_url:
                raise ExtractError("temporary Gemini failure")
            if "new1" in source_url:
                return None
            return {
                "title": "Show",
                "date": "2026-12-20",
                "time": "20:00",
                "city": "Tel Aviv",
                "venue": "Haezor",
                "ticket_url": "",
                "confidence": 0.9,
            }

        with patch.dict(os.environ, {"SERPER_API_KEY": "test"}, clear=True), patch.object(
            poll, "extractor_enabled", return_value=True
        ), patch.object(poll, "search_web", return_value=self.hits), patch.object(
            poll, "fetch_page_hints", return_value=""
        ), patch.object(
            poll, "extract_concert_from_content", side_effect=fake_extract
        ), patch.object(poll.time, "sleep", return_value=None):
            found = poll.poll_ticketing(self.artists, state, "2026-12-15")

        self.assertEqual(len(found), 1)
        artist, extracted, source_type, url = found[0]
        self.assertEqual(artist["id"], "a")
        self.assertEqual(extracted["title"], "Show")
        self.assertEqual(source_type, "ticketing")
        self.assertEqual(url, "https://tickchak.co.il/new3")
        self.assertEqual(
            state["seen_urls"],
            [
                "https://tickchak.co.il/new1",
                "https://tickchak.co.il/new3",
                "https://tickchak.co.il/old",
            ],
        )

    def test_skips_without_marking_seen_when_gemini_missing(self):
        state = {"seen_urls": ["https://tickchak.co.il/old"]}
        with patch.dict(os.environ, {"SERPER_API_KEY": "test"}, clear=True), patch.object(
            poll, "extractor_enabled", return_value=False
        ), patch.object(poll, "extract_concert_from_content") as extract, patch.object(
            poll, "search_web"
        ) as search:
            found = poll.poll_ticketing(self.artists, state, "2026-12-15")
        self.assertEqual(found, [])
        self.assertEqual(state["seen_urls"], ["https://tickchak.co.il/old"])
        extract.assert_not_called()
        search.assert_not_called()


class PruneOrphanedDataTests(unittest.TestCase):
    def test_drops_shows_and_releases_of_removed_artists(self):
        artists = [{"id": "keep"}, {"id": "other"}]
        events = [
            {"id": "e1", "artist_id": "keep"},
            {"id": "e2", "artist_id": "gone"},
            {"id": "e3", "artist_id": "other"},
        ]
        releases = [
            {"id": "r1", "artist_id": "gone"},
            {"id": "r2", "artist_id": "keep"},
        ]

        kept_events, kept_releases, removed_events, removed_releases = poll.prune_orphaned_data(
            artists, events, releases
        )

        self.assertEqual([e["id"] for e in kept_events], ["e1", "e3"])
        self.assertEqual([r["id"] for r in kept_releases], ["r2"])
        self.assertEqual(removed_events, 1)
        self.assertEqual(removed_releases, 1)

    def test_missing_artist_id_is_dropped(self):
        kept_events, kept_releases, removed_events, removed_releases = poll.prune_orphaned_data(
            [{"id": "keep"}],
            [{"id": "e1"}, {"id": "e2", "artist_id": "keep"}],
            [{"id": "r1"}],
        )

        self.assertEqual([e["id"] for e in kept_events], ["e2"])
        self.assertEqual(kept_releases, [])
        self.assertEqual(removed_events, 1)
        self.assertEqual(removed_releases, 1)


class AlignEventYearTests(unittest.TestCase):
    def test_uses_page_year_when_month_and_day_match(self):
        extracted = {"date": "2026-12-27"}
        hints = "Dates on page: 2025-12-27, 2025-12-28"
        self.assertEqual(poll.align_event_year(extracted, hints)["date"], "2025-12-27")

    def test_leaves_date_alone_when_page_has_no_match(self):
        extracted = {"date": "2026-12-27"}
        self.assertEqual(
            poll.align_event_year(extracted, "Dates on page: 2025-12-20")["date"],
            "2026-12-27",
        )

    def test_no_page_dates_keeps_extracted_date(self):
        extracted = {"date": "2026-12-27"}
        self.assertEqual(
            poll.align_event_year(extracted, "Page title: X")["date"],
            "2026-12-27",
        )


if __name__ == "__main__":
    unittest.main()
