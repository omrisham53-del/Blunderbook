"""
M3 drill generator: builds a drill set as JSON from three sources, shuffled
together.

The mixing is the mechanism, not a convenience (rule 2 and 3 of the four
hard training rules): every Lichess puzzle is by construction solvable,
which would itself be a hint. Interleaving them with your own null positions
-- where the right answer is just not losing -- means you can never assume a
win exists just because a drill showed up.

Known v1 limitation: null-position and puzzle drills accept only the
engine's single top move as correct, even though by definition a null
position often has several equally fine moves. Flagged honestly rather than
building MultiPV tolerance now -- a real v1 scoping decision, not an
oversight.

Sampling is seeded (not re-randomized on every run) so a given drill set's
hand-written explanations (see explain_drills.py) stay valid across
rebuilds. Pass --seed to deliberately get a fresh set.

Explanation-writing rule, learned the hard way (2026-10-21): for
own_blunder drills, NEVER phrase the historical mistake as "X, what you
played" -- that reads as live feedback on the current drill attempt, which
the explanation has no way to know (it's baked in at build time, long
before anyone clicks anything). The drill mechanics already give live,
accurate feedback ("Right"/"Not quite", the actual move the user made).
The explanation text is baked-in color about the REAL GAME this position
came from, which may have nothing to do with whatever the user does in
any given drill session. Always frame it explicitly as "in the real game,
X was played" -- never as present-tense feedback on "you".

Usage:
    python drills.py --write    # writes the output folder's drill-set.json
"""

import argparse
import csv
import json
import random
import sys
from pathlib import Path

import chess
import chess.engine

sys.path.insert(0, str(Path(__file__).parent))
import store  # noqa: E402
import config  # noqa: E402
from engine import fen_before_ply, Engine  # noqa: E402
from detect import _game_trajectory, find_cliffs, CLIFF_THRESHOLD  # noqa: E402

PUZZLES_PATH = Path(__file__).parent / "puzzles_filtered.csv"
NULL_CP_LOSS_MAX = 20     # my move's cp_loss had to be this small to count as "fine"
NULL_EVAL_BAND = 250      # |my-perspective eval| had to be under this -- not already decided
ACCEPT_CP_TOLERANCE = 30  # own_blunder/own_null: moves within this many cp of the best are
                           # also accepted as correct, not just the single top move. Fixes a
                           # real v1 gap (flagged below, then actually hit in practice 2026-10-21):
                           # a null drill telling someone "Not quite" when their move scored
                           # within 20cp of the stored answer undermines the whole category's
                           # point, which is that several moves are genuinely fine here. Lichess
                           # puzzles stay single-answer on purpose -- a puzzle's solution being
                           # unique is what makes it a puzzle, not a quiet position.
PUZZLE_BAND_HALF_WIDTH = 200  # drills land near the player's rating today, not at sync time
MIN_PLY = 10              # below this, a position is probably still book -- not a real decision
                           # point. A "null" drill is supposed to be a quiet moment mid-game, not
                           # move 1 of some game, which trivially satisfies cp_loss/eval filters
                           # without representing anything to actually navigate. Same cutoff
                           # concept as detect.py's BOOK_PLY_CUTOFF.


def _acceptable_moves_uci(eng: Engine, fen: str, primary_uci: str,
                           cp_tolerance: int = ACCEPT_CP_TOLERANCE) -> list:
    """All moves within cp_tolerance of the best move's eval, from the mover's perspective.
    primary_uci is always included even if the multipv scan doesn't surface it for some reason
    (defensive -- the stored 'correct' answer must never stop being accepted)."""
    board = chess.Board(fen)
    color = board.turn
    info = eng.engine.analyse(board, chess.engine.Limit(depth=16), multipv=6)
    accepted = []
    best_eval = None
    for line in info:
        score = line["score"].pov(color).score(mate_score=100000)
        if score is None:
            continue
        if best_eval is None:
            best_eval = score
        if best_eval - score <= cp_tolerance:
            accepted.append(line["pv"][0].uci())
    if primary_uci not in accepted:
        accepted.append(primary_uci)
    return accepted


def _best_move_uci(fen: str, best_move_san: str):
    if not best_move_san:
        return None
    try:
        board = chess.Board(fen)
        move = board.parse_san(best_move_san)
        return move.uci()
    except ValueError:
        return None


def _split_priority(candidates, priority_game_ids, rng):
    """Shuffle candidates, then pull any from priority_game_ids to the front.

    Random draw against the whole archive gives a just-played game no better
    odds than a four-month-old one, so a session's own positions can lose the
    draw entirely -- confirmed 2026-11-02, when today's own_blunder candidates
    existed in the pool and a plain reshuffle still didn't pick any of them.
    Priority games are not guaranteed a slot (there may be more of them than
    `limit`), but they get first claim on it rather than an equal chance.
    """
    rng.shuffle(candidates)
    if not priority_game_ids:
        return candidates
    priority = [c for c in candidates if c["source_game_id"] in priority_game_ids]
    rest = [c for c in candidates if c["source_game_id"] not in priority_game_ids]
    return priority + rest


def own_blunder_drills(conn, limit: int, rng: random.Random, priority_game_ids=None) -> list:
    """Your own blunder positions, one move before the mistake."""
    games = [g for g in store.get_games(conn, config.TIME_CLASS, config.TIME_CONTROL)
             if conn.execute("SELECT 1 FROM evaluations WHERE game_id=? LIMIT 1", (g["id"],)).fetchone()]
    candidates = []
    for g in games:
        traj = _game_trajectory(conn, g)
        for c in find_cliffs(traj):
            if c["ply"] < MIN_PLY:
                continue
            fen = fen_before_ply(g["pgn"], c["ply"])
            if not fen:
                continue
            uci = _best_move_uci(fen, c["best_move_san"])
            if not uci:
                continue
            candidates.append({
                "source": "own_blunder",
                "fen": fen,
                "correct_move_uci": uci,
                "correct_move_san": c["best_move_san"],
                "source_game_id": g["id"],
                "ply": c["ply"],
                "explanation": None,
            })
    candidates = _split_priority(candidates, priority_game_ids, rng)
    return candidates[:limit]


def own_null_drills(conn, limit: int, rng: random.Random, priority_game_ids=None) -> list:
    """Quiet positions from your own games -- the right answer is just not losing."""
    games = [g for g in store.get_games(conn, config.TIME_CLASS, config.TIME_CONTROL)
             if conn.execute("SELECT 1 FROM evaluations WHERE game_id=? LIMIT 1", (g["id"],)).fetchone()]
    candidates = []
    for g in games:
        traj = _game_trajectory(conn, g)
        for row in traj:
            if not row["is_mine"] or row["cp_loss"] is None:
                continue
            if row["ply"] < MIN_PLY:
                continue
            if row["cp_loss"] > NULL_CP_LOSS_MAX:
                continue
            if abs(row["my_eval"]) > NULL_EVAL_BAND:
                continue
            fen = fen_before_ply(g["pgn"], row["ply"])
            if not fen:
                continue
            uci = _best_move_uci(fen, row["best_move_san"])
            if not uci:
                continue
            candidates.append({
                "source": "own_null",
                "fen": fen,
                "correct_move_uci": uci,
                "correct_move_san": row["best_move_san"],
                "source_game_id": g["id"],
                "ply": row["ply"],
                "explanation": None,
            })
    candidates = _split_priority(candidates, priority_game_ids, rng)
    return candidates[:limit]


def _current_rating(conn):
    """The player's rating right now, from their most recent stored game. Used to
    narrow the puzzle pool per run rather than per download."""
    row = conn.execute(
        "SELECT my_rating FROM games WHERE my_rating IS NOT NULL "
        "AND time_class = ? AND time_control = ? "
        "ORDER BY end_date DESC, end_time DESC LIMIT 1",
        (config.TIME_CLASS, config.TIME_CONTROL),
    ).fetchone()
    return int(row["my_rating"]) if row and row["my_rating"] else None


def lichess_puzzle_drills(limit: int, rng: random.Random, conn=None) -> list:
    if not PUZZLES_PATH.exists():
        print("No puzzle pool found, so this set is built purely from your own games. "
              "That works fine -- run sync_puzzles.py if you also want rating-matched "
              "tactics puzzles mixed in.")
        return []
    with open(PUZZLES_PATH, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    # The stored pool spans a wide rating band because it comes from a one-time 300MB
    # download, but the right difficulty moves with the player. Narrow to their current
    # rating on every run, so the drills keep pace without ever re-downloading. Falls
    # back to the whole pool if the band would leave too little to choose from.
    rating = _current_rating(conn) if conn is not None else None
    if rating is not None:
        in_band = [r for r in rows
                   if r.get("Rating", "").isdigit()
                   and abs(int(r["Rating"]) - rating) <= PUZZLE_BAND_HALF_WIDTH]
        if len(in_band) >= limit * 4:
            print(f"Puzzles narrowed to {rating - PUZZLE_BAND_HALF_WIDTH}-"
                  f"{rating + PUZZLE_BAND_HALF_WIDTH} around your current rating "
                  f"({rating}): {len(in_band)} of {len(rows)} in the pool.")
            rows = in_band
        else:
            print(f"Only {len(in_band)} pooled puzzles sit near your rating ({rating}); "
                  f"using the whole pool instead. Re-run sync_puzzles.py to rebuild it "
                  f"around your current level.")
    rng.shuffle(rows)

    candidates = []
    for row in rows:
        if len(candidates) >= limit:
            break
        moves = row["Moves"].split()
        if len(moves) < 2:
            continue
        try:
            board = chess.Board(row["FEN"])
            board.push_uci(moves[0])  # the setup move that reaches the real puzzle position
        except (ValueError, IndexError):
            continue
        candidates.append({
            "source": "lichess_puzzle",
            "fen": board.fen(),
            "correct_move_uci": moves[1],
            "correct_move_san": None,  # filled in client-side from the FEN if wanted
            "puzzle_id": row["PuzzleId"],
            "rating": row["Rating"],
            "themes": row["Themes"],
            "explanation": None,
        })
    return candidates


def build_drill_set(conn, n_blunder=8, n_null=7, n_puzzle=5, seed=7, priority_game_ids=None) -> list:
    # Independent RNGs per source, not one shared global sequence -- otherwise a filter
    # change in one source (different number of rng.shuffle() calls consumed) silently
    # reshuffles the OTHER sources too, orphaning every hand-written explanation at once.
    # Learned this the hard way: a one-line fix to own_null's ply floor changed all 20 drills.
    drills = (
        own_blunder_drills(conn, n_blunder, random.Random(seed), priority_game_ids)
        + own_null_drills(conn, n_null, random.Random(seed + 1000), priority_game_ids)
        + lichess_puzzle_drills(n_puzzle, random.Random(seed + 2000), conn)
    )
    random.Random(seed + 3000).shuffle(drills)
    for i, d in enumerate(drills):
        d["id"] = i

    # Acceptable-move tolerance: computed only for the final 20 (not the whole candidate
    # pool) to keep engine calls bounded -- one multipv query per drill, not per candidate.
    with Engine() as eng:
        for d in drills:
            if d["source"] in ("own_blunder", "own_null"):
                d["acceptable_moves_uci"] = _acceptable_moves_uci(eng, d["fen"], d["correct_move_uci"])
            else:
                d["acceptable_moves_uci"] = [d["correct_move_uci"]]

    return drills


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--n-blunder", type=int, default=8)
    parser.add_argument("--n-null", type=int, default=7)
    parser.add_argument("--n-puzzle", type=int, default=5)
    parser.add_argument("--seed", type=int, default=7,
                         help="Fixed by default so hand-written explanations survive a rebuild; "
                              "pass a different value for a genuinely fresh set.")
    parser.add_argument("--priority-game-ids", type=str, default=None,
                         help="Comma-separated game ids (e.g. from review_session.py's output) "
                              "that should win the draw against the rest of the archive, rather "
                              "than face equal odds against every game ever played. Use this "
                              "after a session so its own positions actually show up.")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    priority_ids = None
    if args.priority_game_ids:
        priority_ids = {int(x) for x in args.priority_game_ids.split(",") if x.strip()}

    conn = store.init_db()
    drills = build_drill_set(conn, args.n_blunder, args.n_null, args.n_puzzle, args.seed, priority_ids)

    by_source = {}
    for d in drills:
        by_source[d["source"]] = by_source.get(d["source"], 0) + 1
    print(f"Built {len(drills)} drills: {by_source}")

    if args.write:
        out = config.output_path("drill-set.json")
        # Carry over hand-written explanations from the existing file, keyed by
        # (fen, correct_move_uci) -- not by id, since id is just array position and
        # shifts on every rebuild. Explanations are a manual, out-of-band patch step
        # (see decisions/log.md 2026-10-21); without this merge, every `--write` run
        # silently resets all of them to null, which has already happened twice in one
        # session. This makes that a non-issue going forward: same content -> keeps its
        # explanation automatically, only genuinely new drills need a fresh one.
        carried = 0
        if out.exists():
            old = json.loads(out.read_text(encoding="utf-8"))
            old_explanations = {
                (d["fen"], d["correct_move_uci"]): d.get("explanation")
                for d in old if d.get("explanation")
            }
            for d in drills:
                key = (d["fen"], d["correct_move_uci"])
                if key in old_explanations:
                    d["explanation"] = old_explanations[key]
                    carried += 1
        out.write_text(json.dumps(drills, indent=2), encoding="utf-8")
        missing = sum(1 for d in drills if not d.get("explanation"))
        print(f"Written to {out} ({carried} explanations carried over, {missing} still need one)")


if __name__ == "__main__":
    main()
