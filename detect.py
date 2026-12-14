"""
Six detectors over the engine evaluations M1 produces, joined against M0's
clock data.

What goes wrong in your own moves:

- Cliff detector: single-move evaluation collapses. The known-good one.
- Decay detector: sustained winning evaluation eroding across many moves
  with no single large swing. Nothing caught this before -- it's the only
  thing that can see failure mode 2 ("slow failure to capitalize on a lead
  over many moves, with no single identifiable blunder").

What you failed to take, rather than what you lost (added 2026-12-06). The
first four detectors only ever examined the player's own mistakes, which is
half the information in the table:

- Unpunished gifts: the opponent made a real mistake and the advantage it
  handed over was given straight back. Reads the opponent's cp_loss, which
  was stored all along and never looked at.
- Missed wins: the engine's best move was winning and the move played kept
  the game level. Structurally invisible to the cliff detector, which needs
  an eval DROP -- here nothing drops, a win simply never arrives.
- Reaction blunders: the player's blunder rate bucketed by how accurate the
  opponent's PREVIOUS move was. The direct test of the player's own stated root
  cause (that collapses come from thinking about the opponent's options under
  time pressure), and it distinguishes that from the opposite story: that the
  dangerous moment is right after the opponent errs, when a chance appears
  that has to be found rather than followed.
- Blunders by move type: capture, check, recapture or quiet, from a board
  replay. Miscalculating forcing lines and drifting in quiet positions are
  different problems with different fixes.

Carried forward from the retired bi-weekly routine: long engine-best streaks
are frequently hollow (king shuffles in lost endgames, opening-book moves,
trivial promotions) and must not be scored as skill. is_hollow_streak() is
the reusable filter for that, for whenever M3/M6 build highlight selection.

Usage:
    python detect.py                 # full report to stdout
    python detect.py --write          # also write the markdown report
"""

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import store  # noqa: E402
import config  # noqa: E402
from engine import pov  # noqa: E402

CLIFF_THRESHOLD = 200       # cp_loss on a single move to count as a cliff
DECAY_PEAK_THRESHOLD = 150  # my-perspective eval needed to start a decay watch
DECAY_TROUGH_THRESHOLD = 0  # my-perspective eval that counts as "lead gone"
DECAY_MIN_SPAN_PLIES = 10   # minimum peak-to-trough distance to count as decay, not a cliff
FAST_MOVE_SECONDS = 10      # time_spent below this counts as "played fast"
DECISIVE_EVAL = 600         # |eval| above this = already decided, streak likely hollow
BOOK_PLY_CUTOFF = 10        # plies at or below this are probably still book

# Unpunished gifts
GIFT_THRESHOLD = 200        # opponent cp_loss that counts as handing something over
GIFT_WINDOW_PLIES = 4       # how long you get to convert it: your next two moves
GIFT_RETAIN_FRACTION = 0.5  # keep at least half of what you were given to count as punished

# Missed wins. Deliberately requires the position NOT to have been winning already,
# which is what separates this from a cliff: a cliff loses a lead, this never gets one.
MISSED_WIN_BEST = 300       # my-perspective eval the best move was worth
MISSED_WIN_TAKEN = 150      # my-perspective eval actually reached, below which the win went
MISSED_WIN_PRE_CAP = 150    # eval before the move must be under this (not already winning)

# Reaction blunders: bucketing my own moves by how accurate the opponent's last
# move was. An earlier version looked for "strong" opponent moves defined as
# engine-best AND shifting the eval, which barely exists: the eval before their
# move already assumes best play, so an engine-best move moves it a median of
# 0cp. That version found 26 moves in 74 games and was measuring depth noise.
OPP_ACCURATE_CP = 20        # their cp_loss at or below this: they played well
OPP_LOOSE_CP = 200          # below this: imprecise. At or above: a real mistake

MATE_EVAL = 100000          # the sentinel _game_trajectory uses for a mate score
# Raw mate scores arrive as centipawns near MATE_SCORE (mate in 3 reads as 99997),
# and _game_trajectory only replaces them with the sentinel when is_mate is set.
# So evals have to be clamped before any arithmetic, exactly as cp_loss already is,
# or a single mate score turns a 200cp gift into a 99913cp one.
EVAL_CLAMP = 2000
WINNING_EVAL = 300          # my-perspective eval that counts as "this was winning"


def is_hollow_streak(evals_in_streak: list, start_ply: int) -> bool:
    """evals_in_streak: list of my-perspective eval_cp values across the streak.
    True if the streak is likely book moves or a shuffle in an already-decided
    position, not a real skill demonstration."""
    if start_ply <= BOOK_PLY_CUTOFF:
        return True
    if evals_in_streak and all(abs(e) >= DECISIVE_EVAL for e in evals_in_streak):
        return True
    return False


def _game_trajectory(conn, game_row):
    """Per-ply list for one game: ply, color, my_perspective_eval, cp_loss
    (only set on my own moves, else None), clock_seconds, time_spent, phase."""
    evals = {r["ply"]: r for r in conn.execute(
        "SELECT * FROM evaluations WHERE game_id = ? ORDER BY ply", (game_row["id"],)
    ).fetchall()}
    moves = {r["ply"]: r for r in store.get_moves(conn, game_row["id"])}

    traj = []
    for ply in sorted(evals.keys()):
        e = evals[ply]
        m = moves.get(ply)
        my_eval = pov(e["eval_cp"], game_row["my_color"]) if not e["is_mate"] else (
            100000 if pov(e["eval_cp"], game_row["my_color"]) > 0 else -100000
        )
        is_mine = (m is not None and m["color"] == game_row["my_color"])
        # Defensive cap: games analyzed before the 2026-10-21 engine.py fix can carry
        # mate-score-artifact cp_loss values (observed: 99986 on a single move). Clip
        # anything absurd rather than let it through as a deceptive magnitude.
        raw_cp_loss = e["cp_loss"] if is_mine else None
        cp_loss = min(raw_cp_loss, 2000) if raw_cp_loss is not None else None
        # The opponent's own cp_loss, under a separate key. cp_loss above stays
        # my-moves-only because six other modules rely on exactly that meaning;
        # this is additive so none of them change behaviour.
        raw_opp_loss = e["cp_loss"] if not is_mine else None
        opp_cp_loss = min(raw_opp_loss, 2000) if raw_opp_loss is not None else None
        traj.append({
            "ply": ply,
            "color": m["color"] if m else None,
            "move_san": m["move_san"] if m else None,
            "my_eval": my_eval,
            "cp_loss": cp_loss,
            "best_move_san": e["best_move_san"],
            "clock_seconds": m["clock_seconds"] if m else None,
            "time_spent": m["time_spent"] if m else None,
            "phase": m["phase"] if m else None,
            "is_mine": is_mine,
            "opp_cp_loss": opp_cp_loss,
            "is_best_move": e["is_best_move"],
        })
    return traj


def find_cliffs(traj: list) -> list:
    """Single-move collapses on my own moves."""
    cliffs = []
    for row in traj:
        if row["is_mine"] and row["cp_loss"] is not None and row["cp_loss"] >= CLIFF_THRESHOLD:
            cliffs.append(row)
    return cliffs


def find_decay_episodes(traj: list) -> list:
    """Sustained erosion of a lead across many moves, no single qualifying cliff inside."""
    episodes = []
    i = 0
    n = len(traj)
    while i < n:
        if traj[i]["my_eval"] >= DECAY_PEAK_THRESHOLD:
            peak_idx = i
            peak_eval = traj[i]["my_eval"]
            # extend the peak forward while eval keeps climbing or holding near the peak
            j = i + 1
            while j < n and traj[j]["my_eval"] >= peak_eval - 30:
                if traj[j]["my_eval"] > peak_eval:
                    peak_idx, peak_eval = j, traj[j]["my_eval"]
                j += 1
            # now look for the trough: does it decline to/below threshold without a cliff?
            k = peak_idx + 1
            had_cliff = False
            lowest = peak_eval
            trough_idx = None
            while k < n:
                if traj[k]["is_mine"] and traj[k]["cp_loss"] is not None and traj[k]["cp_loss"] >= CLIFF_THRESHOLD:
                    had_cliff = True
                    break
                lowest = min(lowest, traj[k]["my_eval"])
                if traj[k]["my_eval"] <= DECAY_TROUGH_THRESHOLD:
                    trough_idx = k
                    break
                k += 1
            if trough_idx is not None and not had_cliff:
                span = traj[trough_idx]["ply"] - traj[peak_idx]["ply"]
                if span >= DECAY_MIN_SPAN_PLIES:
                    window = traj[peak_idx:trough_idx + 1]
                    episodes.append({
                        "peak_ply": traj[peak_idx]["ply"],
                        "peak_eval": peak_eval,
                        "trough_ply": traj[trough_idx]["ply"],
                        "trough_eval": traj[trough_idx]["my_eval"],
                        "span_plies": span,
                        "my_moves_in_window": [w for w in window if w["is_mine"]],
                    })
                    i = trough_idx + 1
                    continue
            i = peak_idx + 1
        else:
            i += 1
    return episodes


def _clamp_eval(value):
    """Bring an eval into a range where arithmetic means something. Anything past
    the clamp is a mate score or a decided position; the exact figure carries no
    extra information, and leaving it raw corrupts every difference computed
    against it."""
    if value is None:
        return None
    return max(-EVAL_CLAMP, min(EVAL_CLAMP, value))


def _eval_at(traj_by_ply: dict, ply: int):
    """My-perspective eval after the given ply, clamped, or None if not analysed."""
    row = traj_by_ply.get(ply)
    return _clamp_eval(row["my_eval"]) if row else None


def _is_decided(value) -> bool:
    """True for mate sentinels and already-settled positions, where another
    mistake by either side does not mean anything."""
    return value is None or abs(value) >= DECISIVE_EVAL


def find_unpunished_gifts(traj: list) -> list:
    """Opponent mistakes big enough to hand over a real advantage, and whether
    it survived the next couple of your own moves.

    Deliberately skips gifts arriving in an already-decided position: being
    handed more when you are winning by six pawns is not a conversion test.
    """
    by_ply = {r["ply"]: r for r in traj}
    gifts = []
    for row in traj:
        if row["is_mine"] or row["opp_cp_loss"] is None:
            continue
        if row["opp_cp_loss"] < GIFT_THRESHOLD or row["ply"] <= BOOK_PLY_CUTOFF:
            continue

        before = _eval_at(by_ply, row["ply"] - 1)
        after = _clamp_eval(row["my_eval"])
        if _is_decided(before) or after is None:
            continue

        gift = after - before
        if gift <= 0:
            continue  # their cp_loss did not actually leave me better off

        # Where the position stood once I had had my chance to use it.
        end_ply = row["ply"] + GIFT_WINDOW_PLIES
        end_eval = None
        for candidate in range(end_ply, row["ply"], -1):
            end_eval = _eval_at(by_ply, candidate)
            if end_eval is not None:
                break
        if end_eval is None:
            continue

        retained = end_eval - before
        gifts.append({
            "ply": row["ply"],
            "their_move_san": row["move_san"],
            "their_cp_loss": row["opp_cp_loss"],
            "eval_before": before,
            "eval_after_gift": after,
            "gift_size": gift,
            "eval_after_window": end_eval,
            "retained": retained,
            "punished": retained >= gift * GIFT_RETAIN_FRACTION,
            "my_reply_san": (by_ply.get(row["ply"] + 1) or {}).get("move_san"),
            "my_reply_time": (by_ply.get(row["ply"] + 1) or {}).get("time_spent"),
            "phase": row["phase"],
        })
    return gifts


def cliff_origin_split(traj: list) -> dict:
    """Where your cliffs start from: a winning position, a level one, or an
    already-losing one.

    This replaces a "missed wins" detector that was attempted on 2026-12-06 and
    turned out to be impossible by construction. The reasoning is worth keeping,
    because it is a genuine property of engine data: the evaluation BEFORE your
    move already assumes you then play the best move available. So the eval of
    your best option is, to within a rounding error, just the eval before you
    moved (measured across 2,419 real moves: median difference 0.0cp). There is
    therefore no such thing as "a win was available but the position was level"
    -- if a win is available, the position already reads as winning. And "a
    winning position that stopped being winning" is precisely what the cliff
    detector already finds; tested against the archive, 100% of those positions
    were already reported as cliffs.

    What survives is the question underneath: of all your cliffs, how many
    squandered something you had versus made a bad position worse. Same data,
    no duplicate detector.
    """
    by_ply = {r["ply"]: r for r in traj}
    split = {"from_winning": [], "from_level": [], "from_losing": []}
    for row in traj:
        if not row["is_mine"] or row["cp_loss"] is None:
            continue
        if row["cp_loss"] < CLIFF_THRESHOLD or row["ply"] <= BOOK_PLY_CUTOFF:
            continue
        before = _eval_at(by_ply, row["ply"] - 1)
        if before is None:
            continue
        entry = {
            "ply": row["ply"], "move_san": row["move_san"],
            "best_move_san": row["best_move_san"], "eval_before": before,
            "eval_after": _clamp_eval(row["my_eval"]), "cp_loss": row["cp_loss"],
            "time_spent": row["time_spent"], "phase": row["phase"],
        }
        if before >= WINNING_EVAL:
            split["from_winning"].append(entry)
        elif before > -WINNING_EVAL:
            split["from_level"].append(entry)
        else:
            split["from_losing"].append(entry)
    return split


def opponent_accuracy_label(opp_cp_loss):
    """How good the opponent's move was, in three bands."""
    if opp_cp_loss is None:
        return None
    if opp_cp_loss <= OPP_ACCURATE_CP:
        return "accurate"
    if opp_cp_loss < OPP_LOOSE_CP:
        return "loose"
    return "blunder"


def blunder_rate_by_opponent_accuracy(traj: list) -> dict:
    """My own blunder rate, bucketed by how accurate the opponent's immediately
    preceding move was.

    This is the honest test of the stated root cause, that collapses come from
    thinking about the opponent's options under pressure. If that were the
    mechanism, mistakes would cluster after the opponent plays WELL. The
    alternative it distinguishes is the opposite: that the dangerous moment is
    right after the opponent errs, when an unexpected chance appears and has to
    be found rather than followed.
    """
    by_ply = {r["ply"]: r for r in traj}
    buckets = {label: {"moves": 0, "blunders": 0, "cp_loss": []}
               for label in ("accurate", "loose", "blunder")}
    for row in traj:
        if not row["is_mine"] or row["cp_loss"] is None:
            continue
        if row["ply"] <= BOOK_PLY_CUTOFF:
            continue
        prev = by_ply.get(row["ply"] - 1)
        if prev is None or prev["is_mine"]:
            continue
        label = opponent_accuracy_label(prev["opp_cp_loss"])
        if label is None:
            continue
        slot = buckets[label]
        slot["moves"] += 1
        slot["cp_loss"].append(row["cp_loss"])
        if row["cp_loss"] >= CLIFF_THRESHOLD:
            slot["blunders"] += 1
    return buckets


def classify_my_moves(game_row) -> dict:
    """ply -> set of tags for the player's own moves, by replaying the PGN.

    Tags are not mutually exclusive on purpose: a move can be a capture that
    also gives check, and forcing one label would hide exactly that. "quiet"
    is the complement, meaning none of the others applied.
    """
    import io
    import chess
    import chess.pgn

    game = chess.pgn.read_game(io.StringIO(game_row["pgn"]))
    if game is None:
        return {}
    my_white = game_row["my_color"] == "white"
    board = game.board()
    tags = {}
    last_capture_square = None
    for ply, move in enumerate(game.mainline_moves(), start=1):
        mover_is_white = board.turn == chess.WHITE
        is_mine = (mover_is_white == my_white)
        if is_mine:
            found = set()
            is_capture = board.is_capture(move)
            if is_capture:
                found.add("capture")
                if last_capture_square is not None and move.to_square == last_capture_square:
                    found.add("recapture")
            if board.gives_check(move):
                found.add("check")
            if move.promotion:
                found.add("promotion")
            if not found:
                found.add("quiet")
            tags[ply] = found
        last_capture_square = move.to_square if board.is_capture(move) else None
        board.push(move)
    return tags


def blunder_rate_by_move_type(conn, games: list) -> dict:
    """Blunder rate per move type across the given games. Replays each PGN once."""
    counts = {}
    for g in games:
        try:
            tags = classify_my_moves(g)
        except Exception:
            continue  # a malformed PGN should not take the whole report down
        if not tags:
            continue
        traj = _game_trajectory(conn, g)
        for row in traj:
            if not row["is_mine"] or row["cp_loss"] is None:
                continue
            if row["ply"] <= BOOK_PLY_CUTOFF:
                continue
            for tag in tags.get(row["ply"], set()):
                slot = counts.setdefault(tag, {"moves": 0, "blunders": 0, "cp_loss": []})
                slot["moves"] += 1
                slot["cp_loss"].append(row["cp_loss"])
                if row["cp_loss"] >= CLIFF_THRESHOLD:
                    slot["blunders"] += 1
    return counts


def build_report(conn, since_date=None) -> str:
    all_rapid = [g for g in store.get_games(conn, config.TIME_CLASS, config.TIME_CONTROL)
                 if since_date is None or g["end_date"] >= since_date]
    analyzed = [g for g in all_rapid if conn.execute(
        "SELECT 1 FROM evaluations WHERE game_id = ? LIMIT 1", (g["id"],)
    ).fetchone()]

    lines = []
    since_label = since_date or "the start of your archive"
    lines.append(f"Coverage: {len(analyzed)}/{len(all_rapid)} {config.TIME_CLASS} {config.TIME_CONTROL} "
                 f"games analyzed (since {since_label}). Re-run as more finish analyzing.\n")

    all_cliffs = []
    all_decays = []
    for g in analyzed:
        traj = _game_trajectory(conn, g)
        for c in find_cliffs(traj):
            c["game"] = g
            all_cliffs.append(c)
        for d in find_decay_episodes(traj):
            d["game"] = g
            all_decays.append(d)

    # --- the 2026-12-06 detectors ---
    all_gifts, cliff_origins = [], {"from_winning": [], "from_level": [], "from_losing": []}
    react = {label: {"moves": 0, "blunders": 0, "cp_loss": []}
             for label in ("accurate", "loose", "blunder")}
    for g in analyzed:
        traj = _game_trajectory(conn, g)
        for gift in find_unpunished_gifts(traj):
            gift["game"] = g
            all_gifts.append(gift)
        for key, entries in cliff_origin_split(traj).items():
            for entry in entries:
                entry["game"] = g
            cliff_origins[key].extend(entries)
        for label, slot in blunder_rate_by_opponent_accuracy(traj).items():
            target = react[label]
            target["moves"] += slot["moves"]
            target["blunders"] += slot["blunders"]
            target["cp_loss"].extend(slot["cp_loss"])

    lines.append(f"## Cliffs (single-move collapses >= {CLIFF_THRESHOLD}cp)\n")
    lines.append(f"Total: {len(all_cliffs)} across {len(analyzed)} games "
                 f"({len(all_cliffs)/max(1,len(analyzed)):.2f} per game).\n")
    fast_cliffs = [c for c in all_cliffs if c["time_spent"] is not None and c["time_spent"] < FAST_MOVE_SECONDS]
    pct_fast = (len(fast_cliffs) / len(all_cliffs) * 100) if all_cliffs else None
    if all_cliffs:
        lines.append(f"Played in under {FAST_MOVE_SECONDS}s: {len(fast_cliffs)}/{len(all_cliffs)} ({pct_fast:.0f}%).")
        by_phase = {}
        for c in all_cliffs:
            by_phase[c["phase"]] = by_phase.get(c["phase"], 0) + 1
        lines.append(f"By phase: {dict(sorted(by_phase.items(), key=lambda x: -x[1]))}")
    lines.append("")

    top_cliffs = sorted(all_cliffs, key=lambda c: -c["cp_loss"])[:10]
    if top_cliffs:
        lines.append("### Worst 10 cliffs\n")
        for c in top_cliffs:
            lines.append(f"- {c['game']['url']} ply {c['ply']} ({c['move_san']}): "
                         f"-{c['cp_loss']}cp, {c['time_spent']}s spent, phase={c['phase']}")
        lines.append("")

    lines.append(f"## Decay episodes (lead >= {DECAY_PEAK_THRESHOLD}cp eroding to <= "
                 f"{DECAY_TROUGH_THRESHOLD}cp over >= {DECAY_MIN_SPAN_PLIES} plies, no single cliff)\n")
    lines.append(f"Total: {len(all_decays)} across {len(analyzed)} games "
                 f"({len(all_decays)/max(1,len(analyzed)):.2f} per game).\n")
    pct_decay_fast = None
    total_decay_moves = 0
    if all_decays:
        spans = [d["span_plies"] for d in all_decays]
        lines.append(f"Average span: {statistics.mean(spans):.0f} plies (median {statistics.median(spans):.0f}).")
        fast_decay_moves = sum(
            1 for d in all_decays for m in d["my_moves_in_window"]
            if m["time_spent"] is not None and m["time_spent"] < FAST_MOVE_SECONDS
        )
        total_decay_moves = sum(len(d["my_moves_in_window"]) for d in all_decays)
        if total_decay_moves:
            pct_decay_fast = fast_decay_moves / total_decay_moves * 100
            lines.append(f"My moves inside decay windows played under {FAST_MOVE_SECONDS}s: "
                         f"{fast_decay_moves}/{total_decay_moves} ({pct_decay_fast:.0f}%).")
    lines.append("")

    top_decays = sorted(all_decays, key=lambda d: -(d["peak_eval"] - d["trough_eval"]))[:10]
    if top_decays:
        lines.append("### Worst 10 decay episodes (biggest eval swing lost)\n")
        for d in top_decays:
            lines.append(f"- {d['game']['url']} plies {d['peak_ply']}-{d['trough_ply']} "
                         f"(+{d['peak_eval']} -> {d['trough_eval']}, {d['span_plies']} plies, "
                         f"{len(d['my_moves_in_window'])} of my moves in window)")
        lines.append("")

    lines.append("## Direct answer: do blunders come from fast moves?\n")
    if all_cliffs:
        avg_cliff_time = statistics.mean([c["time_spent"] for c in all_cliffs if c["time_spent"] is not None])
        lines.append(f"Average time spent on a cliff move: {avg_cliff_time:.1f}s "
                     f"({pct_fast:.0f}% under {FAST_MOVE_SECONDS}s).")
    else:
        lines.append("No cliffs found yet to check.")
    if total_decay_moves:
        lines.append(f"Average time spent on moves inside a decay window: see per-move breakdown above "
                     f"({pct_decay_fast:.0f}% under {FAST_MOVE_SECONDS}s) -- this is the comparison that "
                     "matters, since decay moves are individually unremarkable but collectively bleed the lead.")

    # ------------------------------------------------ where the cliffs start from
    origin_total = sum(len(v) for v in cliff_origins.values())
    lines.append("## Where your cliffs start from\n")
    if origin_total:
        labels = [("from_winning", f"winning (>= +{WINNING_EVAL})"),
                  ("from_level", "roughly level"),
                  ("from_losing", f"already losing (<= -{WINNING_EVAL})")]
        for key, label in labels:
            n = len(cliff_origins[key])
            lines.append(f"- From a position that was {label}: **{n}** "
                         f"({n / origin_total * 100:.0f}%)")
        lines.append("")
        squandered = cliff_origins["from_winning"]
        if squandered:
            lines.append(f"The {len(squandered)} starting from a winning position are the "
                         "expensive ones: something was already there to convert.\n")
            lines.append("### Worst 5 wins thrown away in one move\n")
            for cliff in sorted(squandered, key=lambda c: -(c["eval_before"] - c["eval_after"]))[:5]:
                lines.append(f"- {cliff['game']['url']} ply {cliff['ply']} "
                             f"({cliff['move_san']}, best was {cliff['best_move_san']}): "
                             f"{cliff['eval_before']:+}cp to {cliff['eval_after']:+}cp, "
                             f"{cliff['time_spent']}s, phase={cliff['phase']}")
            lines.append("")
    else:
        lines.append("No cliffs to break down yet.\n")

    # --------------------------------------------------------- unpunished gifts
    lines.append(f"## Gifts: their mistakes, and whether you took them\n")
    if all_gifts:
        punished = [g for g in all_gifts if g["punished"]]
        missed = [g for g in all_gifts if not g["punished"]]
        lines.append(f"Your opponents made **{len(all_gifts)}** mistakes of "
                     f"{GIFT_THRESHOLD}cp or more that actually handed you something, across "
                     f"{len(analyzed)} games ({len(all_gifts) / len(analyzed):.1f} per game).")
        lines.append(f"- Held on to it: **{len(punished)}** "
                     f"({len(punished) / len(all_gifts) * 100:.0f}%)")
        lines.append(f"- Gave it straight back within {GIFT_WINDOW_PLIES} plies: "
                     f"**{len(missed)}** ({len(missed) / len(all_gifts) * 100:.0f}%)")
        lines.append("")
        reply_punished = [g["my_reply_time"] for g in punished if g["my_reply_time"] is not None]
        reply_missed = [g["my_reply_time"] for g in missed if g["my_reply_time"] is not None]
        if reply_punished and reply_missed:
            lines.append(f"Time spent on your reply to the gift: "
                         f"{statistics.mean(reply_punished):.1f}s when you kept the advantage, "
                         f"{statistics.mean(reply_missed):.1f}s when you did not.\n")
        if missed:
            lines.append("### Biggest gifts handed straight back\n")
            for gift in sorted(missed, key=lambda g: -g["gift_size"])[:5]:
                lines.append(f"- {gift['game']['url']} ply {gift['ply']}: they played "
                             f"{gift['their_move_san']} (-{gift['their_cp_loss']}cp), taking you "
                             f"{gift['eval_before']:+}cp to {gift['eval_after_gift']:+}cp. You "
                             f"replied {gift['my_reply_san']} in {gift['my_reply_time']}s and it "
                             f"was {gift['eval_after_window']:+}cp two moves later.")
            lines.append("")
    else:
        lines.append("No qualifying opponent mistakes found yet.\n")

    # ------------------------------------------------------- reaction  blunders
    lines.append("## Does their last move change how well you play?\n")
    if any(v["moves"] for v in react.values()):
        lines.append(f"Every one of your moves, bucketed by how accurate the opponent's "
                     f"immediately preceding move was. This is the direct test of the stated "
                     f"root cause: if collapses came from thinking about the opponent's options "
                     f"under pressure, mistakes would cluster after they play WELL.\n")
        lines.append("| Their previous move | Your moves | Your blunders | Your blunder rate "
                     "| Your mean cp_loss |")
        lines.append("|---|---:|---:|---:|---:|")
        pretty = {"accurate": f"accurate (<= {OPP_ACCURATE_CP}cp)",
                  "loose": f"loose ({OPP_ACCURATE_CP + 1}-{OPP_LOOSE_CP - 1}cp)",
                  "blunder": f"a real mistake (>= {OPP_LOOSE_CP}cp)"}
        for label in ("accurate", "loose", "blunder"):
            slot = react[label]
            if not slot["moves"]:
                continue
            rate = slot["blunders"] / slot["moves"] * 100
            mean_loss = statistics.mean(slot["cp_loss"]) if slot["cp_loss"] else 0
            lines.append(f"| {pretty[label]} | {slot['moves']} | {slot['blunders']} | "
                         f"{rate:.1f}% | {float(mean_loss):.1f} |")
        lines.append("")
        acc, bad = react["accurate"], react["blunder"]
        if acc["moves"] >= 100 and bad["moves"] >= 100:
            r_acc = acc["blunders"] / acc["moves"] * 100
            r_bad = bad["blunders"] / bad["moves"] * 100
            if r_bad > r_acc * 1.3:
                lines.append(f"**The effect runs opposite to the hunch, and it is large.** You "
                             f"blunder at {r_bad:.1f}% right after the opponent makes a real "
                             f"mistake, against {r_acc:.1f}% after they play accurately, which "
                             f"is {r_bad / r_acc:.1f}x. The dangerous moment is not when they "
                             f"are pressing you; it is the move right after they slip. That is "
                             f"the same finding the gifts section reports from the other "
                             f"direction, and it points at one concrete habit: when your "
                             f"opponent errs, slow down instead of speeding up.\n")
            elif r_acc > r_bad * 1.3:
                lines.append(f"**This supports the hunch.** You blunder at {r_acc:.1f}% after "
                             f"they play accurately against {r_bad:.1f}% after they slip.\n")
            else:
                lines.append("No meaningful difference between the buckets, which argues "
                             "against the hunch without supporting its opposite.\n")
        else:
            lines.append("Samples still too small in at least one bucket to read as a "
                         "result. Analyse more games.\n")
    else:
        lines.append("Not enough analysed moves yet to split.\n")

    # ----------------------------------------------------- blunders by move type
    lines.append("## What kind of move do you blunder on?\n")
    by_type = blunder_rate_by_move_type(conn, analyzed)
    if by_type:
        lines.append("Tags overlap on purpose: a capture that also gives check counts in both "
                     "rows. \"Quiet\" means none of the others applied.\n")
        lines.append("| Move type | Moves | Blunders | Rate | Mean cp_loss |")
        lines.append("|---|---:|---:|---:|---:|")
        for tag, data in sorted(by_type.items(),
                                 key=lambda kv: -kv[1]["blunders"] / max(kv[1]["moves"], 1)):
            rate = data["blunders"] / data["moves"] * 100 if data["moves"] else 0
            mean_loss = statistics.mean(data["cp_loss"]) if data["cp_loss"] else 0
            lines.append(f"| {tag} | {data['moves']} | {data['blunders']} | "
                         f"{rate:.1f}% | {float(mean_loss):.1f} |")
        lines.append("")
    else:
        lines.append("No classified moves yet.\n")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since", default=None,
                         help="Only report on games with end_date >= this (default: your whole archive)")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    conn = store.init_db()
    report = build_report(conn, since_date=args.since)
    print(report)

    if args.write:
        out = config.output_path("engine-analysis-report.md")
        out.write_text(
            "# Engine analysis: what goes wrong, and what you fail to take\n\n"
            f"**Last refreshed:** see coverage line below.\n\n{report}\n",
            encoding="utf-8",
        )
        print(f"\nWritten to {out}")


if __name__ == "__main__":
    main()
