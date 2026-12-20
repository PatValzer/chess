#!/usr/bin/env python3
"""Incrementally archive public Lichess Blitz games as PGN."""

from __future__ import annotations

import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

USERNAME = "pkvpkvpkv"
PAGE_SIZE = 300
ARCHIVE = Path("data/lichess/pkvpkvpkv-blitz.pgn")
API_URL = f"https://lichess.org/api/games/user/{USERNAME}"
GAME_START = re.compile(r"(?m)(?=^\[Event )")
HEADER = re.compile(r'^\[([^ ]+) "((?:\\.|[^"])*)"\]$', re.MULTILINE)


def parse_games(pgn: str) -> list[str]:
    chunks = [part.strip() for part in GAME_START.split(pgn) if part.strip()]
    return chunks


def headers(game: str) -> dict[str, str]:
    return {key: value.replace(r'\"', '"').replace(r"\\", "\\")
            for key, value in HEADER.findall(game)}


def game_id(game: str) -> str:
    site = headers(game).get("Site", "")
    match = re.search(r"lichess\.org/(?:game/)?([A-Za-z0-9]{8})(?:/|$)", site)
    if not match:
        raise ValueError(f"Cannot extract Lichess game ID from Site header: {site!r}")
    return match.group(1)


def game_timestamp(game: str) -> int:
    h = headers(game)
    date = h.get("UTCDate") or h.get("Date")
    clock = h.get("UTCTime") or h.get("Time")
    if not date or not clock or "?" in date or "?" in clock:
        raise ValueError(f"Missing UTCDate/UTCTime in game {game_id(game)}")
    dt = datetime.strptime(f"{date} {clock}", "%Y.%m.%d %H:%M:%S")
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def fetch_page(until: int | None = None, since: int | None = None) -> str:
    params = {
        "max": str(PAGE_SIZE),
        "perfType": "blitz",
        "moves": "true",
        "opening": "true",
    }
    if until is not None:
        params["until"] = str(until)
    if since is not None:
        params["since"] = str(since)

    request = urllib.request.Request(
        f"{API_URL}?{urllib.parse.urlencode(params)}",
        headers={
            "Accept": "application/x-chess-pgn",
            "User-Agent": "pkvpkvpkv-chess-training-archive/1.0",
        },
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 429 or 500 <= exc.code < 600:
                if attempt == 3:
                    raise
                time.sleep(2 ** (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
            time.sleep(2 ** (attempt + 1))
    raise RuntimeError("Lichess request failed after retries")


def load_archive() -> tuple[list[str], set[str], int | None]:
    if not ARCHIVE.exists():
        return [], set(), None
    existing = parse_games(ARCHIVE.read_text(encoding="utf-8"))
    ids = {game_id(game) for game in existing}
    latest = max((game_timestamp(game) for game in existing), default=None)
    return existing, ids, latest


def main() -> None:
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    existing, known_ids, latest_timestamp = load_archive()
    new_games: dict[str, tuple[int, str]] = {}

    if latest_timestamp is not None:
        # A 48-hour overlap protects against delayed exports; IDs remove duplicates.
        # Paginate if more than PAGE_SIZE games fall inside the overlap window.
        since = max(0, latest_timestamp - 48 * 60 * 60 * 1000)
        until = None
        while True:
            pgn = fetch_page(until=until, since=since)
            page = parse_games(pgn)
            if not page:
                break
            for game in page:
                gid = game_id(game)
                if gid not in known_ids:
                    new_games[gid] = (game_timestamp(game), game)
            if len(page) < PAGE_SIZE:
                break
            oldest = min(game_timestamp(game) for game in page)
            next_until = oldest - 1
            if until is not None and next_until >= until:
                raise RuntimeError("Pagination did not move backwards; stopping to avoid duplicates.")
            until = next_until
            time.sleep(1)
    else:
        # First run: walk backwards in bounded pages until the complete public
        # Blitz history has been downloaded.
        until = None
        while True:
            pgn = fetch_page(until=until)
            page = parse_games(pgn)
            if not page:
                break
            for game in page:
                gid = game_id(game)
                if gid not in known_ids:
                    new_games[gid] = (game_timestamp(game), game)
            if len(page) < PAGE_SIZE:
                break
            oldest = min(game_timestamp(game) for game in page)
            next_until = oldest - 1
            if until is not None and next_until >= until:
                raise RuntimeError("Pagination did not move backwards; stopping to avoid duplicates.")
            until = next_until
            time.sleep(1)

    if not new_games:
        print(f"No new Blitz games. Archive contains {len(existing)} games.")
        return

    combined = existing + [
        game for _, game in sorted(new_games.values(), key=lambda item: item[0])
    ]
    ARCHIVE.write_text("\n\n".join(combined).rstrip() + "\n", encoding="utf-8")
    print(f"Added {len(new_games)} games; archive now contains {len(combined)} games.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
