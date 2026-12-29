# Blunderbook

Train on the games you actually played.

**[blunderbook site](https://omrisham53-del.github.io/Blunderbook/)** · **[setup guide](https://omrisham53-del.github.io/Blunderbook/setup.html)**

Blunderbook pulls your own chess.com games, analyses them with a local Stockfish engine, finds the patterns behind how you actually lose, and turns your real mistakes into a drill board you can play in a browser.

**Puzzles always tell you a win is there. Real games never do.** That is the gap this closes. Alongside your own blunders, the drill board mixes in quiet positions from your games where the right answer is simply not to lose anything, so the drill appearing tells you nothing about whether a tactic exists. You have to read the board.

Everything runs on your machine. Your games, your database, your engine. Nothing is uploaded anywhere.

---

## What it does

- **Fetches** your full game archive from chess.com's public API into a local SQLite database.
- **Parses the clock** on every move, so time spent and time remaining become analysable data rather than something you half-remember.
- **Analyses** positions with Stockfish at depth 18 and records the centipawn loss of every move you played.
- **Finds the patterns.** Single-move collapses, leads that erode slowly with no single blunder, whether your mistakes come from fast moves or slow ones, how you play right after your opponent errs, blunder rate by move type and by how much clock you have left.
- **Builds drills** from your own blunders, your own quiet positions, and optionally a rating-matched slice of the Lichess puzzle database, baked into a single self-contained HTML file that works offline.
- **Explains them.** An engine scan assembles the evidence; Claude Code writes the reasoning on top of it.
- **Conversion drills.** Replays positions you actually had winning and makes you convert them against a live engine.

## What you need

- **Python 3.10 or newer.**
- **Stockfish.** Download it, drop the file into the `engine/` folder, don't rename it. No PATH setup, no package manager.
- **A chess.com account.** Only yours. No password or API key -- it reads your public game archive the same way your profile page does. The tool never sees anyone else's games.
- **Claude Code**, and this is not optional. One command, `/chess-review`, runs the whole session routine: it asks what you thought went wrong before showing you anything, then explains what the engine actually found, and writes the explanations onto your drills. The Python underneath produces numbers. `/chess-review` is what turns them into something you can use. **Claude Code has to be opened in this folder**, because that is how it finds the command.

## Getting started

The full walkthrough, written for someone who has never opened a terminal, is here:

**→ [Setup guide](https://omrisham53-del.github.io/Blunderbook/setup.html)**

The short version:

1. Download this repository (green **Code** button, then **Download ZIP**) and unzip it.
2. Install Python if you don't have it.
3. Download Stockfish and drop the file into `engine/`.
4. Double-click `setup.bat` (Windows), `setup.command` (Mac) or `setup.sh` (Linux).

The setup wizard asks three plain questions, writes your config file, installs the two dependencies, checks it can find the engine, and offers to run your first analysis.

After that, a session looks like: play your games, then run `/chess-review` in Claude Code from this folder.

## The four rules it is built around

These are design constraints, not advice, and most of the odd-looking choices in here exist to satisfy them.

1. **Commit before explain.** You write your own read of what went wrong before you see any engine output. The gap between your guess and the engine's answer is the thing actually being measured.
2. **Never state that a win exists.** A drill appearing proves nothing about the position.
3. **Include positions where the right answer is quiet**, or is simply not losing. Otherwise you train for a world where a tactic is always available.
4. **Clock the drills to your real measured per-move time**, so practice is at least as hard as a game rather than easier.

## Layout

| File | Does |
|---|---|
| `setup_wizard.py` | First-run setup. Writes `config.json` for you |
| `run_session.py` | The per-session sequence: fetch, clock, analyse, detect, rebuild drills |
| `fetch.py` | Pulls games from chess.com |
| `clock.py` | Parses per-move clock readings and game phase |
| `engine.py` | Stockfish wrapper |
| `analyze_batch.py` | Resumable bulk analysis, checkpointed per game |
| `detect.py` | Blunder and decay detectors, and the pattern reports |
| `clock_patterns.py` | Seven time-usage patterns, calibrated to your own pace |
| `drills.py` | Builds the drill set |
| `explain_drills.py` | Engine evidence for each drill. Writes no prose |
| `build_board.py` | Bakes the drills into a standalone HTML board |
| `convert.py` | Interactive conversion drills against a live engine |
| `patterns.py` | Finds archive positions matching a structural concept |
| `sync_puzzles.py` | Optional Lichess puzzle pool, filtered to your rating |

Nothing passes data to anything else directly. Every stage reads and writes one SQLite file, which is why any stage can be re-run on its own.

## Privacy

`config.json`, your database, your drill set and the Stockfish binary are all gitignored. Nothing about your games leaves your machine except the requests to chess.com's public API for your own archive.

## Status

Built as a personal learning project and then generalised so other people can run it. It has been tested end to end from a clean copy against an unrelated chess.com account, but it is one person's tool rather than a polished product. Issues and pull requests welcome.

## License

MIT. Use it, change it, redistribute it; just keep the copyright notice, and it comes with no warranty.
