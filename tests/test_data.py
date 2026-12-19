import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class DataFilesTests(unittest.TestCase):
    def test_docs_data_copies_match_data_folder(self):
        for name in ("artists.json", "events.json", "releases.json"):
            with self.subTest(name=name):
                source = json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))
                docs = json.loads((ROOT / "docs" / "data" / name).read_text(encoding="utf-8"))
                self.assertEqual(source, docs)

    def test_dashboard_csp_hashes_match_inline_blocks(self):
        import base64
        import hashlib
        import re

        html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
        match = re.search(
            r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', html
        )
        self.assertIsNotNone(match)
        csp = match.group(1)
        self.assertIn("default-src 'none'", csp)
        for kind in ("script", "style"):
            blocks = re.findall(rf"<{kind}>([\s\S]*?)</{kind}>", html)
            self.assertTrue(blocks)
            for block in blocks:
                digest = base64.b64encode(
                    hashlib.sha256(block.encode("utf-8")).digest()
                ).decode()
                self.assertIn(f"'sha256-{digest}'", csp)

    def test_state_and_feed_are_valid(self):
        state = json.loads((ROOT / "data" / "state.json").read_text(encoding="utf-8"))
        self.assertIsInstance(state.get("seen_urls"), list)
        self.assertIsInstance(state.get("seen_instagram_urls"), list)
        feed = (ROOT / "docs" / "feed.ics").read_text(encoding="utf-8")
        self.assertIn("BEGIN:VCALENDAR", feed)
        self.assertIn("END:VCALENDAR", feed)


if __name__ == "__main__":
    unittest.main()
