"""
One-time sync of Lichess's openly-licensed puzzle database (CC0), filtered
to a rating band around your own level. Downloaded as a data file -- no
account and no use of the site itself is required. See
the project README.

The rating band defaults to YOUR current rating +/- 200, read from the games
already fetched into the local database (falling back to chess.com's public
stats API, then to a stated neutral default if neither is available). The
point of these puzzles isn't raw tactical difficulty -- it's volume at
roughly the difficulty you actually play at, mixed in with your own quiet
positions so you can never assume a drill has a win in it. Full DB is
~307MB compressed / several GB of rows; streamed and filtered without ever
materializing the whole thing on disk.

Usage:
    python sync_puzzles.py                  # auto band around your rating
    python sync_puzzles.py --min 1000 --max 1400
"""

import argparse
import csv
import io
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

import zstandard

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
import store  # noqa: E402

BAND_HALF_WIDTH = 400  # stored pool: deliberately wide, see the note in drills.py.
# The pool is synced once from a 300MB download, but a player's rating moves. Rather
# than re-download when it drifts, store a wide band here and let drills.py narrow to
# the player's CURRENT rating at selection time, every single run.
# Only used when a rating genuinely cannot be determined -- roughly the middle
# of the range this system is aimed at, stated out loud rather than silently
# assumed, so anyone it is wrong for knows to pass --min/--max.
NEUTRAL_DEFAULT_RATING = 1200

URL = "https://database.lichess.org/lichess_db_puzzle.csv.zst"
RAW_PATH = Path(__file__).parent / "lichess_db_puzzle.csv.zst"
OUT_PATH = Path(__file__).parent / "puzzles_filtered.csv"


def current_rating() -> tuple[int, str]:
    """Your rating, for centering the puzzle band. Prefers the local database
    (the most recent fetched game already carries it, so this costs nothing
    and needs no network), then chess.com's public stats API, then a stated
    default."""
    try:
        conn = store.get_conn()
        row = conn.execute(
            "SELECT my_rating FROM games WHERE my_rating IS NOT NULL "
            "AND time_class = ? AND time_control = ? "
            "ORDER BY end_date DESC, end_time DESC LIMIT 1",
            (config.TIME_CLASS, config.TIME_CONTROL),
        ).fetchone()
        if row and row["my_rating"]:
            return int(row["my_rating"]), "your most recent game in the local database"
    except Exception:
        pass

    if config.USERNAME:
        try:
            req = urllib.request.Request(
                f"https://api.chess.com/pub/player/{config.USERNAME}/stats",
                headers={"User-Agent": "Blunderbook/1 (personal chess-review script; "
                                        "github.com/omrisham53-del/Blunderbook)"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                stats = json.loads(resp.read().decode("utf-8"))
            rating = stats.get(f"chess_{config.TIME_CLASS}", {}).get("last", {}).get("rating")
            if rating:
                return int(rating), "chess.com's public stats API"
        except Exception:
            pass

    return NEUTRAL_DEFAULT_RATING, ("a neutral default -- no rating found, so pass "
                                     "--min/--max if this is far off your level")


def download_if_missing():
    if RAW_PATH.exists():
        print(f"Using cached {RAW_PATH} ({RAW_PATH.stat().st_size / 1e6:.0f} MB).")
        return
    print(f"Downloading {URL} (about 300 MB -- the bar below is real progress, not a hang)...")
    # Shells out to curl rather than urllib: Python's bundled CA store has a stale
    # Let's Encrypt intermediate in this environment (confirmed via openssl -- the
    # leaf cert itself is valid), while curl validates against Windows's own
    # live-updated trust store. Real validation either way, just not stale.
    subprocess.run(["curl", "-#", "-o", str(RAW_PATH), URL], check=True)
    print(f"Downloaded {RAW_PATH.stat().st_size / 1e6:.0f} MB.")


def filter_and_write(rating_min: int, rating_max: int, pool_size: int):
    """Reservoir-samples (Algorithm R) down to pool_size while streaming --
    1.6M+ rows match a typical rating band, far more than any realistic
    working pool needs, so this avoids ever materializing the full match set."""
    import random
    random.seed(42)  # reproducible pool across re-runs, not security-sensitive

    dctx = zstandard.ZstdDecompressor()
    reservoir = []
    matched = 0
    seen = 0
    with open(RAW_PATH, "rb") as compressed:
        with dctx.stream_reader(compressed) as reader:
            text_stream = io.TextIOWrapper(reader, encoding="utf-8")
            r = csv.reader(text_stream)
            header = next(r)
            idx = {name: i for i, name in enumerate(header)}
            for row in r:
                seen += 1
                try:
                    rating = int(row[idx["Rating"]])
                except (ValueError, IndexError):
                    continue
                if rating_min <= rating <= rating_max:
                    record = [row[idx["PuzzleId"]], row[idx["FEN"]], row[idx["Moves"]],
                              rating, row[idx["Themes"]]]
                    matched += 1
                    if len(reservoir) < pool_size:
                        reservoir.append(record)
                    else:
                        j = random.randint(0, matched - 1)
                        if j < pool_size:
                            reservoir[j] = record
                if seen % 500000 == 0:
                    print(f"  scanned {seen:,}, matched {matched:,}, reservoir full: {len(reservoir) >= pool_size}")

    with open(OUT_PATH, "w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(["PuzzleId", "FEN", "Moves", "Rating", "Themes"])
        writer.writerows(reservoir)

    print(f"Done: {matched:,} puzzles matched [{rating_min}, {rating_max}] out of {seen:,} scanned; "
          f"reservoir-sampled down to {len(reservoir):,}.")
    print(f"Written to {OUT_PATH} ({OUT_PATH.stat().st_size / 1e3:.0f} KB)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--min", type=int, default=None,
                         help="Lower end of the rating band (default: your rating - 200)")
    parser.add_argument("--max", type=int, default=None,
                         help="Upper end of the rating band (default: your rating + 200)")
    parser.add_argument("--pool-size", type=int, default=3000)
    parser.add_argument("--keep-raw", action="store_true", help="Keep the downloaded .zst (default: delete after filtering)")
    args = parser.parse_args()

    rating_min, rating_max = args.min, args.max
    if rating_min is None or rating_max is None:
        rating, source = current_rating()
        print(f"Centering the puzzle band on {rating} (from {source}).")
        rating_min = rating_min if rating_min is not None else rating - BAND_HALF_WIDTH
        rating_max = rating_max if rating_max is not None else rating + BAND_HALF_WIDTH
    print(f"Puzzle rating band: {rating_min}-{rating_max}.")

    download_if_missing()
    filter_and_write(rating_min, rating_max, args.pool_size)
    if not args.keep_raw and RAW_PATH.exists():
        RAW_PATH.unlink()
        print("Removed cached raw download (re-run will re-fetch if needed).")


if __name__ == "__main__":
    main()
