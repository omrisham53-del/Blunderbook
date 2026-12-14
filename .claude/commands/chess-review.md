Run the end-of-session chess review. This is the daily driver, meant to run once at the end of a session after the player has finished their games. The division of labour: Stockfish supplies the number, you supply the reason the move loses. That translation is the whole point of this command.

Throughout, address the player as "you". Everything below runs from the repo root.

## 1. Pull and prep new games

Run, in order:
```
python fetch.py
```
Then check for anything to review:
```
python review_session.py
```
If it returns `{"status": "no_new_games", ...}`, say there's nothing new since the last review and stop here. Don't fabricate a session that didn't happen.

## 2. Start the drill rebuild immediately, before asking anything

The rebuild does not depend on the player's answers at all. It only needs the game ids from step 1, so starting it here means the drills and their explanations are ready by the time they finish answering, instead of them waiting through an engine pass afterwards.

Kick off, in this order, in the same turn you ask the questions in step 3:
```
python drills.py --priority-game-ids <this session's game ids, from step 1> --write
python explain_drills.py --out explanations-evidence.json
```
`drills.py` puts tonight's positions at the front of the queue so the board re-tests what they just got wrong. `explain_drills.py` then runs the depth-18 engine scan for every drill that still needs an explanation and hands you the evidence.

**Do not reveal any of this while they are answering.** You are now holding both the review findings and the drill positions. Say none of it until step 4.

Write the explanations from that evidence pack and apply them following the `/chess-explain` command: same mechanism, same rules, so explanations written during a review are indistinguishable from ones written standalone. Do not improvise your own MultiPV reads here. The evidence pack already contains the engine's top lines, the move actually played, the seconds spent and the measured cp_loss.
```
python explain_drills.py --apply written-explanations.json
python build_board.py
```
If something blocks it (engine unavailable, a position that does not resolve cleanly), say so plainly rather than silently skipping it. A board rebuilt without explanations is still usable, so this failing is not a reason to abandon the review.

## 3. Ask the five self-review questions BEFORE showing anything

This is rule 1 of the four hard training rules: **commit before explain.** At this point you are holding `review_session.py`'s output AND the rebuilt drill set, both of which already name the blunders. Say none of it. Do not hint, do not reference the data, do not ask a leading question that gives the finding away.

**Ask exactly these five, as one block, and let them answer in a line each.** They are fixed rather than improvised so the gap between the player's read and the engine's is comparable across sessions, which is the whole metric. "What's your gut read?" on its own is too open-ended to answer cold right after playing, which is why this list exists.

```
1. Result of each game, and how it felt: comfortable, messy, or never in it?
2. Is there one move you would take back? Which, and what do you think you missed?
3. Did you reach a position you thought was winning? If so, what happened to it?
4. Where did you burn the most time, and where did you move fastest?
5. One thing you would do differently next game.
```

Rules for asking them:

- **Question 3 asks what the player thought, never what was true.** Do not confirm, deny or soften it, even if the engine disagrees flatly. Their perception versus the engine's answer is the measurement.
- Short answers are correct. Bullets, not prose. "No idea" is a real answer worth logging.
- If they skip the block entirely, note that explicitly in the log rather than inventing answers.
- Never reorder or add questions mid-session to fish for something you already know from the engine output.

## 4. Reveal the engine's findings, per game

`review_session.py`'s output (from step 1) has, per unreviewed game: `cliffs` (single-move collapses of 200cp or more, with the ply, move, cp_loss, time_spent, phase) and `decays` (a lead eroding over 10 or more plies with no single cliff, the slow-bleed pattern, with the window's moves and their time_spent).

For each finding, write the natural-language explanation yourself. Don't just print the numbers. Say what the position actually was, why the move loses (what it missed, what the opponent's resource was), and whether it correlates with a fast move. `time_spent` is right there in the data, and this is the direct test of "do blunders come from fast moves?". If a game has neither cliffs nor decays, say so plainly. A clean game is a real, useful finding, not a non-event.

cp_loss values are capped at 2000. A move showing exactly 2000 crossed into a decisively lost or mate position; don't read it as a precise number, just "very bad".

Each game's output also has `tilt` (for every cliff in the game: did the next few of the player's own moves get faster AND worse, `"tilt"`, slower and held, `"recovery"`, or neither, `"flat"`) and `phase_clustering` (whether their fastest moves this game piled up in one phase more than that phase's share of the game would predict, as an observed/expected ratio per phase). Both come from `clock_patterns.py`. Narrate them the same way as cliffs: say what actually happened, not just the label. A `"tilt"` finding right after a cliff is worth calling out explicitly, for example "after the blunder at move 24, your next three moves averaged half your usual time and lost another 80cp combined, which reads as rushing to fix it rather than recalculating". A clustering ratio near 1 for every phase, or a `"recovery"` verdict, is also a real finding. Say so plainly rather than only reporting when something looks bad.

## 5. Compare the guess to the engine's answer

State the gap plainly: did their guess land on the same moment the engine flagged, a different one, or nothing at all? **This comparison is the metric this system tracks over time, and down is the goal.** Don't soften it and don't oversell it either way.

Three of the five questions map onto something the engine measured, so score those specifically rather than giving one vague overall verdict:

| Question | Compare against | A hit looks like |
|---|---|---|
| Q2, the move they would take back | the largest cliff in the game | same move, or within a move or two of it |
| Q3, whether they thought they were winning | peak own-perspective eval | they believed they were winning and the engine agrees it was +300 or better, or they correctly sensed they never were |
| Q4, where they moved fastest | `time_spent` on the flagged cliffs, plus `tilt` and `phase_clustering` this game | the cliff actually did come on one of their fast moves, or the named phase matches a clustering ratio meaningfully above 1 |

Q1 and Q5 are not scored. They anchor the player and catch their own read of what to change, which is worth logging even though no engine number corresponds to it.

Call out the interesting failure explicitly when it happens: naming a move they would take back that the engine thinks was *fine*, while missing the one that actually cost 300cp, is a more useful finding than a clean miss, because it says the board-reading is active but mis-aimed.

## 6. Write the study log entry

Append one dated entry to `study-log.md` in the output folder (`output/` by default, see `config.py`): their guess (verbatim or close to it), the engine's findings (condensed, not the raw JSON), the gap assessment from step 5, and anything worth remembering as a pattern, for example "second time this week a cliff came in under 10s on the clock".

## 7. Mark reviewed

```
python review_session.py --mark-reviewed <comma-separated game ids>
```
Use the `game_id` values from step 1's output. Do this last, after the log entry is actually written. If something goes wrong earlier, leave the games unmarked so the next run picks them up again.

## Style

Keep the review conversational, not a report dump. This runs inside a chat, right after the player finished playing. Be honest about a bad session rather than softening it into encouragement nobody asked for: the system only works if the feedback is real. Avoid filler and hedging, don't restate the question before answering it, and don't pad with three examples where one will do.
