"""
Interactive, beginner-friendly setup. Run this once, the first time, instead
of hand-editing config.json. Double-click setup.bat (Windows) or
setup.command (Mac); on Linux, open a terminal in this folder and run
`python3 setup_wizard.py` directly.

Usage:
    python setup_wizard.py
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
CONFIG_PATH = HERE / "config.json"


def ask(prompt, default=None, required=False):
    suffix = f" [{default}]" if default is not None else ""
    sys.stdout.flush()
    while True:
        answer = input(f"{prompt}{suffix}: ").strip()
        if answer:
            return answer
        if default is not None:
            return default
        if not required:
            return ""
        print("  Need something here -- give it another try.")


def main():
    print("=" * 62)
    print("  Welcome! Let's get your chess pipeline set up.")
    print("=" * 62)
    print("\nA few quick questions, then I'll handle the rest.\n")

    if CONFIG_PATH.exists():
        redo = ask("You've already got a config.json. Set up again and replace it?",
                   default="n")
        if redo.lower() not in ("y", "yes"):
            print("\nNo changes made. You're already set up -- see the manual for what to run next.")
            return

    print("Just your username -- no password, no API key, nothing to log into. Chess.com's")
    print("full game history is already public for every account; this only reads the same")
    print("thing your own profile page shows.\n")
    username = ask("What's your chess.com username? (exactly as it appears on your profile)",
                    required=True)
    time_class = ask("What do you mostly play -- rapid, blitz, or bullet?", default="rapid")

    print("\nNow the exact time control, in chess.com's own format. A couple of examples:")
    print("  600      = 10 minutes, no added time per move")
    print("  180+2    = 3 minutes, plus 2 seconds added after every move")
    print("If you're not sure, open your chess.com profile's Game Archive and check what it")
    print("says under one of your recent games -- or just press Enter for the common default.")
    time_control = ask("Time control", default="600")

    config = {
        "username": username.lower(),
        "time_class": time_class.lower(),
        "time_control": time_control,
        "stockfish_path": None,
    }
    CONFIG_PATH.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print("\nSaved. Your settings are in config.json if you ever want to change them by hand.")

    print("\nInstalling two small helper packages this needs (this is normal, just a moment)...")
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check",
             "-r", str(HERE / "requirements.txt")],
            check=True,
        )
        print("Done.")
    except Exception:
        print("That didn't go through on its own. Close this and run setup.bat / "
              "setup.command / setup.sh again -- it builds a private Python environment "
              "for this project first, which avoids the usual \"externally managed "
              "environment\" pip error on newer Python installs.")
        return

    print("\nLast check -- making sure Stockfish is where it's expected.")
    sys.path.insert(0, str(HERE))
    import config as cfg
    try:
        found = cfg.find_stockfish()
        print(f"Found it: {found}")
    except SystemExit as exc:
        print(str(exc))
        print("\nYou can still finish setup -- just drop the Stockfish program into the")
        print("engine/ folder (next to this script) before running anything else.")

    print("\nOne optional extra. Alongside drills built from your own games, this can")
    print("mix in tactics puzzles matched to your rating, so you can never assume a")
    print("drill has a win in it. That needs a one-time download from Lichess's free")
    print("puzzle database -- about 300 MB, filtered down and then deleted.")
    print("You can skip it now and run sync_puzzles.py any time later.")
    want_puzzles = ask("Download the puzzle database now?", default="n")
    if want_puzzles.lower() in ("y", "yes"):
        sys.stdout.flush()
        subprocess.run([sys.executable, str(HERE / "sync_puzzles.py")])

    print("\n" + "=" * 62)
    print("  You're set up.")
    print("=" * 62)

    run_now = ask("\nWant me to pull your games and run a quick first analysis now?", default="y")
    if run_now.lower() in ("y", "yes"):
        sys.stdout.flush()
        subprocess.run([sys.executable, str(HERE / "run_session.py")])
    else:
        print("\nNo problem -- whenever you're ready, double-click update.bat / update.command,")
        print("or run `python run_session.py` yourself.")


if __name__ == "__main__":
    main()
