"""
Clock-usage PATTERN detection -- an upgrade on clock.py's report, which
only surfaces aggregate phase averages and a single game's
longest/shortest move. This module looks for shapes across all of a
player's moves, both within one game and across their whole archive:

  - does speed itself predict mistakes, not just the single worst move?
  - does a blunder trigger a run of rushed, worse moves right after it
    ("tilt"), or does the player actually slow down and hold the position?
  - do fast moves cluster in one phase more than that phase's share of
    the game would predict?
  - is time allocation drifting as the archive gets more recent?

Every threshold here is calibrated to the player's OWN time distribution
(quartiles), not a fixed number of seconds -- a 10+0 rapid player's "fast"
and a 3+0 blitz player's "fast" are different seconds, and this has to
work for whoever's data it's pointed at, not just one person's.

Reuses detect._game_trajectory for the per-ply moves+evaluations join --
no new data plumbing, just new analysis over what the clock parser and the
engine pass already produce.

Usage:
    python clock_patterns.py              # archive-wide report to stdout
    python clock_patterns.py --write        # also write the markdown report
"""

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import store  # noqa: E402
import config  # noqa: E402
from detect import _game_trajectory, find_cliffs, CLIFF_THRESHOLD  # noqa: E402

TILT_WINDOW = 3            # player's own moves after a cliff to look at
TILT_SPEED_RATIO = 0.75    # window avg time <= this fraction of baseline counts as "faster"
TILT_CPLOSS_RATIO = 2.0    # window avg cp_loss >= this multiple of baseline counts as "worse"
TILT_CPLOSS_FLOOR = 40     # fallback absolute cp_loss when baseline is ~0 (a clean game)
MIN_BUCKET_MOVES = 20      # minimum moves before quartile buckets are reported
MIN_CLUSTER_MOVES = 8      # minimum moves in a game before phase-clustering is reported
MIN_DRIFT_GAMES = 15       # minimum games before chronological terciles are reported
CLUSTER_RATIO_FLAG = 1.3   # observed/expected ratio above this counts as "clustered"
PARITY_DEAD_ZONE_PCT = 0.05  # +/- this fraction of the base time counts as "roughly even" on the clock


def _analyzed_games(conn, time_class=config.TIME_CLASS, time_control=config.TIME_CONTROL):
    games = [g for g in store.get_games(conn, time_class, time_control) if g["clock_parsed"]]
    return [g for g in games if conn.execute(
        "SELECT 1 FROM evaluations WHERE game_id = ? LIMIT 1", (g["id"],)
    ).fetchone()]


def _quartile_cutoffs(values):
    """25th/50th/75th percentile cutoffs. None if too few distinct points."""
    if len(values) < 4:
        return None
    try:
        return statistics.quantiles(values, n=4)
    except statistics.StatisticsError:
        return None


def _bucket_label(value, cutoffs):
    if value <= cutoffs[0]:
        return "Q1 (fastest quarter)"
    if value <= cutoffs[1]:
        return "Q2"
    if value <= cutoffs[2]:
        return "Q3"
    return "Q4 (slowest quarter)"


def bucket_time_vs_mistake(conn, phase=None):
    """Archive-wide: does speed itself predict mistakes? Pools the player's
    own moves with both time_spent and cp_loss available, buckets them into
    quartiles of THEIR OWN time distribution (optionally within one phase),
    and reports mean cp_loss and blunder rate per bucket."""
    pool = []
    for g in _analyzed_games(conn):
        traj = _game_trajectory(conn, g)
        for m in traj:
            if not m["is_mine"] or m["time_spent"] is None or m["cp_loss"] is None:
                continue
            if phase is not None and m["phase"] != phase:
                continue
            pool.append(m)

    if len(pool) < MIN_BUCKET_MOVES:
        return {"insufficient_data": True, "n": len(pool), "phase": phase}

    times = [m["time_spent"] for m in pool]
    cutoffs = _quartile_cutoffs(times)
    if cutoffs is None:
        return {"insufficient_data": True, "n": len(pool), "phase": phase}

    buckets = {"Q1 (fastest quarter)": [], "Q2": [], "Q3": [], "Q4 (slowest quarter)": []}
    for m in pool:
        buckets[_bucket_label(m["time_spent"], cutoffs)].append(m)

    rows = []
    for label, moves in buckets.items():
        if not moves:
            continue
        cp_losses = [m["cp_loss"] for m in moves]
        blunders = sum(1 for c in cp_losses if c >= CLIFF_THRESHOLD)
        rows.append({
            "bucket": label,
            "n": len(moves),
            "mean_cp_loss": round(float(statistics.mean(cp_losses)), 1),
            "blunder_rate_pct": round(blunders / len(moves) * 100, 1),
        })

    return {"insufficient_data": False, "phase": phase or "all phases", "n": len(pool),
            "time_cutoffs_seconds": [round(c, 1) for c in cutoffs], "buckets": rows}


def bucket_clock_remaining_vs_mistake(conn, phase=None):
    """Archive-wide: does TIME PRESSURE itself predict mistakes -- not how
    long this particular move took (that's bucket_time_vs_mistake), but how
    little clock was left overall when it was played. Buckets the player's
    own moves into quartiles of their own clock_seconds, pooled across the
    archive, and reports mean cp_loss and blunder rate per bucket."""
    pool = []
    for g in _analyzed_games(conn):
        traj = _game_trajectory(conn, g)
        for m in traj:
            if not m["is_mine"] or m["clock_seconds"] is None or m["cp_loss"] is None:
                continue
            if phase is not None and m["phase"] != phase:
                continue
            pool.append(m)

    if len(pool) < MIN_BUCKET_MOVES:
        return {"insufficient_data": True, "n": len(pool), "phase": phase}

    clocks = [m["clock_seconds"] for m in pool]
    cutoffs = _quartile_cutoffs(clocks)
    if cutoffs is None:
        return {"insufficient_data": True, "n": len(pool), "phase": phase}

    # Lowest clock = most time pressure, so Q1 here means "least time left",
    # the opposite framing from the time-spent buckets -- labeled explicitly
    # rather than reusing _bucket_label's "fastest quarter" wording.
    buckets = {"least clock remaining": [], "Q2": [], "Q3": [], "most clock remaining": []}
    labels = list(buckets.keys())
    for m in pool:
        c = m["clock_seconds"]
        if c <= cutoffs[0]:
            buckets[labels[0]].append(m)
        elif c <= cutoffs[1]:
            buckets[labels[1]].append(m)
        elif c <= cutoffs[2]:
            buckets[labels[2]].append(m)
        else:
            buckets[labels[3]].append(m)

    rows = []
    for label, moves in buckets.items():
        if not moves:
            continue
        cp_losses = [m["cp_loss"] for m in moves]
        blunders = sum(1 for c in cp_losses if c >= CLIFF_THRESHOLD)
        rows.append({
            "bucket": label,
            "n": len(moves),
            "mean_cp_loss": round(float(statistics.mean(cp_losses)), 1),
            "blunder_rate_pct": round(blunders / len(moves) * 100, 1),
        })

    return {"insufficient_data": False, "phase": phase or "all phases", "n": len(pool),
            "clock_cutoffs_seconds": [round(c, 1) for c in cutoffs], "buckets": rows}


def clock_parity_vs_mistake(conn):
    """Archive-wide: compare the player's own clock to their opponent's at
    the same moment (chess.com's PGN logs both), and check whether being
    BEHIND on the clock -- not just low on time absolutely -- correlates
    with worse play. 'Now' means the instant the player's turn starts: their
    own clock as of their last move, against the opponent's clock as of the
    move the opponent just played."""
    base = config.BASE_SECONDS
    if not base:
        return {"insufficient_data": True, "reason": "couldn't read a base time from config.json"}
    dead_zone = base * PARITY_DEAD_ZONE_PCT

    pool = []
    for g in _analyzed_games(conn):
        traj = _game_trajectory(conn, g)
        by_ply = {t["ply"]: t for t in traj}
        for m in traj:
            if not m["is_mine"] or m["cp_loss"] is None:
                continue
            prev_mine = by_ply.get(m["ply"] - 2)
            prev_opp = by_ply.get(m["ply"] - 1)
            my_clock_now = prev_mine["clock_seconds"] if prev_mine and prev_mine["clock_seconds"] is not None else base
            opp_clock_now = prev_opp["clock_seconds"] if prev_opp and prev_opp["clock_seconds"] is not None else base
            pool.append({"cp_loss": m["cp_loss"], "parity": my_clock_now - opp_clock_now})

    if len(pool) < MIN_BUCKET_MOVES:
        return {"insufficient_data": True, "n": len(pool)}

    buckets = {"ahead on the clock": [], "roughly even": [], "behind on the clock": []}
    for m in pool:
        if m["parity"] > dead_zone:
            buckets["ahead on the clock"].append(m)
        elif m["parity"] < -dead_zone:
            buckets["behind on the clock"].append(m)
        else:
            buckets["roughly even"].append(m)

    rows = []
    for label, moves in buckets.items():
        if not moves:
            continue
        cp_losses = [m["cp_loss"] for m in moves]
        blunders = sum(1 for c in cp_losses if c >= CLIFF_THRESHOLD)
        rows.append({
            "bucket": label,
            "n": len(moves),
            "pct_of_moves": round(len(moves) / len(pool) * 100, 1),
            "mean_cp_loss": round(float(statistics.mean(cp_losses)), 1),
            "blunder_rate_pct": round(blunders / len(moves) * 100, 1),
        })

    return {"insufficient_data": False, "n": len(pool),
            "dead_zone_seconds": round(dead_zone, 1), "buckets": rows}


def increment_usage(conn):
    """Archive-wide: only meaningful if the configured time control has an
    increment. Reports whether the player typically banks it (spends less
    per move than the increment, so their clock trends up) or burns through
    it (spends more, so it trends down), overall and by phase, plus whether
    burning correlates with worse moves than banking does."""
    inc = config.INCREMENT_SECONDS
    if not inc:
        return {"not_applicable": True, "reason": "no increment in the configured time control"}

    pool = []
    for g in _analyzed_games(conn):
        traj = _game_trajectory(conn, g)
        for m in traj:
            if not m["is_mine"] or m["time_spent"] is None:
                continue
            pool.append(m)

    if len(pool) < MIN_BUCKET_MOVES:
        return {"insufficient_data": True, "n": len(pool)}

    def _rate(moves):
        cp_losses = [m["cp_loss"] for m in moves if m["cp_loss"] is not None]
        if not cp_losses:
            return None
        blunders = sum(1 for c in cp_losses if c >= CLIFF_THRESHOLD)
        return {"n": len(cp_losses), "mean_cp_loss": round(float(statistics.mean(cp_losses)), 1),
                "blunder_rate_pct": round(blunders / len(cp_losses) * 100, 1)}

    banked = [m for m in pool if m["time_spent"] <= inc]
    burned = [m for m in pool if m["time_spent"] > inc]

    net_by_phase = {}
    for phase in ("opening", "middlegame", "endgame"):
        vals = [m["time_spent"] for m in pool if m["phase"] == phase]
        if vals:
            net_by_phase[phase] = round(inc - statistics.mean(vals), 1)

    return {
        "not_applicable": False, "insufficient_data": False,
        "increment_seconds": inc, "n": len(pool),
        "net_seconds_per_move": round(inc - float(statistics.mean(m["time_spent"] for m in pool)), 1),
        "pct_moves_banked": round(len(banked) / len(pool) * 100, 1),
        "net_by_phase": net_by_phase,
        "banked": _rate(banked), "burned": _rate(burned),
    }


def tilt_for_game(traj, cliffs):
    """Per-game: for each cliff, does the player speed up and get worse in
    the moves right after it ('tilt'), slow down and hold ('recovery'), or
    neither ('flat')? Compares the next TILT_WINDOW of the player's own
    moves against their own average elsewhere in this same game."""
    my_moves = [m for m in traj if m["is_mine"]]
    results = []
    for cliff in cliffs:
        idx = next((i for i, m in enumerate(my_moves) if m["ply"] == cliff["ply"]), None)
        if idx is None:
            continue
        window = my_moves[idx + 1: idx + 1 + TILT_WINDOW]
        baseline = [m for i, m in enumerate(my_moves) if i < idx or i >= idx + 1 + TILT_WINDOW]
        window_times = [m["time_spent"] for m in window if m["time_spent"] is not None]
        baseline_times = [m["time_spent"] for m in baseline if m["time_spent"] is not None]
        window_cp = [m["cp_loss"] for m in window if m["cp_loss"] is not None]
        baseline_cp = [m["cp_loss"] for m in baseline if m["cp_loss"] is not None]

        if len(window_times) < 1 or len(baseline_times) < 3:
            continue

        window_avg_time = statistics.mean(window_times)
        baseline_avg_time = statistics.mean(baseline_times)
        window_avg_cp = statistics.mean(window_cp) if window_cp else 0.0
        baseline_avg_cp = statistics.mean(baseline_cp) if baseline_cp else 0.0

        is_faster = baseline_avg_time > 0 and window_avg_time <= baseline_avg_time * TILT_SPEED_RATIO
        cp_floor = max(baseline_avg_cp * TILT_CPLOSS_RATIO, TILT_CPLOSS_FLOOR)
        is_worse = window_avg_cp >= cp_floor

        if is_faster and is_worse:
            direction = "tilt"
        elif not is_faster and not is_worse:
            direction = "recovery"
        else:
            direction = "flat"

        results.append({
            "cliff_ply": cliff["ply"], "cliff_cp_loss": cliff["cp_loss"],
            "window_avg_time": round(window_avg_time, 1), "baseline_avg_time": round(baseline_avg_time, 1),
            "window_avg_cp_loss": round(window_avg_cp, 1), "baseline_avg_cp_loss": round(baseline_avg_cp, 1),
            "direction": direction,
        })
    return results


def phase_time_clustering(traj):
    """Per-game: do this game's fastest moves (bottom quarter of the
    player's own pace, this game) cluster in one phase more than that
    phase's share of the player's moves would predict?"""
    my_moves = [m for m in traj if m["is_mine"] and m["time_spent"] is not None]
    if len(my_moves) < MIN_CLUSTER_MOVES:
        return {"insufficient_data": True, "n": len(my_moves)}

    times = [m["time_spent"] for m in my_moves]
    cutoffs = _quartile_cutoffs(times)
    if cutoffs is None:
        return {"insufficient_data": True, "n": len(my_moves)}
    fast_cutoff = cutoffs[0]

    fast_moves = [m for m in my_moves if m["time_spent"] <= fast_cutoff]
    total = len(my_moves)
    total_fast = len(fast_moves)

    by_phase_total = {}
    by_phase_fast = {}
    for m in my_moves:
        by_phase_total[m["phase"]] = by_phase_total.get(m["phase"], 0) + 1
    for m in fast_moves:
        by_phase_fast[m["phase"]] = by_phase_fast.get(m["phase"], 0) + 1

    by_phase = {}
    for phase, phase_total in by_phase_total.items():
        expected = phase_total / total * total_fast if total else 0
        observed = by_phase_fast.get(phase, 0)
        ratio = (observed / expected) if expected > 0 else None
        by_phase[phase] = {"observed": observed, "expected": round(expected, 1), "ratio":
                            round(ratio, 2) if ratio is not None else None}

    return {"insufficient_data": False, "fast_cutoff_seconds": round(fast_cutoff, 1), "by_phase": by_phase}


def chronological_drift(conn):
    """Archive-wide: split the archive into chronological thirds and compare
    phase-time allocation and clock-at-milestone across them -- is time
    management drifting as the archive gets more recent?"""
    games = sorted(_analyzed_games(conn), key=lambda g: (g["end_date"], g["end_time"] or ""))
    n = len(games)
    if n < MIN_DRIFT_GAMES:
        return {"insufficient_data": True, "n": n}

    third = n // 3
    terciles = {"earliest third": games[:third],
                "middle third": games[third:2 * third],
                "latest third": games[2 * third:]}

    result = {}
    for label, gs in terciles.items():
        phase_totals = {"opening": [], "middlegame": [], "endgame": []}
        milestone_vals = {10: [], 20: [], 30: [], 40: []}
        for g in gs:
            my_moves = [m for m in store.get_moves(conn, g["id"], color=g["my_color"])
                        if m["time_spent"] is not None]
            by_phase = {}
            for m in my_moves:
                by_phase.setdefault(m["phase"], []).append(m["time_spent"])
            for phase, vals in by_phase.items():
                if vals:
                    phase_totals.setdefault(phase, []).append(sum(vals))
            for milestone in (10, 20, 30, 40):
                target_ply = milestone * 2 - (1 if g["my_color"] == "white" else 0)
                for m in my_moves:
                    if m["ply"] == target_ply and m["clock_seconds"] is not None:
                        milestone_vals[milestone].append(m["clock_seconds"])
                        break
        result[label] = {
            "n_games": len(gs),
            "phase_avg_seconds": {p: round(statistics.mean(v), 1) if v else None for p, v in phase_totals.items()},
            "milestone_avg_seconds": {m: round(statistics.mean(v), 1) if v else None for m, v in milestone_vals.items()},
        }
    return {"insufficient_data": False, "terciles": result}


def tilt_rate_archive(conn):
    """Archive-wide aggregation of tilt_for_game, across every analyzed game."""
    total_cliffs = 0
    counts = {"tilt": 0, "recovery": 0, "flat": 0}
    for g in _analyzed_games(conn):
        traj = _game_trajectory(conn, g)
        cliffs = find_cliffs(traj)
        for r in tilt_for_game(traj, cliffs):
            total_cliffs += 1
            counts[r["direction"]] += 1
    if total_cliffs == 0:
        return {"insufficient_data": True}
    return {"insufficient_data": False, "total_cliffs_checked": total_cliffs,
            "tilt_pct": round(counts["tilt"] / total_cliffs * 100, 1),
            "recovery_pct": round(counts["recovery"] / total_cliffs * 100, 1),
            "flat_pct": round(counts["flat"] / total_cliffs * 100, 1)}


def phase_clustering_rate_archive(conn):
    """Archive-wide: what fraction of games show real fast-move clustering
    in some phase (ratio >= CLUSTER_RATIO_FLAG), and which phase most often?"""
    games_checked = 0
    games_flagged = 0
    flagged_phase_counts = {}
    for g in _analyzed_games(conn):
        traj = _game_trajectory(conn, g)
        result = phase_time_clustering(traj)
        if result["insufficient_data"]:
            continue
        games_checked += 1
        flagged_this_game = False
        for phase, stats in result["by_phase"].items():
            if stats["ratio"] is not None and stats["ratio"] >= CLUSTER_RATIO_FLAG:
                flagged_this_game = True
                flagged_phase_counts[phase] = flagged_phase_counts.get(phase, 0) + 1
        if flagged_this_game:
            games_flagged += 1
    if games_checked == 0:
        return {"insufficient_data": True}
    return {"insufficient_data": False, "games_checked": games_checked, "games_flagged": games_flagged,
            "flagged_pct": round(games_flagged / games_checked * 100, 1),
            "flagged_phase_counts": flagged_phase_counts}


def build_report(conn) -> str:
    lines = []

    lines.append("## Does speed itself predict mistakes? (archive-wide, your own pace quartiles)\n")
    overall = bucket_time_vs_mistake(conn)
    if overall["insufficient_data"]:
        lines.append(f"Not enough analyzed moves yet (n={overall['n']}, need {MIN_BUCKET_MOVES}+).\n")
    else:
        lines.append(f"n={overall['n']} moves. Your own time quartile cutoffs: {overall['time_cutoffs_seconds']}s.\n")
        for row in overall["buckets"]:
            lines.append(f"- {row['bucket']}: mean cp_loss {row['mean_cp_loss']}, "
                          f"blunder rate {row['blunder_rate_pct']}% (n={row['n']})")
        lines.append("")
    for phase in ("opening", "middlegame", "endgame"):
        by_phase = bucket_time_vs_mistake(conn, phase=phase)
        lines.append(f"### Phase-isolated: {phase}\n")
        if by_phase["insufficient_data"]:
            lines.append(f"Not enough analyzed moves yet in this phase (n={by_phase['n']}).\n")
        else:
            for row in by_phase["buckets"]:
                lines.append(f"- {row['bucket']}: mean cp_loss {row['mean_cp_loss']}, "
                              f"blunder rate {row['blunder_rate_pct']}% (n={row['n']})")
            lines.append("")

    lines.append("## Time pressure: does having LITTLE CLOCK LEFT itself predict mistakes?\n")
    pressure = bucket_clock_remaining_vs_mistake(conn)
    if pressure["insufficient_data"]:
        lines.append(f"Not enough analyzed moves yet (n={pressure['n']}, need {MIN_BUCKET_MOVES}+).\n")
    else:
        lines.append(f"n={pressure['n']} moves. Your own clock-remaining quartile cutoffs: "
                      f"{pressure['clock_cutoffs_seconds']}s.\n")
        for row in pressure["buckets"]:
            lines.append(f"- {row['bucket']}: mean cp_loss {row['mean_cp_loss']}, "
                          f"blunder rate {row['blunder_rate_pct']}% (n={row['n']})")
        lines.append("")

    lines.append("## Clock parity: does being BEHIND your opponent's clock predict mistakes?\n")
    parity = clock_parity_vs_mistake(conn)
    if parity["insufficient_data"]:
        lines.append(f"Not enough analyzed moves yet (n={parity.get('n', 0)}, need {MIN_BUCKET_MOVES}+).\n")
    else:
        lines.append(f"n={parity['n']} moves. 'Roughly even' means within {parity['dead_zone_seconds']}s "
                      f"of your opponent's clock.\n")
        for row in parity["buckets"]:
            lines.append(f"- {row['bucket']}: {row['pct_of_moves']}% of moves, mean cp_loss "
                          f"{row['mean_cp_loss']}, blunder rate {row['blunder_rate_pct']}% (n={row['n']})")
        lines.append("")

    lines.append("## Increment usage: do you bank it or burn it?\n")
    inc_usage = increment_usage(conn)
    if inc_usage.get("not_applicable"):
        lines.append(f"Not applicable -- {inc_usage['reason']}.\n")
    elif inc_usage["insufficient_data"]:
        lines.append(f"Not enough analyzed moves yet (n={inc_usage['n']}, need {MIN_BUCKET_MOVES}+).\n")
    else:
        direction = "banking" if inc_usage["net_seconds_per_move"] >= 0 else "burning through"
        lines.append(f"n={inc_usage['n']} moves, increment is {inc_usage['increment_seconds']}s/move. "
                      f"On average you're **{direction}** it, netting "
                      f"{inc_usage['net_seconds_per_move']:+.1f}s/move. "
                      f"{inc_usage['pct_moves_banked']}% of your moves spend less than the increment.\n")
        lines.append(f"- Net seconds/move by phase: {inc_usage['net_by_phase']}")
        if inc_usage["banked"] and inc_usage["burned"]:
            lines.append(f"- On moves you banked: mean cp_loss {inc_usage['banked']['mean_cp_loss']}, "
                          f"blunder rate {inc_usage['banked']['blunder_rate_pct']}% "
                          f"(n={inc_usage['banked']['n']})")
            lines.append(f"- On moves you burned: mean cp_loss {inc_usage['burned']['mean_cp_loss']}, "
                          f"blunder rate {inc_usage['burned']['blunder_rate_pct']}% "
                          f"(n={inc_usage['burned']['n']})")
        lines.append("")

    lines.append("## Tilt: do you speed up and get worse right after a blunder?\n")
    tilt = tilt_rate_archive(conn)
    if tilt["insufficient_data"]:
        lines.append("No cliffs with enough surrounding moves to check yet.\n")
    else:
        lines.append(f"Across {tilt['total_cliffs_checked']} cliffs checked: "
                      f"**{tilt['tilt_pct']}% tilt** (faster and worse in the next {TILT_WINDOW} moves), "
                      f"{tilt['recovery_pct']}% recovery (slower and held), {tilt['flat_pct']}% flat.\n")

    lines.append("## Phase clustering: do your fastest moves pile up in one phase?\n")
    clustering = phase_clustering_rate_archive(conn)
    if clustering["insufficient_data"]:
        lines.append("Not enough games with clock data yet.\n")
    else:
        lines.append(f"{clustering['games_flagged']}/{clustering['games_checked']} games "
                      f"({clustering['flagged_pct']}%) show real clustering (ratio >= {CLUSTER_RATIO_FLAG}) "
                      f"in at least one phase. By phase when flagged: {clustering['flagged_phase_counts']}\n")

    lines.append("## Chronological drift: is time allocation changing as the archive gets more recent?\n")
    drift = chronological_drift(conn)
    if drift["insufficient_data"]:
        lines.append(f"Not enough games yet (n={drift['n']}, need {MIN_DRIFT_GAMES}+).\n")
    else:
        for label, stats in drift["terciles"].items():
            lines.append(f"### {label} (n={stats['n_games']} games)\n")
            lines.append(f"- Phase time (s/game): {stats['phase_avg_seconds']}")
            lines.append(f"- Clock remaining at milestones: {stats['milestone_avg_seconds']}\n")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    conn = store.init_db()
    report = build_report(conn)
    print(report)

    if args.write:
        out = config.output_path("clock-patterns-report.md")
        out.write_text(
            "# Clock-usage patterns\n\n"
            "Archive-wide timing patterns -- goes beyond a single game's longest/fastest move. "
            "Generated by `clock_patterns.py`.\n\n"
            f"{report}\n",
            encoding="utf-8",
        )
        print(f"\nWritten to {out}")


if __name__ == "__main__":
    main()
