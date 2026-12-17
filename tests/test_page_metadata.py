import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from page_metadata import extract_page_hints, is_instagram_url, is_ticketing_url  # noqa: E402


class TicketingUrlTests(unittest.TestCase):
    def test_allows_tracked_domains_and_subdomains(self):
        for url in (
            "https://tickchak.co.il/112157",
            "https://live.tickchak.co.il/aharon-razel",
            "https://www.eventer.co.il/tai108",
            "https://eventbuzz.co.il/zerosugar",
            "https://go-show.co.il/event/1",
            "https://www.makore.co.il/browse/venue/x",
            "https://web.vibez.io/events/20dff9ed-ad5a-4c40-b48c-4ec89f24bb9f",
            "http://TICKCHAK.CO.IL/1?ref=nwc",
        ):
            with self.subTest(url=url):
                self.assertTrue(is_ticketing_url(url))

    def test_rejects_redirects_other_domains_and_bad_schemes(self):
        for url in (
            "",
            "https://www.google.com/goto?url=abc",
            "https://tickchak.co.il.evil.com/event",
            "https://nottickchak.co.il/event",
            "javascript:alert(1)",
            "ftp://tickchak.co.il/event",
        ):
            with self.subTest(url=url):
                self.assertFalse(is_ticketing_url(url))


class InstagramUrlTests(unittest.TestCase):
    def test_allows_instagram_urls_only(self):
        for url in (
            "https://www.instagram.com/p/abc123/",
            "https://instagram.com/reel/xyz/",
            "https://www.instagram.com/artistname/",
        ):
            with self.subTest(url=url):
                self.assertTrue(is_instagram_url(url))

        for url in (
            "",
            "https://www.google.com/goto?url=abc",
            "https://instagram.com.evil.com/p/abc",
            "https://notinstagram.com/p/abc",
            "javascript:alert(1)",
        ):
            with self.subTest(url=url):
                self.assertFalse(is_instagram_url(url))


class ExtractPageHintsTests(unittest.TestCase):
    def test_extracts_json_ld_event_without_visible_text(self):
        html = """<!doctype html>
        <html><head>
          <title>Tickchak event</title>
          <meta property="og:description" content="Buy tickets now">
          <script type="application/ld+json">
          {
            "@context": "http://schema.org/",
            "@type": "Event",
            "name": "מופע שלום",
            "startDate": "2026-12-24T20:00:00+02:00",
            "location": {
              "@type": "Place",
              "name": "האולם הגדול",
              "address": {"@type": "PostalAddress", "addressLocality": "ירושלים"}
            },
            "offers": [{"@type": "Offer", "url": "https://tickchak.co.il/123/form"}],
            "description": "מופע חג"
          }
          </script>
        </head><body><p>SHOULD NOT BE SENT</p><script>var ignored = 1;</script></body></html>"""
        hints = extract_page_hints(html, url="https://tickchak.co.il/123")
        self.assertIn("Page URL: https://tickchak.co.il/123", hints)
        self.assertIn("Page title: Tickchak event", hints)
        self.assertIn("OG description: Buy tickets now", hints)
        self.assertIn("Structured event data:", hints)
        self.assertIn("name: מופע שלום", hints)
        self.assertIn("startDate: 2026-12-24T20:00:00+02:00", hints)
        self.assertIn("location: האולם הגדול, ירושלים", hints)
        self.assertIn("ticketUrl: https://tickchak.co.il/123/form", hints)
        self.assertNotIn("SHOULD NOT BE SENT", hints)

    def test_falls_back_to_visible_text_without_json_ld(self):
        html = """<html><head><title>Event page</title></head>
        <body><style>.x{color:red}</style><h1>Artist Live</h1>
        <p>20.12.2026 · Tel Aviv · Haezor</p>
        <script>window.tracker = "ignore";</script></body></html>"""
        hints = extract_page_hints(html, url="https://www.eventer.co.il/x")
        self.assertIn("Page title: Event page", hints)
        self.assertIn("Artist Live", hints)
        self.assertIn("20.12.2026", hints)
        self.assertNotIn("color:red", hints)
        self.assertNotIn("window.tracker", hints)

    def test_includes_iso_dates_from_scripts(self):
        html = """<html><head><title>Vibez event</title></head><body>
        <script>self.__next_f.push([1,"{\\"start\\":\\"2025-12-27T18:00:00\\"}"])</script>
        </body></html>"""
        hints = extract_page_hints(html, url="https://web.vibez.io/events/x")
        self.assertIn("Dates on page: 2025-12-27", hints)

    def test_handles_graph_and_malformed_json_ld(self):
        html = """<html><head><script type="application/ld+json">{bad json</script>
        <script type="application/ld+json">{"@graph": [
          {"@type": "MusicEvent", "name": "Show One", "startDate": "2027-01-02"},
          {"@type": "Festival", "name": "Show Two", "startDate": "2027-02-03"}
        ]}</script></head><body></body></html>"""
        hints = extract_page_hints(html)
        self.assertIn("name: Show One", hints)
        self.assertIn("name: Show Two", hints)
        self.assertNotIn("Page text:", hints)


if __name__ == "__main__":
    unittest.main()
