Write the explanations for a drill set. Every drill on the board shows the player whether they were right and what the engine preferred; this is what adds the *why* underneath. The division of labour is the whole point: Stockfish supplies the numbers, you supply the reason the move loses. Never invert that.

Run this after `drills.py --write` reports that some drills still need an explanation, or any time you want to refresh them.

## 1. Gather the evidence

```
python explain_drills.py --out explanations-evidence.json
```

This runs a depth-18, 4-line engine scan on every drill that currently has no explanation, and pulls the real-game context for each one from the local database. It writes no prose. If it reports every drill already has one, stop -- don't rewrite existing explanations unless the player asked you to.

Each item in the pack gives you:

| Field | What it is |
|---|---|
| `key` | The drill's identity (position + stored answer). You need it verbatim in step 3. |
| `source` | `own_blunder` (a real collapse, one move before it), `own_null` (a quiet position, nothing sharp), or `lichess_puzzle` |
| `fen`, `side_to_move`, `move_number` | The position being drilled |
| `stored_answer_san` / `also_accepted_uci` | The answer the board scores as correct, plus any moves within 30cp that it also accepts |
| `engine_lines` | The engine's top 4 choices, each with an eval from the mover's point of view and a short continuation in SAN |
| `move_played_in_real_game` | What the player actually played here, in the real game, however long ago |
| `cp_loss_of_that_move`, `eval_before/after_that_move_your_pov` | What that move actually cost, measured |
| `seconds_spent_on_it`, `phase` | How long they spent, and where in the game it happened |

## 2. Write one explanation per drill

1 to 3 sentences. Name the move, state the concrete reason, stop. No preamble, no encouragement, no padding.

Five rules, each of which exists because breaking it caused a real problem:

**Never phrase the real-game move as live feedback.** The board is baked offline and has no idea what the player just clicked. Write "in the real game, Bxe2 was played here" -- never "Bxe2, what you played", which reads as a response to their current attempt and is genuinely confusing when they played something else. This is the single most important rule here.

**Never claim a refutation the engine did not actually produce.** If you want to say a tempting move fails, the line showing it must come from `engine_lines`. A plausible-looking reply you reasoned out yourself is not evidence, and has been wrong before: a position where the real answer was a forced mate got a weaker material explanation first, because the "refutation" came from a hand-picked reply rather than the engine's own choice. If the pack does not contain the line you need, say less rather than guessing -- or re-run the engine on the position after the candidate move and check.

**For `own_null`, the right answer is just not losing.** These positions are in the set specifically so the player can never assume a drill contains a win. Do not manufacture drama. "Nothing sharp here, just get a piece out" is a correct and useful explanation. If several moves are genuinely fine, say so -- `also_accepted_uci` tells you which ones the board will accept.

**Use the measured number, not an estimate.** `cp_loss_of_that_move` and the before/after evals are real readings. If you write "swung to -300", it has to match the pack. Values at exactly 2000 are capped -- read those as "decisively lost", not as a precise figure.

**Follow the project's writing rules.** No em dashes, no AI-kill-list phrasing, no rule-of-three padding, no bolded mini-headers inside the sentence. Plain and concrete.

Good, for an `own_blunder` where the pack shows Qf2 at +367 and the played move dropping to -9:

> Qf2 keeps the bishop on h4 defended and the attack rolling. In the real game Bxe2 was played instead, which trades off the attacker and hands back the whole advantage, from +367 to level.

Good, for an `own_null`:

> Standard developing move in this structure. Nf6, e6 and e5 are all within a pawn's width of each other here, so there is nothing to find. Just get a piece out.

## 3. Apply them

Write a JSON object mapping each `key` from the pack to its explanation string, then:

```
python explain_drills.py --apply written-explanations.json
```

It reports how many landed and how many drills are still bare. Keys are position-based, not ids, so they survive a reshuffle -- but if the set was rebuilt between step 1 and step 3, some keys will no longer match and it will tell you. Re-run step 1 in that case rather than trying to guess the new keys.

Then rebuild the board so the explanations are actually baked into it:

```
python build_board.py
```

Confirm the board really contains the new text before calling this done -- a drill set written correctly but never rebuilt into the HTML looks identical from the outside.
