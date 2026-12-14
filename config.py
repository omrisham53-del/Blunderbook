"""
Player-specific configuration, shared by every script in the pipeline. This
is the one file that should ever need editing to point the whole system at
a different chess.com account, time control, or local Stockfish install --
nothing downstream should hardcode a username, "rapid"/"600", or a path.

Reads config.json (gitignored, personal -- copy
config.example.json and fill it in) with env-var overrides on top, for
quick one-off testing without touching the file:
    CHESS_USERNAME, CHESS_TIME_CLASS, CHESS_TIME_CONTROL, STOCKFISH_PATH,
    CHESS_OUTPUT_DIR
"""

import json
import os
import shutil
import sys
from pathlib import Path

CONFIG_PATH = Path(__file__).parent / "config.json"

_DEFAULTS = {
    "username": None,
    "time_class": "rapid",
    "time_control": "600",
    "stockfish_path": None,
    "output_dir": None,
}


def _load():
    cfg = dict(_DEFAULTS)
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    cfg["username"] = os.environ.get("CHESS_USERNAME", cfg["username"])
    cfg["time_class"] = os.environ.get("CHESS_TIME_CLASS", cfg["time_class"])
    cfg["time_control"] = os.environ.get("CHESS_TIME_CONTROL", cfg["time_control"])
    cfg["stockfish_path"] = os.environ.get("STOCKFISH_PATH", cfg["stockfish_path"])
    cfg["output_dir"] = os.environ.get("CHESS_OUTPUT_DIR", cfg["output_dir"])
    return cfg


_cfg = _load()

# Lowercased, matching chess.com's own username casing in PGN headers.
USERNAME = _cfg["username"].lower() if _cfg["username"] else None
TIME_CLASS = _cfg["time_class"]
TIME_CONTROL = _cfg["time_control"]


def _parse_time_control():
    """chess.com's time_control is 'base' (e.g. "600") or 'base+increment'
    (e.g. "180+2"), both in seconds. Returns (base_seconds, increment_seconds),
    either None if the string can't be parsed."""
    tc = TIME_CONTROL or ""
    base_str, _, inc_str = tc.partition("+")
    try:
        base = float(base_str)
    except ValueError:
        return None, None
    try:
        inc = float(inc_str) if inc_str else 0.0
    except ValueError:
        inc = 0.0
    return base, inc


BASE_SECONDS, INCREMENT_SECONDS = _parse_time_control()

# Where generated reports and the drill board get written. Resolved rather
# than hardcoded because this pipeline lives in two different shapes: inside
# a larger repo that already has a  folder, and as a
# standalone downloaded copy where no such folder exists. In the standalone
# case everything lands in an output/ folder next to these scripts, created
# on demand -- so a freshly-downloaded copy writes somewhere sensible with
# zero configuration. "output_dir" in config.json overrides both.
def _resolve_output_dir():
    configured = _cfg.get("output_dir")
    if configured:
        return Path(configured).expanduser()
    in_repo = Path(__file__).resolve().parents[2] / "projects" / "chess"
    if in_repo.is_dir():
        return in_repo
    return Path(__file__).parent / "output"


OUTPUT_DIR = _resolve_output_dir()


def output_path(filename: str) -> Path:
    """A writable path for one generated file, creating the output folder the
    first time anything needs it."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR / filename


_SETUP_HINT = (
    'No chess.com username configured. Copy config.example.json to '
    'config.json and fill in your username (see the manual, '
    '"First run").'
)


def require_username() -> str:
    if not USERNAME:
        sys.exit(_SETUP_HINT)
    return USERNAME


# The one place a brand-new user is told to drop whatever file they
# downloaded from the Stockfish website, no renaming required -- this is
# checked before PATH or anything OS-specific, so "put the file here" is a
# single instruction that works identically on every operating system.
ENGINE_DIR = Path(__file__).parent / "engine"

# Common per-OS install locations, checked only as a last resort, after
# config.json, the engine/ folder, and PATH all come up empty -- covers
# someone who already had Stockfish set up some other way before finding
# this project (Homebrew, apt, an existing install elsewhere).
_FALLBACK_LOCATIONS = {
    "win32": [
        "~/Documents/stockfish/stockfish-windows-x86-64-avx2.exe",
        "C:/stockfish/stockfish-windows-x86-64-avx2.exe",
    ],
    "darwin": [
        "/opt/homebrew/bin/stockfish",
        "/usr/local/bin/stockfish",
    ],
    "linux": [
        "/usr/games/stockfish",
        "/usr/local/bin/stockfish",
        "/usr/bin/stockfish",
    ],
}

_IGNORED_SUFFIXES = {".txt", ".md", ".zip", ".gitkeep"}


def _find_in_engine_dir():
    """Any real file dropped into engine/, however it's named -- Stockfish's
    own download filenames change across platforms and versions, so this
    doesn't try to guess one. Prefers a filename containing "stockfish" if
    there's more than one candidate (e.g. the user unzipped their download
    straight into this folder and other files came along with it)."""
    if not ENGINE_DIR.exists():
        return None
    candidates = [p for p in ENGINE_DIR.rglob("*")
                  if p.is_file() and p.suffix.lower() not in _IGNORED_SUFFIXES]
    if not candidates:
        return None
    named = [c for c in candidates if "stockfish" in c.name.lower()]
    return str((named or candidates)[0])


def find_stockfish() -> str:
    """Resolve the local Stockfish binary. Checked in order: config.json's
    stockfish_path (or the STOCKFISH_PATH env var), the engine/ folder next
    to these scripts, the system PATH, then a short list of common per-OS
    install locations. Exits with a pointer to the manual rather than a
    bare traceback if none of that turns anything up -- this is almost
    always a first-run setup gap, not a bug."""
    if _cfg["stockfish_path"]:
        configured = Path(_cfg["stockfish_path"]).expanduser()
        if configured.exists():
            return str(configured)
        sys.exit(f'stockfish_path in config.json does not exist: "{configured}"')

    in_engine_dir = _find_in_engine_dir()
    if in_engine_dir:
        return in_engine_dir

    on_path = shutil.which("stockfish")
    if on_path:
        return on_path

    for raw in _FALLBACK_LOCATIONS.get(sys.platform, []):
        candidate = Path(raw).expanduser()
        if candidate.exists():
            return str(candidate)

    sys.exit(
        "Could not find a Stockfish binary. Install it (see the manual, \"Install "
        "Stockfish\") and drop the file you downloaded into the engine/ folder next "
        "to these scripts -- or set \"stockfish_path\" in config.json "
        "to its full path."
    )
