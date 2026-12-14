Run the end-of-session chess review. This is the one command this project has, and it is the half of Blunderbook that a model does better than code: Stockfish supplies the numbers, you supply the reason the move loses. Never invert that.

Address the player as "you" throughout. Everything below runs from the repo root.

---

## 0. Work out which path you are on

```
python fetch.py
python review_session.py
```

- **New games came back** -> the full review, steps 1 to 6.
- **`{"status": "no_new_games", ...}`** -> do not fabricate a session that did not happen. Check whether the board still has drills with no explanation (`drills.py` and the first run both report this). If it does, write them using the reference section at the bottom of this file, then stop. If it does not, say there is nothing new and stop.

That second path is how a first-time player gets their explanations: the setup wizard builds their board before they have ever run a review, so their first `/chess-review` usually has no new games and a pile of bare drills.

---

## 1. Start the drill rebuild immediately, before asking anything

The rebuild does not depend on the player's answers. It only needs the game ids from step 0, so starting it here means the drills and their explanations are ready by the time they finish answering, instead of them sitting through an engine pass afterwards.

Kick this off in the same turn you ask the questions in step 2:
```
python drills.py --priority-game-ids <this session's game ids> --write
python explain_drills.py --out explanations-evidence.json
```
`drills.py` puts tonight's positions at the front of the queue so the board re-tests what they just got wrong. `explain_drills.py` runs the engine scan on every drill still missing an explanation and hands you the evidence.

Write those explanations using the reference section at the bottom of this file, then:
```
python explain_drills.py --apply written-explanations.json
python build_board.py
```

**Do not reveal any of this while they are answering.** You are now holding both the review findings and the drill positions. Say none of it until step 3.

If something blocks the rebuild (engine unavailable, a position that will not resolve), say so plainly rather than skipping it silently. A board rebuilt without explanations still scores answers and shows the engine's move, so this failing is not a reason to abandon the review.

---

## 2. Ask the five questions BEFORE showing anything

This is rule 1 of the four the project is built on: **commit before explain.** You are holding `review_session.py`'s output and the rebuilt drill set, both of which already name the blunders. Say none of it. Do not hint, do not reference the data, do not ask a leading question that gives the finding away.

Ask exactly these five, as one block, one line each. They are fixed rather than improvised so the gap between the player's read and the engine's stays comparable across sessions, which is the whole metric.

```
1. Result of each game, and how it felt: comfortable, messy, or never in it?
2. Is there one move you would take back? Which, and what do you think you missed?
3. Did you reach a position you thought was winning? If so, what happened to it?
4. Where did you burn the most time, and where did you move fastest?
5. One thing you would do differently next game.
```

- **Question 3 asks what they thought, never what was true.** Do not confirm, deny or soften it, even if the engine disagrees flatly. Their perception against the engine's answer is the measurement.
- Short answers are correct. "No idea" is a real answer worth logging.
- If they skip the block, note that in the log rather than inventing answers.
- Never reorder or add questions to fish for something you already know from the engine output.

---

## 3. Reveal the engine's findings, per game

`review_session.py`'s output has, per unreviewed game: `cliffs` (single-move collapses of 200cp or more, with ply, move, cp_loss, time_spent, phase) and `decays` (a lead eroding over 10 or more plies with no single cliff, the slow-bleed pattern).

For each finding, write the explanation yourself rather than printing numbers. Say what the position was, why the move loses, what the opponent's resource was, and whether it came on a fast move. `time_spent` is right there, and this is the direct test of "do blunders come from fast moves?". A game with neither cliffs nor decays is a real finding, not a non-event. Say so.

cp_loss is capped at 2000. A move showing exactly 2000 crossed into a decisively lost position; read it as "very bad", not as a precise figure.

Each game also carries `tilt` (after each cliff, did the next few moves get faster AND worse, `"tilt"`, slower and held, `"recovery"`, or neither, `"flat"`) and `phase_clustering` (whether their fastest moves piled into one phase more than its share of the game predicts, as an observed/expected ratio). Narrate these the same way: what happened, not the label. A `"tilt"` right after a cliff is worth naming explicitly, for example "after the blunder at move 24 your next three moves averaged half your usual time and lost another 80cp between them, which reads as rushing to fix it rather than recalculating". A `"recovery"`, or ratios near 1 across every phase, is also worth saying plainly rather than only reporting when something looks bad.

---

## 4. Compare their guess to the engine's answer

State the gap plainly: did their guess land on the moment the engine flagged, a different one, or nothing at all? **This comparison is the metric the system tracks over time, and down is the goal.** Do not soften it or oversell it.

| Question | Compare against | A hit looks like |
|---|---|---|
| Q2, the move they would take back | the largest cliff in the game | the same move, or within a move or two |
| Q3, whether they thought they were winning | peak own-perspective eval | they believed they were winning and the engine agrees it was +300 or better, or they correctly sensed they never were |
| Q4, where they moved fastest | `time_spent` on the cliffs, plus `tilt` and `phase_clustering` | the cliff did come on a fast move, or their named phase matches a clustering ratio meaningfully above 1 |

Q1 and Q5 are not scored. They anchor the player and catch their own read of what to change, which is worth logging even with no engine number behind it.

Call out the interesting failure when it happens: naming a move they would take back that the engine thinks was *fine*, while missing the one that actually cost 300cp, is more useful than a clean miss. It says the board-reading is active but mis-aimed.

---

## 5. Write the study log

Append one dated entry to `study-log.md` in the output folder (`output/` by default): their guess close to verbatim, the engine's findings condensed, the gap assessment from step 4, and anything worth remembering as a pattern, for example "second time this week a cliff came in under 10s on the clock".

## 6. Mark reviewed

```
python review_session.py --mark-reviewed <comma-separated game ids>
```
Do this last, after the log entry is written. If something went wrong earlier, leave the games unmarked so the next run picks them up.

---

## Style

Keep it conversational, not a report dump. This runs in a chat right after they finished playing. Be honest about a bad session rather than softening it into encouragement nobody asked for: the system only works if the feedback is real. No filler, no hedging, no restating the question before answering, no padding to three examples where one will do, no em dashes.

---
---

# Reference: writing drill explanations

Used by step 1, and by the explanations-only path in step 0. Every drill on the board already tells the player whether they were right and what the engine preferred. This is what adds the *why* underneath.

## The evidence pack

`python explain_drills.py --out explanations-evidence.json` runs a depth-18, four-line scan on every drill with no explanation and pulls each one's real-game context from the local database. It writes no prose at all. If it reports that every drill already has one, stop; do not rewrite existing explanations unless asked.

| Field | What it is |
|---|---|
| `key` | The drill's identity (position plus stored answer). Needed verbatim when applying |
| `source` | `own_blunder` (a real collapse, one move before it), `own_null` (a quiet position), or `lichess_puzzle` |
| `fen`, `side_to_move`, `move_number` | The position being drilled |
| `stored_answer_san` / `also_accepted_uci` | The answer scored correct, plus moves within 30cp the board also accepts |
| `engine_lines` | The engine's top 4, each with an eval from the mover's point of view and a SAN continuation |
| `move_played_in_real_game` | What they actually played there, however long ago |
| `cp_loss_of_that_move`, `eval_before/after_that_move_your_pov` | What it cost, measured |
| `seconds_spent_on_it`, `phase` | How long they spent, and where in the game |

## The five rules

One to three sentences per drill. Name the move, state the concrete reason, stop. No preamble, no encouragement, no padding. Each rule exists because breaking it caused a real problem.

**Never phrase the real-game move as live feedback.** The board is baked offline and has no idea what the player just clicked. Write "in the real game, Bxe2 was played here", never "Bxe2, what you played", which reads as a response to their current attempt and is genuinely confusing when they played something else. This is the most important rule here.

**Never claim a refutation the engine did not produce.** If a tempting move fails, the line showing it has to come from `engine_lines`. A plausible reply you reasoned out yourself is not evidence and has been wrong before: a position whose real answer was a forced mate first got a weaker material explanation, because the refutation came from a hand-picked reply rather than the engine's own choice. If the pack lacks the line you need, say less rather than guessing, or re-run the engine on the position after the candidate move.

**For `own_null`, the right answer is just not losing.** These exist so the player can never assume a drill contains a win. Do not manufacture drama. "Nothing sharp here, just get a piece out" is correct and useful. If several moves are genuinely fine, say so; `also_accepted_uci` tells you which ones the board accepts.

**Use the measured number, not an estimate.** `cp_loss_of_that_move` and the before/after evals are real readings. "Swung to -300" has to match the pack. Values at exactly 2000 are capped: read them as "decisively lost", not as a figure.

**Follow the project's writing rules.** No em dashes, no filler, no rule-of-three padding, no bolded mini-headers inside a sentence. Plain and concrete.

Good, for an `own_blunder` where the pack shows Qf2 at +367 and the played move dropping to -9:

> Qf2 keeps the bishop on h4 defended and the attack rolling. In the real game Bxe2 was played instead, which trades off the attacker and hands back the whole advantage, from +367 to level.

Good, for an `own_null`:

> Standard developing move in this structure. Nf6, e6 and e5 are all within a pawn's width of each other here, so there is nothing to find. Just get a piece out.

## Applying them

Write a JSON object mapping each `key` from the pack to its explanation string, then:

```
python explain_drills.py --apply written-explanations.json
python build_board.py
```

It reports how many landed and how many are still bare. Keys are position-based rather than ids, so they survive a reshuffle, but if the set was rebuilt between gathering and applying, some keys will no longer match and it will say so. Re-run the gather in that case rather than guessing the new keys.

Confirm the board actually contains the new text before calling it done. A drill set written correctly but never rebuilt into the HTML looks identical from the outside.
