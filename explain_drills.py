"""
Gathers the engine evidence needed to write an explanation for every drill
that still lacks one, and applies written explanations back to the drill set.

This script deliberately writes NO prose. It is the "Stockfish supplies the
number" half of the system's division of labour; the reason a move loses is
written by a language model reading this evidence -- see the `chess-explain`
command. Keeping the two apart is what stops an explanation from asserting
something the engine never actually said.

Two modes:

    python explain_drills.py                      # print the evidence pack (JSON)
    python explain_drills.py --out ev.json        # ...or write it to a file
    python explain_drills.py --apply written.json # patch drill-set.json

The --apply input is a JSON object mapping each drill's "key" (as given in
the evidence pack) to its explanation string. Keys are (fen, correct move)
pairs rather than drill ids, because an id is only an array position and
shifts every time the set is rebuilt.
"""

import argparse
import json
import sys
from pathlib import Path

import chess
import chess.engine

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import store  # noqa: E402

MULTIPV = 4
DEPTH = 18
PV_PLIES = 6  # how much of each engine line to render, in SAN


def drill_key(drill: dict) -> str:
    return drill["fen"] + "|" + drill["correct_move_uci"]


def pv_to_san(board: chess.Board, pv, limit: int = PV_PLIES) -> list:
    """Render an engine line as SAN from the given position, without
    mutating the caller's board."""
    b = board.copy()
    out = []
    for mv in pv[:limit]:
        if mv not in b.legal_moves:
            break
        out.append(b.san(mv))
        b.push(mv)
    return out


def engine_lines(eng, board: chess.Board) -> list:
    """The engine's top choices from this position, each scored from the
    point of view of the side to move (positive = good for them).

    Several lines rather than one on purpose: an explanation that claims a
    candidate move is refuted has to point at a line the engine actually
    chose, not at a plausible-looking reply picked by hand.
    """
    color = board.turn
    try:
        info = eng.engine.analyse(board, chess.engine.Limit(depth=DEPTH), multipv=MULTIPV)
    except chess.engine.EngineError as exc:
        return [{"error": str(exc)}]
    lines = []
    for entry in info:
        pv = entry.get("pv") or []
        if not pv:
            continue
        score = entry["score"].pov(color)
        lines.append({
            "move_san": board.san(pv[0]),
            "move_uci": pv[0].uci(),
            "eval_cp": score.score(mate_score=engine_mod.MATE_SCORE),
            "mate_in": score.mate(),
            "line_san": pv_to_san(board, pv),
        })
    return lines


def real_game_context(conn, drill: dict) -> dict:
    """What actually happened in the real game this position came from. This
    is the material for the "in the real game, X was played" half of an
    explanation -- historical colour, never live feedback on the player's
    current attempt, which the baked-offline board cannot know about.
    """
    gid, ply = drill.get("source_game_id"), drill.get("ply")
    if gid is None or ply is None:
        return {}
    game = conn.execute(
        "SELECT url, my_color, my_result, end_date FROM games WHERE id = ?", (gid,)
    ).fetchone()
    played = conn.execute(
        "SELECT move_san, time_spent, phase FROM moves WHERE game_id = ? AND ply = ?",
        (gid, ply),
    ).fetchone()
    ev = conn.execute(
        "SELECT eval_cp, cp_loss, is_best_move, best_move_san FROM evaluations "
        "WHERE game_id = ? AND ply = ?", (gid, ply)
    ).fetchone()
    ev_prev = conn.execute(
        "SELECT eval_cp FROM evaluations WHERE game_id = ? AND ply = ?", (gid, ply - 1)
    ).fetchone()

    ctx = {}
    color = game["my_color"] if game else "white"
    if game:
        ctx["game_url"] = game["url"]
        ctx["your_color"] = game["my_color"]
        ctx["game_result_for_you"] = game["my_result"]
        ctx["game_date"] = game["end_date"]
    if played:
        ctx["move_played_in_real_game"] = played["move_san"]
        ctx["seconds_spent_on_it"] = (
            round(played["time_spent"], 1) if played["time_spent"] is not None else None)
        ctx["phase"] = played["phase"]
    if ev:
        # Evals are stored White-POV; report them from the mover's side so a
        # positive number always means "good for the player to move here".
        ctx["cp_loss_of_that_move"] = ev["cp_loss"]
        ctx["eval_after_that_move_your_pov"] = (
            engine_mod.pov(ev["eval_cp"], color) if ev["eval_cp"] is not None else None)
        if ev_prev and ev_prev["eval_cp"] is not None:
            ctx["eval_before_that_move_your_pov"] = engine_mod.pov(ev_prev["eval_cp"], color)
    return ctx


def build_evidence(conn, drills: list) -> list:
    pack = []
    needing = [d for d in drills if not d.get("explanation")]
    if not needing:
        return pack
    with engine_mod.Engine() as eng:
        for drill in needing:
            board = chess.Board(drill["fen"])
            item = {
                "key": drill_key(drill),
                "source": drill["source"],
                "fen": drill["fen"],
                "side_to_move": "white" if board.turn == chess.WHITE else "black",
                "move_number": board.fullmove_number,
                "stored_answer_san": drill.get("correct_move_san"),
                "stored_answer_uci": drill.get("correct_move_uci"),
                "also_accepted_uci": drill.get("acceptable_moves_uci") or [],
                "engine_lines": engine_lines(eng, board),
            }
            item.update(real_game_context(conn, drill))
            pack.append(item)
    return pack


def apply_written(drills_path: Path, written: dict) -> tuple:
    drills = json.loads(drills_path.read_text(encoding="utf-8"))
    applied, unmatched = 0, []
    by_key = {drill_key(d): d for d in drills}
    for key, text in written.items():
        target = by_key.get(key)
        if target is None:
            unmatched.append(key)
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        target["explanation"] = text.strip()
        applied += 1
    drills_path.write_text(
        json.dumps(drills, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    still_missing = sum(1 for d in drills if not d.get("explanation"))
    return applied, unmatched, still_missing


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=None,
                        help="Write the evidence pack here instead of stdout")
    parser.add_argument("--apply", default=None, metavar="FILE",
                        help="Apply written explanations (JSON: key -> text) to the drill set")
    args = parser.parse_args()

    drills_path = config.output_path("drill-set.json")
    if not drills_path.exists():
        sys.exit("No drill set at " + str(drills_path) + ". Run drills.py --write first.")

    if args.apply:
        written = json.loads(Path(args.apply).read_text(encoding="utf-8"))
        applied, unmatched, still_missing = apply_written(drills_path, written)
        print("Applied " + str(applied) + " explanations to " + str(drills_path) + ".")
        if unmatched:
            print(str(len(unmatched)) + " key(s) matched no drill and were skipped -- the set "
                  "was probably rebuilt since the evidence pack was made. Re-run to get "
                  "fresh keys.")
        print(str(still_missing) + " drill(s) still without an explanation.")
        return

    drills = json.loads(drills_path.read_text(encoding="utf-8"))
    pack = build_evidence(store.get_conn(), drills)
    if not pack:
        print("Every drill already has an explanation -- nothing to do.", file=sys.stderr)
        return
    text = json.dumps(pack, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print("Wrote evidence for " + str(len(pack)) + " drill(s) to " + args.out + ".",
              file=sys.stderr)
    else:
        print(text)


if __name__ == "__main__":
    main()
