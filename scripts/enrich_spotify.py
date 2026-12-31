#!/usr/bin/env python3
"""Enrich albums.csv with direct Spotify album URLs and cover art thumbnails.

Uses Spotify's Client Credentials flow (no user login required).
Credentials are read from SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET
environment variables, or from a local .secrets file in the repo root.
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "albums.csv"
SECRETS_PATH = ROOT / ".secrets"
FIELDNAMES = ["artist", "album", "spotify_link", "thumbnail", "source"]


def load_secrets_file(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" in line:
            key, val = line.split("=", 1)
        elif ":" in line:
            key, val = line.split(":", 1)
        else:
            continue
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and val and key not in os.environ:
            os.environ[key] = val


def get_token(client_id: str, client_secret: str) -> str:
    creds = f"{client_id}:{client_secret}".encode("utf-8")
    b64 = base64.b64encode(creds).decode("ascii")
    data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("utf-8")
    req = urllib.request.Request(
        "https://accounts.spotify.com/api/token",
        data=data,
        headers={
            "Authorization": f"Basic {b64}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload["access_token"]


def norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = s.lower()
    s = s.replace("wanna", "want to")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def spotify_search(token: str, query: str, limit: int = 5) -> list[dict]:
    params = urllib.parse.urlencode({"q": query, "type": "album", "limit": limit})
    url = f"https://api.spotify.com/v1/search?{params}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data.get("albums", {}).get("items", [])
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                wait = int(e.headers.get("Retry-After", "2")) + 1
                print(f"  Rate limited, waiting {wait}s…", flush=True)
                time.sleep(wait)
                continue
            raise
    return []


def score_candidate(item: dict, artist: str, album: str) -> int:
    target_a = norm(artist)
    target_t = norm(album)
    # Handle Haywire / Haywire 617
    if target_a == "haywire 617":
        target_a = "haywire"

    cand_t = norm(item.get("name", ""))
    cand_artists = [norm(a.get("name", "")) for a in item.get("artists", [])]

    artist_match = any(
        ca == target_a or target_a in ca or ca in target_a for ca in cand_artists if ca
    )
    if not artist_match:
        return 0

    if cand_t == target_t:
        score = 100
    elif target_t in cand_t or cand_t in target_t:
        score = 80
    else:
        return 0

    # Prefer full albums over singles when both match
    if item.get("album_type") == "album":
        score += 10
    elif item.get("album_type") == "ep":
        score += 5
    return score


def find_album(token: str, artist: str, album: str) -> dict | None:
    clean_artist = artist.replace('"', "")
    clean_album = album.replace('"', "")
    queries = [
        f'album:"{clean_album}" artist:"{clean_artist}"',
        f"{clean_artist} {clean_album}",
    ]
    for q in queries:
        items = spotify_search(token, q, limit=5)
        scored = sorted(
            ((score_candidate(it, artist, album), it) for it in items),
            key=lambda x: x[0],
            reverse=True,
        )
        if scored and scored[0][0] > 0:
            return scored[0][1]
        time.sleep(0.15)
    return None


def is_direct_album_url(url: str) -> bool:
    return bool(url) and "open.spotify.com/album/" in url


def save_csv(rows: list[dict]) -> None:
    with CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in FIELDNAMES})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-query even rows that already have direct Spotify album links.",
    )
    args = parser.parse_args()

    load_secrets_file(SECRETS_PATH)
    client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print(
            "Error: SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET must be set "
            "in the environment or in .secrets.",
            file=sys.stderr,
        )
        return 1

    print("Requesting Spotify token…", flush=True)
    token = get_token(client_id, client_secret)

    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    matched = 0
    skipped = 0
    missed = []

    for i, row in enumerate(rows, 1):
        artist = (row.get("artist") or "").strip()
        album = (row.get("album") or "").strip()
        current_link = (row.get("spotify_link") or "").strip()

        if not args.force and is_direct_album_url(current_link):
            skipped += 1
            continue

        item = find_album(token, artist, album)
        if item:
            url = item.get("external_urls", {}).get("spotify", "")
            images = item.get("images") or []
            thumb = images[0]["url"] if images else row.get("thumbnail", "")
            row["spotify_link"] = url
            if thumb:
                row["thumbnail"] = thumb
            matched += 1
            print(f"[{i:3d}/{len(rows)}] HIT  {artist} — {album} -> {url}", flush=True)
        else:
            missed.append(f"{artist} — {album}")
            print(f"[{i:3d}/{len(rows)}] MISS {artist} — {album}", flush=True)

        if (matched + len(missed)) % 25 == 0:
            save_csv(rows)
        time.sleep(0.15)

    save_csv(rows)

    print(
        f"\nDone: {matched} updated, {skipped} already direct, {len(missed)} missed."
    )
    if missed:
        print("Missed:")
        for m in missed:
            print(f"  - {m}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
