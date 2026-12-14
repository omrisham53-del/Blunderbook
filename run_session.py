"""
The one thing to run after you've played: pulls new games, runs the engine
over them, refreshes the mistake/clock-pattern reports, and rebuilds the
drill board. Also used by setup_wizard.py for the very first run.

Usage:
    python run_session.py           # small batch (fast, good for routine use)
    python run_session.py --full    # analyze your whole unanalyzed archive instead
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

HERE = Path(__file__).parent


def run_step(args, label):
    print(f"\n{label}...")
    result = subprocess.run([sys.executable, str(HERE / args[0])] + args[1:])
    if result.returncode != 0:
        print(f"\nSomething went wrong during \"{label}\". Scroll up to see what it said, "
              f"then check the manual's troubleshooting section.")
        return False
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true",
                         help="analyze your whole unanalyzed archive instead of a small batch")
    args = parser.parse_args()

    analyze_args = ["analyze_batch.py"] if args.full else ["analyze_batch.py", "--limit", "20"]

    steps = [
        (["fetch.py"], "Pulling your games from chess.com"),
        # Must come before the engine pass: this is what populates the moves
        # table with per-move clock readings, time spent and game phase. Skip
        # it and the engine still produces evaluations, but every clock-based
        # analysis downstream silently has nothing to work with.
        (["clock.py"], "Reading the clock out of each game"),
        (analyze_args, "Running the engine over your games"),
        (["detect.py", "--write"], "Finding your real mistakes"),
        (["clock_patterns.py", "--write"], "Checking your clock-usage patterns"),
        (["drills.py", "--write"], "Building your practice drills"),
        (["build_board.py"], "Building your drill board"),
    ]
    for step_args, label in steps:
        if not run_step(step_args, label):
            print("Stopped early -- fix the issue above, then run this again.")
            return

    board = config.OUTPUT_DIR / "drill-board.html"
    print("\nAll done. Open this file in your browser to drill:")
    print(f"  {board}")

    # The drill set carries a written explanation per position, composed by a
    # language model from engine evidence rather than generated here (see the
    # chess-review command). Nothing breaks without them -- the board still
    # scores answers and shows the engine move -- so this is a pointer, not an error.
    drill_set = config.OUTPUT_DIR / "drill-set.json"
    if drill_set.exists():
        try:
            bare = sum(1 for d in json.loads(drill_set.read_text(encoding="utf-8"))
                       if not d.get("explanation"))
        except (ValueError, OSError):
            bare = 0
        if bare:
            print(f"\n{bare} of your drills have no written explanation yet. To add",
                  "them, run /chess-review in Claude Code from this folder.")


if __name__ == "__main__":
    main()
