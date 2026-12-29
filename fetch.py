"""
Pull games from the chess.com public API (no auth, no membership) and store
them locally.

Usage:
    python fetch.py              # fetch all archive months
    python fetch.py --since 2026-07   # only months >= this one
"""

import argparse
import sys
import time
import urllib.request
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import store  # noqa: E402
import config  # noqa: E402

USERNAME = config.require_username()
API_BASE = f"https://api.chess.com/pub/player/{USERNAME}"
HEADERS = {"User-Agent": "Blunderbook/1 (personal chess-review script; "
                         "github.com/omrisham53-del/Blunderbook)"}
# A plain, honest User-Agent rather than a spoofed browser one -- chess.com's
# API docs ask for something identifying, and a client that claims to be
# Mozilla/5.0 while sending none of a browser's other fingerprint headers
# tends to look MORE suspicious to bot protection, not less.


def fetch_json(url: str, attempts: int = 4) -> dict:
    """chess.com rate-limits its public API, so a burst of requests can come
    back 429 or 403 even when nothing is wrong -- retry with backoff rather
    than dumping a traceback on someone who has done nothing except play too
    many games. A genuinely wrong username (404) fails immediately with a
    plain message instead of being retried pointlessly."""
    req = urllib.request.Request(url, headers=HEADERS)
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                sys.exit(
                    f'chess.com has no such player: "{USERNAME}". Check the spelling '
                    f"against your profile page, then fix \"username\" in config.json "
                    f"(or re-run the setup wizard)."
                )
            if exc.code not in (403, 429, 500, 502, 503) or attempt == attempts:
                raise
            wait = 2 ** attempt
            print(f"  chess.com returned {exc.code}; waiting {wait}s and retrying "
                  f"({attempt}/{attempts - 1})...")
            time.sleep(wait)
        except urllib.error.URLError as exc:
            if attempt == attempts:
                sys.exit(f"Could not reach chess.com ({exc.reason}). Check your "
                          f"internet connection and try again.")
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def list_archives() -> list:
    return fetch_json(f"{API_BASE}/games/archives")["archives"]


def result_word(raw_result: str) -> str:
    """Map chess.com's per-player result string to win/loss/draw."""
    if raw_result == "win":
        return "win"
    if raw_result in ("agreed", "repetition", "stalemate", "insufficient",
                       "50move", "timevsinsufficient"):
        return "draw"
    return "loss"


def extract_game(raw: dict) -> dict | None:
    white = raw.get("white", {})
    black = raw.get("black", {})
    white_user = white.get("username", "").lower()
    black_user = black.get("username", "").lower()

    if white_user == USERNAME:
        my_color, opp = "white", black
        my_raw_result = white.get("result")
    elif black_user == USERNAME:
        my_color, opp = "black", white
        my_raw_result = black.get("result")
    else:
        return None  # shouldn't happen on our own archive, but skip defensively

    me = white if my_color == "white" else black
    pgn = raw.get("pgn", "")
    termination = ""
    for line in pgn.splitlines():
        if line.startswith("[Termination "):
            termination = line.split('"')[1]
            break

    ply_count = pgn.count(". ") if pgn else None  # rough, refined properly in clock.py

    return {
        "url": raw.get("url"),
        "pgn": pgn,
        "white": white.get("username"),
        "black": black.get("username"),
        "white_elo": white.get("rating"),
        "black_elo": black.get("rating"),
        "my_color": my_color,
        "my_rating": me.get("rating"),
        "opp_rating": opp.get("rating"),
        "result": None,  # not provided at this granularity by the API; PGN has it if ever needed
        "my_result": result_word(my_raw_result),
        "termination": termination,
        "time_class": raw.get("time_class"),
        "time_control": raw.get("time_control"),
        "end_date": time.strftime("%Y-%m-%d", time.gmtime(raw.get("end_time", 0))),
        "end_time": time.strftime("%H:%M:%S", time.gmtime(raw.get("end_time", 0))),
        "ply_count": ply_count,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since", default=None, help="Only fetch archive months >= YYYY-MM")
    parser.add_argument("--rapid-only", action="store_true", default=True,
                         help=f"Only store {config.TIME_CLASS} {config.TIME_CONTROL} games "
                              f"(default: on; time class/control come from config.json)")
    args = parser.parse_args()

    conn = store.init_db()
    try:
        archives = list_archives()
    except urllib.error.HTTPError as exc:
        sys.exit(f"chess.com is blocking requests right now ({exc.code}, even after "
                  f"retrying). This usually clears on its own -- wait a few minutes and "
                  f"run this again.")
    if args.since:
        since_key = args.since.replace("-", "/")
        archives = [a for a in archives if a.rsplit("/", 2)[-2] + "/" + a.rsplit("/", 1)[-1] >= since_key]

    # Newest month first: if chess.com blocks partway through (rate limiting
    # or a bot challenge), whatever gets lost is the oldest, least relevant
    # games rather than this month's.
    archives = list(reversed(archives))

    total_seen = 0
    total_new = 0
    by_class = {}
    months_done = 0

    for i, archive_url in enumerate(archives):
        try:
            data = fetch_json(archive_url)
        except urllib.error.HTTPError as exc:
            print(f"\nchess.com is still blocking requests after retrying ({exc.code}). "
                  f"Stopping here instead of losing what's already stored.")
            print(f"Got through {months_done}/{len(archives)} months before this happened "
                  f"-- those games are saved. Run `python fetch.py` again in a few minutes; "
                  f"this usually clears on its own.")
            break
        months_done += 1
        for raw in data.get("games", []):
            total_seen += 1
            tc = raw.get("time_class")
            by_class[tc] = by_class.get(tc, 0) + 1
            if args.rapid_only and not (tc == config.TIME_CLASS
                                         and raw.get("time_control") == config.TIME_CONTROL):
                continue
            game = extract_game(raw)
            if game is None or not game["url"]:
                continue
            before = conn.execute(
                "SELECT 1 FROM games WHERE url = ?", (game["url"],)
            ).fetchone()
            store.insert_game(conn, game)
            if not before:
                total_new += 1
        if i < len(archives) - 1:
            time.sleep(1)  # a small gap between months, gentler on rate limiting

    print(f"Scanned {months_done}/{len(archives)} archive months, {total_seen} total games ({dict(by_class)}).")
    print(f"Stored {total_new} new {config.TIME_CLASS} {config.TIME_CONTROL} games.")
    n = conn.execute(
        "SELECT COUNT(*) AS n FROM games WHERE time_class = ? AND time_control = ?",
        (config.TIME_CLASS, config.TIME_CONTROL),
    ).fetchone()["n"]
    print(f"DB now holds {n} {config.TIME_CLASS} {config.TIME_CONTROL} games total.")


if __name__ == "__main__":
    main()
