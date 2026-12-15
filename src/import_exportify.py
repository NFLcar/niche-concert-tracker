"""Import artists from an Exportify CSV into data/artists.json."""

import csv
import json
import re
import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
ARTISTS_PATH = DATA_DIR / "artists.json"


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "artist"


def import_csv(csv_path: Path) -> None:
    artists = json.loads(ARTISTS_PATH.read_text(encoding="utf-8"))
    existing = {a["name_en"].lower() for a in artists}
    added = 0

    with csv_path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            raw = row.get("Artist Name(s)", "")
            for name in raw.split(";"):
                name = name.strip()
                if not name or name.lower() in existing:
                    continue
                existing.add(name.lower())
                artists.append({
                    "id": slugify(name),
                    "name_en": name,
                    "name_he": "",
                    "aliases": [name],
                    "spotify_id": "",
                    "ig_handle": "",
                    "alert_mode": "digest",
                    "needs_mapping": True,
                })
                added += 1

    ARTISTS_PATH.write_text(
        json.dumps(artists, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"[Exportify] Imported {added} new artists (total: {len(artists)}).")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python src/import_exportify.py <path_to_csv>")
    import_csv(Path(sys.argv[1]))
