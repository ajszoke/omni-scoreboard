# NBA cards: the design record (November 2026)

_A record of how the NBA cards were designed, kept for its reasoning. **It isn't the current spec.** The renderers in
`omni/renderers/live_basketball.py` and `basketball_pregame.py`, and their goldens (`tests/golden/nba_*`), are._

- **2026-11-17: the first study.** The external planner drafted it from a BALLDONTLIE Free recording, for review
  round 8.
- **2026-11-18 to 11-19: five passes** on the owner's notes, drawn by `tools/nba_card_study.py` (branch
  `agent/nba-cards-v2`).
- **2026-11-19: v6 locked.**
- **Built as N1 (#121),** pixel-identical to v6.
- **Changed since:** NBA on the shared board (#128); the 11-28 batch (#140): lanes with fouls and timeouts left, the
  period in words, the observed run, captions with players' stat lines, and half spaces; division labels (#141); the
  quad pregame, side by side (2026-12-15, the last section).
- **The sheets** each pass refers to aren't in the repo. Only the words are kept here.

## The first study (round 8)

### Omni NBA v1 card study
     
November 17, 2026 · Round 8 design for review

The sheets show 36 mock cards built at native resolution, then enlarged by nearest-neighbor with a pixel grid. The 12 examples per profile use the bundled BALLDONTLIE recording and labeled synthetic stress cases. Use these as the first design pass and compare native images on all three physical profiles before approving legibility.

| Profile | Contact sheet |
|---|---|
| Quad 128×64 | [nba-contact-quad_128x64.png](nba-contact-quad_128x64.png) |
| Stack 64×64 | [nba-contact-stack_64x64.png](nba-contact-stack_64x64.png) |
| Single 64×32 | [nba-contact-single_64x32.png](nba-contact-single_64x32.png) |

#### Card components

| Card | Quad 128×64 | Stack 64×64 | Single 64×32 |
|---|---|---|---|
| **Pregame** | Two 20 px marks, team codes, optional verified W–L or conference/division, tip time and local day/date | Two 20 px marks, team codes, one short metadata line each, tip and compact date | Two team bars and codes, local tip time or `TIP TBD` |
| **Live, including late regulation and OT** | Two marks, team codes, three-digit scores, timeout count and positive bonus flag per team, period and sampled clock, quarter/OT line. Temporary observed-run line can occupy spare state-module space | Two marks, codes, scores, timeout/bonus per team, period/clock. Footer gives latest completed period line, or a temporary observed-run line | Two bars and codes, three-digit scores, period and sampled clock |
| **Quarter break / halftime** | Keep scores and timeouts, show explicit `END Qn` or `HALFTIME`, complete line score to that point | Keep marks, codes, scores and timeouts. Phase label with just-completed quarter points | Scores and `END` / `Qn` or `HALF` |
| **Close-game snapshot** | Same matchup and line score. Dedicated `CLOSE GAME` headline with period/clock; coherent confirmed OT may use this template | Same matchup and timeouts/bonus. `CLOSE GAME` with period/clock footer | Scores, `CLOSE`, period and clock |
| **Final** | Retain full-color marks, dim losing team's text, show final score and Q1–4 plus available OT points. `FINAL` and confirmed OT count | Full-color marks, bright winner and dim loser. `FINAL` plus confirmed OT and last completed period points when known | Scores, dim losing team's text, `FIN` with small OT line when confirmed |
| **Postponed or other status** | Two marks/codes, typed status and verified reschedule detail if available | Two marks/codes and centered status with compact detail | Two bars/codes and compact status. Postponement displays `POSTPONED` and `TIP TBD` if the new time is unknown |

#### Shared rules

- Away rows always precede home. Use `NbaTeamRegistry`, `LogoStore`, `resolve_logo_variants` and `resolve_bar_colors`. Quad/stack use the 20×20 base tiles at their original resolution, with the away alternate when the home and away bases clash and that alternate increases separation. The home tile keeps its primary. Small bars use the existing house treatment's first legible color, which can be an alternate for a black primary. The bar resolver independently handles clashes after contrast lift. The mock DET–GSW final exercises the tile and bar clash, with DET red and GSW blue. If the tile is missing, draw a same-row width 4/3 px quad/stack bar and preserve the text anchors. Use the NBA palette's baked backgrounds without recoloring the assets. `sources/repo/omni/providers/nba_teams.py:80` · `sources/repo/omni/providers/nba_palette.py:1` · `sources/repo/omni/renderers/logo_clash.py:45` · `sources/repo/omni/renderers/visual_treatment.py:163` · `sources/repo/omni/renderers/visual_treatment.py:225`.
- House colors are black `#000000`, white `#FFFFFF` and state gold `#FFD700`. Secondary text is `#B4B4B4`, the explicitly finished loser's text `#6E6E6E`, and the optional line divider `#373737`. Score and team code remain bright throughout a live card, even with a lopsided score. Base the loser tint on a coherent final with both scores known. Keep both bright if the winner is undetermined. Team marks remain in full color on a final. The design follows the visible hierarchy of the approved live football, live baseball, pregame, final and status goldens. `sources/repo/omni/renderers/live_football.py:62` · `sources/repo/omni/renderers/final.py:38`.
- Render only a typed released game snapshot. A real integer 0 is a score or count, whereas `None` is unavailable and prints `-` or `T-` within an established live card. Pregame masks the provider's zero score placeholders entirely. Unknown clock prints `--:--`, unknown period `LIVE` only when live status is otherwise confirmed. Absence of a bonus flag gives no `B`, the same quiet treatment as a confirmed false. No fabricated fields for possession, foul counts, shots, player stats, challenges, running state, buzzer beaters or win probability. Use whole-snapshot coherence/health rules upstream. The incomplete mock shows the renderer's placeholder behavior if a partial score reaches an otherwise valid card. Prefer the last coherent released state with its true age where available.
- Parse the sampled clock and validate the period match. Preserve reported tenths under a minute (e.g. `:50.9`) and avoid a blinking colon or between-sample countdown. Use canonical `Q1` through `Q4`, `OT`, `2OT` and later confirmed overtime counts. A `:00` reading does not decide a phase. Require `END Q1`/`END Q3`, `Half`, coherent overtime or confirmed final as applicable. A value like `Q2 12:00` on a purported end-of-half transition calls for adapter reconciliation, with no promotion or inferred break during ambiguity. On `END Q4` in the absence of terminal or new-period confirmation keep the last coherent boundary and avoid announcing a winner or OT.
- The quarter line uses released per-period fields. Mask future quarter placeholders even where the provider emits `0`. Render `0` for a present known figure in an entered period, and `-` for an unavailable entered period. If the rows and totals disagree at a boundary, suppress incoherent cells while leaving a coherent aggregate score in place. Do not compute a missing official segment by subtraction. Quad has seven fixed positions, representing four regulation and three OT periods. In fourth or later OT, retain the known part of the line and show the confirmed period in the state module. Preserve authoritative total scores independently of line completeness. The stack footer gives a period line only for a fully known completed period carried by the feed. Separate `B` from the timeout count, and omit it at breaks because the next period's bonus status is unresolved. Retain sampled NBA game timeouts through halftime, without NFL-style automatic resets.
- Conference/division describe the clubs. They are optional pregame ornament beneath the codes after more useful W–L. Use known, complete records frozen as of the game cutoff, with verified regular-season eligibility. Do not style a conference abbreviation as a standing or playoff implication. The fixtures have no records. Use a centrally served schedule and the board's configured local timezone for tip and day. The displayed 6:00 PM in the pregame example is the 01:00 UTC tip in America/Denver.
- Keep the promotion policy out of the renderer. A close snapshot can enter on a released coherent entry to ≤3 points with ≤2:00 left in regulation, a new tie/lead change there, or confirmed OT, per the board policy. Suppress repeated static snapshots, provisional clocks and baseline transitions. At render/hand-off, keep it only while still eligible: updates that resolve the game or materially invalidate the triggered state replace/cancel it. Show generic `CLOSE GAME` so the board need not infer the last scorer or a specific scoring action. Apply the existing ordinary-break/open admission, 90 s per-game interval, two/game bound and board cooldown. The live card does not announce `CLOSE GAME` just because it happens to carry a close score. `sources/repo/docs/agent_context/BOARD_POLICY.md:356`.
- **Observed run:** optional live detail, driven by released forward samples rather than a card or scheduler event. Start from a coherent active-period baseline. Compare consecutive nondecreasing totals for both teams at a nonincreasing sampled game clock, and track one side's score increase while the other remains fixed. Reset on either score falling, opposite-side scoring, simultaneous changes whose order is unknown, period change, unresolved coherence, source outage/restart or stale input. Use same-period candidates with a maximum 120 game-clock seconds from baseline and 45 wall seconds per observed changed-state interval; ensure healthy sequential poll coverage where available. Require ≥6 points with ≥2 separately observed scoring deltas. Show `MIN 7-0` plus `OBS RUN` on quad, `MIN 7-0 OBS` on stack. Hide it once the triggering delta is more than 24 released seconds old, or earlier if invalidated. The phrase marks a sampled score interval. It cannot identify a scorer, last possession, shots, or the exact beginning/end of the event. No full-board cutaway is earned.

#### Layout specification

All coordinates are native pixel cells. Origin is top-left. `(x,y)` locates the top-left of the BDF text cell. The mark positions are literal. `R67` means right align at exclusive x=67. `C[70,128)` means center by measured glyph advances within that horizontal interval. Any child text that would exceed its region must use the stated compact label or be skipped. The mock validates BDF cell boundaries at every placement. BDF faces come from `assets/fonts/patched/` through the repo's rasterizer. `sources/repo/omni/renderers/pillow_canvas.py:47` · `sources/repo/omni/renderers/font.py:95`.

##### Quad 128×64

| Element | Position, face and treatment |
|---|---|
| Scoring rows | Row tops `t=0,20`. 20×20 marks at `(0,t)`. Team codes `(23,t+3)` in 5×7 white, or `(23,t+6)` on final with winner-dependent color. Score `R67,t+1` in 9×18B; three digits occupy at most 27 px. `Tn` at `(23,t+12)` in 4×6 gold or gray `T-`. Positive `B` at `(35,t+12)` in 4×6 gold. Omit both annotations at final. |
| Live state | `C[70,128)` at y2 for gold period (6×10) and y13 for gold clock (8×13B). If the optional run qualifies, center white `TEAM n-0` at y27 (5×7) and secondary `OBS RUN` at y34 (4×6). |
| Quarter and half | Gold `END Qn` at y13 in 8×13, or `HALFTIME` at y13 in 6×10, both centered in `[70,128)`; no game clock there. |
| Snapshot | Gold `CLOSE GAME` at y2 in 5×7 and gold `Q4 :48.2` or equivalent at y13 in 6×10, centered in `[70,128)`. Suppress the run lane. |
| Final | Gold `FINAL` at y13 in 8×13 or y11 when a separate OT line is present. Center the separate gold `OT` / `2OT` at y26 in 6×10, same module. Remove timeout and bonus details. |
| Line score | Divider `(0,40)` 128×1. Headers at y42, 4×6, nominal centers x30/45/60/75/90/105/120 in 14 px cells. Header for the current/most recently completed period gold, others secondary. Values y49/56, 4×6 with two away/home rows and corresponding score colors. Team codes x4 at y49/56 in 4×6. Always show four regulation headers on scored cards, then confirmed OT headers up to OT3. |
| Pregame | 20 px marks at `(2,6)` / `(2,38)`; code x24 and respective y8/40 in white 6×10, optional record or metadata x24 and y19/51 in secondary 4×6. Right module `C[64,128)`: gold `TIPOFF` y17, white time y31 (both 6×10), secondary local day/date y44 (4×6). Use `TIP TBD` and omit day/date without a verified tip. |
| Postponed / status | Same marks/codes as pregame. Gold status y17 and white detail y31 in 6×10, centered in `[64,128)`; no date or scores for the unstarted example. Other labels `DELAYED`, `SUSPENDED`, `CANCELED`, `DATA HELD` require distinct typed states. Omit detail if unavailable except `TIP TBD` on an unscheduled postponement. A suspension after play may preserve its last confirmed score with the scored-row template, using a compact 6×10 status rather than a clock. |

##### Stack 64×64

| Element | Position, face and treatment |
|---|---|
| Scoring rows | Row tops `t=0,22`. 20×20 marks at `(1,t)`. Codes and timeout/bonus anchors match quad, including final y-offset. Scores `R64,t+1` in 8×13B. Three digits end at x63 and begin at x40, after the team code. |
| Main phase / clock | Gold 6×10 centered across the width. Start y44 when there is a footer, y48 otherwise. Combine period and clock on one line. At width overflow use 5×7 for the full reading, then compact only the phase label. |
| Footer | Secondary 4×6 centered y56. For live, last fully known completed period in `Q1 26-26` format or a qualifying observed run. At break use the just-ended period; at final use last completed period if both values exist. Without a footer, vertically center phase alone. No automatic page flip. |
| Snapshot | Gold `CLOSE GAME` 6×10 y44, period and sampled clock centered in secondary 4×6 y56. |
| Pregame | Marks x1 at row tops 0/22; team code x23 and respective y2/24 in white 6×10. Optional W–L or metadata x23 and y13/35 in secondary 4×6. Gold `TIPOFF` centered y44 in 6×10 and white `6:00 PM NOV 16` or shorter centered y56 in 4×6. Drop month/day if needed before removing time. |
| Postponed / status | As pregame without metadata, centered gold status 6×10 y44 and white detail 4×6 y56. For a scored suspension use scoring row geometry and status footer. |

##### Single 64×32

| Element | Position, face and treatment |
|---|---|
| Team and score rows | Two bars from x0 to x1, 16 px tall at row tops `t=0,16`. Team code `(5,t+4)` in 5×7. Score `R41,t+3` in 6×10, three digits from x23. Color only changes for the loser in final. |
| Live | Gold 4×6 centered `C[43,64)` at y6 for period and y18 for sampled clock. Five-character `12:00` or `:48.2` uses 20 of the 21 cells. No timeout, bonus, quarter line, record or observed run. |
| Quarter or half | Gold `END` y8 and period y18, centered in the same module, 4×6. Gold `HALF` y12 in 4×6 at halftime. |
| Snapshot | Gold `CLOSE` y3, period y13, clock y23, 4×6, same module. |
| Final | Gold `FIN` 5×8 y12, or y8 with gold 4×6 OT label y18. |
| Pregame / status | Team code same as scoring layout with scores omitted. Right module `C[22,64)`; centered gold tip in 5×8 y12. Postponed gold 4×6 y8 and secondary detail 4×6 y18. For active suspension keep the score and use `SUSP.` in the narrow scored module. When a typed status has no room at its default face, pick a fixed compact label. |

#### Specimen provenance and checks

State indices are zero-based within the bundled sample's `games[i].states`. These figures are scoreboard readings at the shown sample, independent of the proposed visual script's selected state.

| Specimen | Source and coherence |
|---|---|
| Pregame | Game 0 state 0, POR–MIN; date and time come from schedule. `sources/evidence/nba-2026-11-16-sample.json:8` |
| Early live | Game 0 state 8, POR 4–2 MIN, Q1 10:13. `sources/evidence/nba-2026-11-16-sample.json:441` |
| Observed run | Game 0 state 101 = POR 45–41 MIN at Q2 6:21. State 108 = POR 45–48 MIN at Q2 4:53. MIN score transitions in this window are 41, 43, 44, 46, 48. POR stays 45 throughout. `sources/evidence/nba-2026-11-16-sample.json:5463` · `sources/evidence/nba-2026-11-16-sample.json:5841` |
| Quarter break | Game 1 state 60, ORL 20–17 BOS; `END Q1`. `sources/evidence/nba-2026-11-16-sample.json:14756` |
| Halftime | Game 0 state 130, POR 51–59 MIN; `Half`. `sources/evidence/nba-2026-11-16-sample.json:7029` |
| Final | Game 0 state 212, POR 98–106 MIN. `sources/evidence/nba-2026-11-16-sample.json:11457` |
| Clutch, close snapshot, OT, 2OT final, postponed, incomplete | Explicit stress cases. The three bundled games contain no recorded ≤3-point Q4 state with ≤2 minutes, overtime or postponed case. Synthetic timings, scores and marks exercise layout and are not historical claims. |

Verify future quarters with a provider placeholder zero, three-digit live and final totals, a tie at :00, multiple OTs including missing later fields, an away final win, timeout zero vs missing, bonus null, a score correction, and a fresh versus stale scoring run. Also check a logo load failure, exact base clash, a black primary on bars, and longest visible labels at native resolution. Validate that each rerender preserves a single card and stable coordinates. No NBA production renderer or provider adapter is implied by this art study.

## The passes

### v2

Drawn by `tools/nba_card_study.py` (branch `agent/nba-cards-v2`) with the repo's own drawing stack: the BDF faces, the
matchup treatment and logo store, the win meter, and text lanes.

- Sheets: `nba-v2-contact-quad_128x64.png` (4×), `nba-v2-contact-stack_64x64.png` (6×), `nba-v2-contact-single_64x32.png` (6×)
- Native PNGs (1 LED = 1 px): `native/<profile>/<card>.png`
- Each card is labeled **Recorded** (a BALLDONTLIE Free state from 2026-11-16, checked against the sample when the tool
  runs with `--sample`) or **Synthetic**. All player names, stat lines, records, standings and odds are synthetic, and so
  is every win-meter value.

#### Cards

| Card | State |
|---|---|
| `pregame` | POR at MIN, tip 6:00 PM MT, 1h 23m out |
| `pregame-postponed-new-tip` | ORL at BOS, moved to noon tomorrow |
| `postponed-tbd` | ORL at BOS, no new tip |
| `live-line-score` / `live-box-score` / `live-highlights-1`, `-2` | the three rotation panels, POR at MIN Q3 6:07 |
| `live-caption` | POR's three at Q3 9:42 |
| `live-combo-1`, `-2` | both teams scored in one poll (Q3 2:10), 6 s each |
| `live-foul` | the foul that put MIN in the bonus (Q2 2:20) |
| `live-run` | MIN 41 to 48 while POR held at 45, Q2 6:21 to 4:53 |
| `live-bonus`, `live-late-close` | MIN in the bonus; tied 98–98 with 48.2 s left |
| `end-q1`, `halftime` | ORL 20–17 BOS; POR 51–59 MIN with 12:35 left in the break |
| `overtime`, `double-overtime` | POR at MIN in OT; DET at GSW in 2OT (the color clash) |
| `final`, `final-overtime` | POR 98–106 MIN; DET 117–119 GSW, 2OT |

#### What each note changed

- **Win meter:** now on every live, break and final card, on all three profiles, placed as the MLB and NFL cards place it.
  At a final it fills for the winner, as on NFL. Pregame shows the odds row and no meter.
- **Logo or abbreviation, not both:** quad and stack draw the tile alone. `TO×7` takes the code's place (gold, 5×7 on the
  quad and 4×6 on the stack). Every face has `×`, so no hand-drawn glyph was needed. The row under it stays blank unless
  the team is in the bonus, when it shows `BONUS` in black on a red box. `BONUS` is hidden at breaks and finals,
  because the next period's bonus isn't known yet.
- **Bottom panel:** shows the line score by default. It rotates to a team box score (FG%, 3PT, REB, AST, TOV) and to
  player highlights. The highlights are two scrolling lines, away over home, with names in white and stat lines in teal.
  Both lines are the same length so they scroll in step. The sheet shows the start and end of the scroll. A play takes
  the panel the moment it happens, written NFL's way: a headline colored by tone (green for a score, gold for a foul,
  red for a turnover) over a white detail line that scrolls if it's too long. When two scoring plays land within 12 s,
  each gets 6 s, marked `1/2` and `2/2`.
- **Gray divider:** kept on the quad, and added on the stack above its bottom panel.
- **Clock on top, with quarter pips under it:** a quarter's pip turns solid gold once it starts; quarters still to come
  show as dim rings. In overtime the pips give way to `OT`, then `2OT`.
- **OT in the line score:** the column reads `OT` for one overtime, and `OT1 OT2` once there's a second.
- **Pregame:** the record (white) sits in the code's place, with the standing (teal) under it, e.g. `6-8` over `11th West,
  4th NW`. This is your `23-34 (8th West, 3rd NW)` split into two lines, because one line won't fit beside the tip
  column. The odds go in the gap between the teams as a third row, in the MLB pregame's green and in its form (the
  favorite's moneyline, then the spread): `MIN -265 (-6.5)`. The date is now the time to tip, `1h 23m`. Colors follow
  the MLB pregame card.
- **Run:** `MIN 7-0` over `LAST 1:28`. That is the run's real game-clock span (6:21 to 4:53), not the `1:23` in your
  example.
- **END Q1:** `END` over `Q1`, with the pips hidden. **HALF:** a countdown under it, cribbed from the NFL halftime card,
  counting down 15:00 from when the feed first reported `Half`. **CLOSE GAME:** removed; late and close is just the live
  card. **Postponed:** with a new tip it's the pregame card with `POSTPONED` in place of `TIPOFF`; with none it reads
  `POSTPONED` / `TIP TBD`. Neither shows odds.

#### Compromises by profile

- **Quad:** to keep three-digit scores clear of the `BONUS` box, the scores now end at x80 and the clock column starts
  at x82.
- **Stack:**
  - The clock shares one line with the pips, and `END Q1` stays on one line.
  - The bottom panel is two 4×6 lines:
    - line score: the two latest periods, `Q2 25-33`, with the label gold while that period is under way;
    - box score: two stats, `FG% 44-52` and `REB 24-29`;
    - highlights: no team codes;
    - captions: 4×6, no `1/2` marker.
  - A run takes over the bottom panel while it lasts.
  - Pregame shows only the conference rank, `11th West`. NBA divisions no longer affect seeding, so the division rank
    is the one dropped.
  - The tip time sits small beside `TIPOFF`. A postponed game with a new tip shows only the countdown, not the time of
    day.
  - `TO×2` sits 2 px from a three-digit score.
- **Single:**
  - The color bars can't name a club, so the code stays. It drops to 4×6 once a score reaches 100, as on the NFL single.
  - No `TO×` count.
  - **Bonus (proposal):** the code turns black on red.
  - No bottom panel, so no line score, box score, highlights, captions or run.
  - **Scoring play (proposal):** the scorer's score turns green while the play would show on the quad.
  - A foul has no compact equivalent.
  - Pregame drops the records and odds.

#### Open questions

1. Pregame standing: keep the two-line split, or put `6-8 (11th West, 4th NW)` on one 4×6 line and move the tip column
   to the bottom (which loses the spacing you liked)?
2. Odds: is the favorite's moneyline plus spread the right line, or would you rather see spread plus total?
3. Keep the `1/2` marker on back-to-back plays?
4. Single board: keep the inverted code for the bonus? At 4×6 (three-digit games) it reads poorly. Keep the green score
   for a scoring play?
5. When does a run end? A 23-2 run has to absorb the opponent's points, so the rule needs a threshold. That's for the
   next round, as you said.
6. `ATL` for the Atlantic division collides with the Hawks' code. Use `ATLC` or `AT` instead?
7. A tip that isn't today currently shows as a countdown (`19h 23m`, or `1d 2h` past a day). Show the weekday instead?
8. Order of two plays from one poll: ALL-STAR's player lines can't say which came first; only play-by-play
   (GOAT, $39.99) can. The sheet shows them in team order.
9. Captions say only what a change in a player's line can establish: a made 2- or 3-point basket, a free throw, the
   assist (one teammate's assist in the same read), a personal foul with its count, a steal, a block, a turnover.
   Shot and foul types (layup, dunk, shooting foul) need play-by-play, so the sheet reads `2-POINT FG GOOD` and
   `PERSONAL FOUL`. Tonight's recording (2026-11-18) measures how often one read holds more than one play.

### v3

Drawn by `tools/nba_card_study.py` (branch `agent/nba-cards-v2`) with the repo's own drawing stack, as in v2.

- Sheets: `nba-v3-contact-quad_128x64.png` (4×), `nba-v3-contact-stack_64x64.png` (6×), `nba-v3-contact-single_64x32.png` (6×).
  On the sheets, the two 6 s halves of one live turn sit side by side on a shared backdrop.
- Native PNGs (1 LED = 1 px): `native/<profile>/<card>.png`. A live turn is `<card>-a` (first 6 s) and `<card>-b`
  (second 6 s); the play queue is `live-queue-1` to `-4`.
- Labels as before: **Recorded** means a BALLDONTLIE Free state, checked against the sample. Everything else is
  synthetic, including every player, record, standing, odds line and win-meter value.

#### What each note changed

**Every live turn has two halves.** Each 12 s turn splits into two 6 s halves:
- **First 6 s:** each team's code (white) over its record (yellow, e.g. `6-8`).
- **Second 6 s:** its timeouts, count first (`4×TO`), over `BONUS` in black on red, or nothing if the team isn't in
  the bonus.

Every live card is drawn as a pair. At the end of a quarter the second half shows timeouts but no `BONUS`: the next
quarter's bonus isn't known yet.

**HALF and FINAL** keep the code and record up for the whole turn, with no timeouts or bonus. At a final, the records
include tonight's game (POR `6-9`, MIN `10-5`), and the loser's code and record are dimmed.

**Play queue.**
- One play holds the panel for the whole 12 s turn, with no marker.
- While two or more plays are waiting, each shows for 6 s, numbered `i/N`, and N grows as plays arrive.
- The sheet shows this as four frames: two plays arrive (`1/2`); during the first, two more come in, so the rest
  show as `2/4`, `3/4` and `4/4`.
- Once fewer than two plays are waiting, the panel goes back to its rotation.
- The 6 s plays line up with the 6 s halves, so the team rows keep alternating underneath.

**Clock and pips.** They sit centered in the 40 rows above the divider. While a run is on, they move up to make room
for `MIN 7-0` / `LAST 1:28`, and drop back once the run ends. Every other live card shows the centered position.

**Highlights** now show shooting as makes over attempts: `16 PTS 2/5 3PT 6/11 FG`.
- On the quad, the names stay still and the stats scroll beside them. This is the house's name-with-stats pattern.
- Both stat lines start in the same column, so they scroll in step. The pair shows the start and the end of the
  scroll; the scroll fits inside one 12 s turn.
- Each turn shows one leader per team. The next turn would show the next leader.

**Pregame (quad).**
- The top team's standing now sits above its record, so the two records sit on either side of the odds row in the
  middle, mirrored.
- `TIPOFF` (or `POSTPONED`) moved down into the space this frees, directly above the time.
- The Atlantic now shows as `Atl.` (BOS: `9th East, 3rd Atl.`); the other divisions are unchanged.

#### Compromises by profile

- **Quad:** none new.
- **Stack:**
  - The halves, `4×TO`, `BONUS`, and the code and record at HALF and FINAL all fit, in 4×6.
  - **Queue count:** there's no room beside a 4×6 headline for `i/N`, so the gray divider splits into N segments with
    the current play's segment in gold. This is a proposal.
  - **Highlights:** one leader per half, away first: the name and points on one line, the shooting on the next. Both
    lines fit, so nothing scrolls. There's no team code on these lines.
  - **Pregame:** the records are mirrored around the odds row, but `TIPOFF` stays on the small line beside the time
    under the teams. The space freed beside the top record is about 20 px, and `TIPOFF` needs 24.
  - **Clock:** the clock and pips are a single line with no state module, so nothing moves for a run; the run takes the
    bottom panel, as in v2.
- **Single:**
  - The clock and pips now sit together, centered in the right panel.
  - **First 6 s:** the code. There's no room for a record.
  - **Second 6 s:** `5TO`, then a boxed `B` in the same black-on-red style as `BONUS` when that team is in the bonus.
    I read your `5TO/B` as `5TO` plus the boxed `B`, with no slash drawn.
  - The v2 proposal that turned the code itself black on red is gone.
  - So that the `B` box clears a three-digit score, the codes start a pixel left (x5) and the scores and right panel
    sit a pixel right. Even so, the box is only 2 px from a three-digit score.
  - Halftime and final show the code all turn.
  - Pregame and the stat panels are as in v2.

#### Open questions

1. Stack queue: is the segmented divider readable enough, or should the stack drop the count?
2. Tonight's record at a final: should it change the moment the game goes final (as drawn), or only once the source
   confirms the standings?
3. The single's `5TO` + `B` sits 2 px from a three-digit score: OK, or drop the `B` when the score has three digits?
4. Still open from v2:
   - pregame odds form (moneyline plus spread, or spread plus total);
   - when a run ends;
   - a tip that isn't today (`19h 23m` / `1d 2h`);
   - which of two plays from one read came first (needs play-by-play; the sheet uses away, then home).

### v4

Drawn by `tools/nba_card_study.py` (branch `agent/nba-cards-v2`) with the repo's own drawing stack, as in v3.

- Sheets: `nba-v4-contact-quad_128x64.png` (4×), `nba-v4-contact-stack_64x64.png` (6×), `nba-v4-contact-single_64x32.png` (6×).
- Native PNGs (1 LED = 1 px): `native/<profile>/<card>[-a|-b].png`. `-a` is a turn's first 6 s, `-b` its second.
- Labels: **Recorded** means a BALLDONTLIE Free state, checked against the sample. Everything else is synthetic,
  including every player, stat line, plus-minus, record, odds line and win-meter value.

#### What each note changed

**Timeouts as a micro-break (all profiles).**
- When a team's count drops by one, the bottom panel shows `TIMEOUT POR` (gold, the NFL alert style) over `4 LEFT`.
- The specimen is recorded: POR went from 5 to 4 at Q3 7:18, the quarter's first timeout.
- **Hold rule (please confirm):** the caption holds the timeout's first 12 s turn. For the rest of the break, the
  bottom panel rotates the stat panels: the box score, then the player lines, one turn each, walking down the order.
  The line score returns when the clock runs again. The sheet shows turns 1 to 4.
- **Two lengths, one caption.** The first and second timeouts in a regulation quarter are the long class (about
  3½ min); the third and later, and every overtime timeout, are the short class (1½–2 min). The class is used only
  to plan the break. The caption is the same for both and never says "TV".

**Challenges and reversed calls (quad, stack).**
- **Won challenge** (the count comes back while the clock is still stopped):
  - Quad: `POR CHALLENGE WON` over `BLOCK, NOT FOUL: T.Camara`, or over `CALL REVERSED` when no player line changed.
  - Stack: 16 characters don't hold that, so the turn splits. First 6 s: `POR CHALLENGE` over `CALL REVERSED`.
    Second 6 s: `BLOCK, NOT FOUL` over `T.Camara`.
- **A call reversed with no challenge signal:**
  - Quad: `CALL REVERSED` over `FOUL OFF J.Randle`.
  - Stack: `CALL REVERSED` over `FOUL OFF`, then over `J.Randle`.
  - No challenger is named.
- A ruling holds one turn.
- A lost challenge reads as a timeout.
- Wording for each change in a player line:
  - `-1 PF`: `FOUL OFF`
  - `+1 BLK, -1 PF`: `BLOCK, NOT FOUL`
  - `-1 TOV, -1 PF`: `OFFENSIVE FOUL OFF` (not drawn; on the stack it would scroll)

**Player lines ordered by plus-minus.** Each turn shows the next player from each team, in descending plus-minus
order (ties go to points). That's why T.Camara (+3, 8 PTS) leads POR, ahead of D.Avdija (-4, 16 PTS).
- Plus-minus is shown on every profile with a stat panel, in green (+), red (−) or gray (0).
- Quad: it sits in a fixed column after the name. Because of that, the stats lane narrows from about 58 px to 43,
  so more of each line scrolls.
- Stack: it shares the first line with the name. To make room, the second line drops the 3PT split and keeps
  `22 PTS 8/15 FG`.

**Stack.**
- `n×TO` and `BONUS` moved 1 px right.
- **Code and record in two sizes:**
  - While both scores have two digits: 5×7, with 3 blank rows between the lines.
  - Once either score reaches 100: 4×6, at the face's own line pitch (1 blank row), so the lines read as one block.
  - The line-score pair shows the larger size; overtime and double overtime show the smaller.
- **Pregame:** both teams show the code (white) over the record (cyan), in 6×10. No standings, no mirroring. The
  odds row and the tip lines are unchanged.
- **Clock row:** the clock sits 2 px from the left edge; the pips, `OT` or `2OT` sit 2 px from the right.
- **Line score:** `Q1` alone after the first quarter; `Q1`/`Q2` through halftime; `H1`/`Q3`; `Q3`/`Q4`; overtime as
  in v3.
- **Final:** the line score is gone.
  - First 6 s: the winner's best player. Second 6 s: the loser's.
  - The first line is the name and points; the second is the biggest of rebounds, assists, blocks and steals, as
    many as fit.
  - **"Best" is by game score, not points.** For POR, game score picks D.Avdija (22 PTS on 13 shots) over S.Sharpe
    (26 on 24).
  - A long name like C.Cunningham takes the whole first line, and the points move to the second.

**Single.**
- **Stacking: the larger font fits, exactly.** Each team's lane is 16 rows.
  - 5×7: `5TO` is 6 rows of ink, then 1 blank row, then the box: 6 rows plus a red row above and below, 8 in all.
    That's 15 rows, leaving 1 spare.
  - The away block takes rows 0–14 and the home block rows 17–31. So the 2-row gap between the lanes is wider than
    the 1-row gap inside a block.
  - 4×6 (once a score reaches 100): 5 + 1 + 7 = 13 rows, centered in each lane.
  - The same rule as the codes applies: 5×7 while both scores have two digits, 4×6 once either reaches 100.
- **`BON` fits, so it's kept.** In 5×7 the box is 16 px wide (x5–20), with 9 clear columns before a two-digit
  score. In 4×6 it's 13 px (x5–17), with 6 clear columns before a three-digit score (v3's `B` had 2).
- **Pregame:** the tip doesn't fit in 6×10 with room to breathe.
  - `6:00 PM` would take 39 of the 40 columns right of the codes, and `12:00 PM` 45.
  - So the tip and `1h 23m` share 5×7, each on its team's code row.
- **Final:** a big `F` (8×13B). In overtime, `2OT` sits under it in 6×10, the largest face that fits the 20 px
  module, with its ink on the home score's rows.

#### Compromises by profile

- **Quad:** none new. The stats lane is narrower (see above).
- **Stack:**
  - A ruling's words split across the turn's two halves.
  - Player lines drop the 3PT split.
- **Single:**
  - There's no bottom panel, so while a timeout lasts, `TO` over the team's code replaces the clock and pips,
    the way `END`/`Q1` does at a quarter break. The period isn't shown during the break.
  - There are no ruling captions. A restored count shows up in the next timeouts half.
  - A team's `nTO` keeps its row whether or not `BON` is under it, so turning the bonus on only adds the box.
    Without the box, the away count sits high in its lane.

#### Flag on a reading

In the sample, MIN's count rose from 4 to 5 at Q3 7:18 (game 0, state 156), with the clock stopped. MIN had no
drop in that stoppage; its last drop was at Q2 6:57. If every rise counts as a won challenge, that would be
captioned `MIN CHALLENGE WON` at the wrong moment. I'd call a won challenge only when the rise comes in the same
stoppage as that team's drop, and otherwise just update the count.

#### Open questions

1. Is the timeout hold rule above right: caption for one turn, then the stat panels until play resumes?
2. Should the final's best player be picked by game score (as drawn) or by points?
3. Single timeout: `TO`/code in place of the clock and pips (as drawn), or keep the clock and drop the marker?
4. Single overtime final: `2OT` in 6×10 sits 3 px from the home score. Should it drop to 5×7 for more room?
5. Still open from earlier passes:
   - Should tonight's record change at the final (as drawn), or only once the source confirms the standings?
   - Pregame odds form: moneyline plus spread, or spread plus total?
   - When does a run end?
   - How should a tip that isn't today read?
   - Which of two plays in one read came first?

### v5

Drawn by `tools/nba_card_study.py` (branch `agent/nba-cards-v2`), as in v4.

- Sheets: `nba-v5-contact-quad_128x64.png` (4×), `nba-v5-contact-stack_64x64.png` (6×), `nba-v5-contact-single_64x32.png` (6×).
- Native PNGs: `native/<profile>/<card>[-a|-b].png`.
- Labels as before: **Recorded** is a BALLDONTLIE Free state checked against the sample; everything else is
  synthetic.
- **New specimens:** two late-season pairs, DEN 41-30 at LAL 44-27, one with two-digit scores and one with three.
  Most of a season's records have five characters, and no earlier specimen did.
- **Width checks:** every width below is the worst case, with the widest NBA code, a `00-00` record and `7×TO`,
  measured against the score's first lit column on the rows they share. The tool refuses to draw if any of them
  touch; `--fits` prints the table.

#### What each note changed

**Quad.**
- **Up-size:** the code, record and `n×TO` are 6×10 (was 5×7) while both scores have two digits. `BONUS` stays 5×7.
  - A `00-00` record ends at x51, and a two-digit score starts at x60: 8 blank columns.
  - Against a 1xx score (starts at x51), the same record would overlap the score by a column. So from 100 the
    whole block goes back to 5×7: the record ends at x46, 4 blank columns.
  - 7×13 also fits the width (3 blank columns), but it leaves one blank row between code and record and between
    the two teams, and it competes with the score. I kept 6×10.
- **Scores:** every score moved 2 px left (right edge x78). The clock, pips, `END`/`Q1`, `HALF` and `FINAL` center in
  x80–127.
- **`FINAL`** (and `2OT` under it) is now in 8×13B, the bold face of the single's `F`.
- **Plus-minus:** each row puts its `+n` one space after its own name, and its stats follow. The rows no longer line
  up.

**Stack.**
- The code and record moved right to x24, the timeouts' inset.
- **Up-size:** the code and record are 6×10 while both scores have two digits, and 5×7 from 100 (was 5×7 and 4×6).
  - With a 1xx score, a 6×10 code would end at x40, touching the score at x41. A 5×7 code leaves 3 blank columns.
  - **The record now sits under the score's ink** (rows 13–19, one blank row below the score), so it can run beneath
    the score. That is what makes the up-size possible.
  - It also fixes a collision v4 had but never showed. v4's 4×6 `00-00` reached x41, into a 1xx's first digit, and
    at x24 a 5×7 record would have touched a two-digit score.
- `n×TO` is 5×7 while both scores have two digits (5 blank columns before the score) and 4×6 from 100. `BONUS` stays
  4×6.

**Single.**
- **Records under the codes, on every card that shows a code:** live first halves, `HALF`, `F`, and pregame.
  - Each score moved up 2 rows in its 16-row lane, so its ink is on rows 2–8.
  - The code shares the score's rows. The record (5×7) takes rows 10–15, under the score with a blank row between.
  - So a five-character record (ending at x28) can run beneath a 1xx score (starting at x24).
  - Pregame has no score, but its right-hand column starts at x26. So the record there is 4×6 and ends by x23.
- **Up-size:** the code is 6×10 while both scores have two digits (8 blank columns before x30), and 5×7 from 100 (5
  blank before x24).
  - A 6×10 code 2 px from a 6×10 1xx read as one word (`DEN104`).
  - `nTO` and `BON` stay 5×7 on every card. 6×10 timeouts over the box would fill all 16 rows of the lane, with no gap
    between lanes.
  - v4's 4×6 at 100+ is gone: the box now clears a 1xx score by 3 columns.
- **Pregame:** the tip (5×7, gold), the countdown (5×7, white) and the favorite's moneyline (`MIN -265`, 4×6, odds
  green) stack in the right column, with 2 blank rows between each.

#### Your answers, folded in

- **Best player at a final, by plus-minus:** the winner's highest plus-minus, then the loser's, with ties going to
  points. MIN: R.Gobert +14. POR: T.Camara +1, not S.Sharpe's 26 points. The first line is the name and plus-minus,
  the second the points and the line's biggest other numbers.
- **A tip on another day:** the date (`11/17`) takes the tip time's slot, and the time drops into the countdown's
  slot, so it reads `11/17` over `12:00 PM`, with no countdown. A tip later today keeps the time over `1h 23m`.
  - Drawn on the postponed card with a new tip, on all three profiles. `POSTPONED` keeps its place on each.
  - Quad: `POSTPONED`, `11/17`, `12:00 PM` down the right column.
  - Stack: `POSTPONED 11/17` over a big `12:00 PM`.
  - Single: `POSTPONED` takes the tip's slot, so the two lines move down one: `11/17` (5×7), then `12:00 PM` (4×6,
    in the odds row).
- **Two plays from one read are ordered:**
  1. by a slate score caught between the two baskets, when there is one;
  2. otherwise, with a foul before the free throws it led to;
  3. otherwise, in the order the rows came in.

  The sheet's queue is labeled as ingest order.
- **Accepted as drawn:**
  - the timeout hold rule;
  - the single's `TO` over the code during a timeout;
  - the single's `2OT` beside the home score;
  - the odds form;
  - the record updating at the final.
- **Deferred to the next external review:** when a run ends (drawn as in v4).

#### Compromises by profile

- **Quad:** the code, record and timeouts go back to 5×7 once a score reaches 100.
- **Stack:**
  - The record runs beneath the score.
  - The home record ends one blank row above the clock line.
  - `POSTPONED` and a time won't fit one 4×6 line (70 px). So if a postponed game's new tip were later today, the
    board would show the time and drop the countdown.
- **Single:**
  - The scores sit 2 rows higher in their lanes.
  - The pregame record is 4×6 where the live cards use 5×7.
  - The record and the clock share rows, both gold, at opposite ends of the board.

#### Open questions (all raised by this pass)

1. Single: are the scores 2 rows higher in their lanes all right? That's what lets the record fit under them.
2. Stack: is the record running beneath the score readable, and is a home record one row above the clock tight
   enough to accept?
3. Single pregame: is a 4×6 record acceptable there, or would you rather the right column narrow so it can be 5×7?

### v6 (locked 2026-11-19)

Drawn by `tools/nba_card_study.py` (branch `agent/nba-cards-v2`), as in v5.

- **Sheets:** `nba-v6-contact-quad_128x64.png` (4×), `nba-v6-contact-stack_64x64.png` (6×) and
  `nba-v6-contact-single_64x32.png` (6×; only its postponed cards differ from v5).
- **Native PNGs:** `native/<profile>/<card>[-a|-b].png`.
- **Width checks:** as in v5, every width is checked at its worst case: the widest NBA code, a `00-00` record and
  `7×TO`, against the score's first lit column on the rows they share. `--fits` prints the table.

#### What each note changed

**Quad.**
- **The code and `n×TO` stay 6×10 at any score.**
  - Against a 1xx score, whose ink starts at x51, the widest 6×10 code ends at x39 (11 blank columns) and `7×TO` ends
    at x45 (5 blank).
  - **Only the record shrinks.** A 6×10 `00-00` would end at x51, on the score's first column, so from 100 the record
    alone drops to 5×7. It then ends at x46, with 4 blank columns.
  - `BONUS` is 5×7 as before and ends at x48, 2 blank columns before a 1xx.
- **Final:** `FINAL` stays bold (8×13B); the `OT`/`2OT` under it is back to the regular face.

**Stack.**
- **Records are 4×6 on every scored card, at any score.**
  - The record sits under the code, with two blank rows below the score's ink.
  - It ends at x42, so it clears a two-digit score (from x48) by 5 columns.
  - A 1xx score starts at x41, leaving 16 columns from x24, and a five-character record needs 19 in 4×6. So the
    record still passes under the score's first 2 columns, with 2 blank rows between. In 5×7 it would pass 7
    columns under.
  - Codes keep v5's rule: 6×10 with two-digit scores, 5×7 from 100.
  - The pregame keeps its 6×10 records, since it has no score to run into.
- **Pregame:** see the pregame entry below.
- **Final in overtime:** `FINAL/2OT` on one line, and `FINAL/OT` for a single overtime.

**Single.** Unchanged from v5 except the pregame (below).

#### Pregame on every board

`TIPOFF` is now `TIP` and `POSTPONED` is now `PPD` on all three boards, and `TIP TBD` stays. No line moves. The
stack was approved as drawn in v6.1 (it replaced v6's rearrangement), and the quad and single now follow it.

**Stack.** Back to v5's order: a label line over a small line. The shorter labels let the top line grow from 4×6
to 5×7.
- Today: `TIP 6:00 PM` (5×7) over `1h 23m` (4×6).
- Postponed with a new tip: `PPD 11/17` over `12:00 PM`.
- No new tip: `PPD` over `TIP TBD`.
- The widest case, `TIP 12:00 PM`, is 58 px in 5×7, leaving 3 px each side; it would be 69 px in 6×10. 5×8 is no
  wider and no taller in its capitals.
- A pregame on another day would read `TIP 11/20` over `6:00 PM`.

**Quad.** The label has its own line here, on the top record's row, over the time on the odds row, over the countdown
on the bottom record's row. The label and the time are the large pair, and the line under them stays 6×10, so the
column keeps the stack's order of size.
- **Label, 6×10 to 9×18B (the score face):** `TIP` and `PPD` are 27 px (x94–120), where `TIPOFF` was 36 and
  `POSTPONED` 54. It's 9×18B because of height: its capitals are 10 rows, on rows 16–25, between the top standing
  (ink ends row 12) and the time (ink starts row 28). That leaves 3 blank rows above and 2 below. 10×20's 13-row
  capitals would leave 1 blank row on each side.
- **Time or date, 6×10 to 6×13:** this line can't grow wider. `12:00 PM` is 45 px in any face 6 px wide, so
  right-aligned it starts at x83, one blank column past the odds' ink (`MIN -265 (-6.5)`, ink to x81). 7×13 would
  need 52. 6×13 has 9-row capitals (6×10's are 7) on rows 28–36. 6×13B was rejected: its digits fill the 6 px cell
  and run together.
- **Countdown, or the time under a date: stays 6×10,** on rows 40–46, two blank rows under the time. `TIP TBD` also
  stays 6×10 where the time goes.
- Today: `TIP` / `6:00 PM` / `1h 23m`. Postponed: `PPD` / `11/17` / `12:00 PM`, or `PPD` / `TIP TBD`. On another
  day: `TIP` / `11/20` / `6:00 PM`.

**Single.** Today's pregame never had a label (the tip time is its gold top line), so it's unchanged. On the two
postponed cards, `PPD` replaces `POSTPONED` and grows from 4×6 to 5×7: 15 px, centered in the 38-px column. It sits
on rows 5–10, the same slot, face and gold as today's tip time, with two blank rows above the date. A 6×10 `PPD`
would need a row above that slot, so nothing else grows.

#### Compromises

- **Quad:** a 6×10 code or `n×TO` can sit over a 5×7 record in a 1xx game.
- **Quad pregame:** a tip time with a two-digit hour leaves one blank column after the odds. When the odds line
  would leave less than one blank column before whatever shares its row (the tip time, a date or `TIP TBD`), it
  drops its spread: `MIN -650 (-12.5)` against `12:00 PM` shows `MIN -650`. The sheets' specimens all keep theirs.
- **Stack:**
  - With a 1xx score, the record passes under the score's first 2 columns.

#### Open questions

None: the stack pregame's 6×10 records were accepted as drawn.

## The quad pregame, side by side (2026-12-15)

The owner's note: "I've never loved the pregame card layout. Let's try a new one." Only the quad changed. The stack and
the single are as v6 drew them.

**First pass.**
- The clubs sat side by side on the top panel, like a boxing card's tale of the tape. Each tile was at the board's
  outer edge, with the code, record and a two-line 4×6 standing beside it.
- The odds, a size up from 4×6 to 5×7, sat over the tip on one line on the lower panel.
- A tiles-inside variant was offered beside it. The owner approved tiles outside.

**As built, with the owner's four changes:**
- **Records** are in the live card's gold.
- **The standing** is a size up, 4×6 to 5×7, the next face on the ladder.
  - `15th West` is 45 px in 5×7, and a column beside a tile has only 38: the away and home lines would meet in the
    middle.
  - So the standing runs under the tile instead, from its outer edge, where it has the half's width. `15th West` and
    `15th East` leave 38 blank columns between them.
  - The tiles moved up to the board's top corners (rows 0–19, as the live card's), with the code over the record
    beside each, centered on the tile's rows. The standing's two lines sit two blank rows under the tile, on rows
    22–27 and 29–34.
- **The odds and the tip** moved down under the standing: ink on rows 40–45 and 50–58, four blank rows apart as
  before.
- **The tip** still shows the listed time and counts down to it, then `SOON` until the game goes live.

**Compromises:**
- The standing's second line crosses the seam between the top panels and the lower ones. The odds and the time on the
  old card crossed it too.
- The odds sit five blank rows under the standing, not eight. Keeping eight would leave the tip two rows from the
  board's bottom edge, one under a colon's tail.
- As one line, `11th West, 4th NW` would be 85 px in 5×7, wider than a panel, so the standing stays two lines.
- The odds keep their spread at any real line: `MIN -650 (-12.5)` is 80 px. A line wider than the board would still
  drop it.

## The quad pregame's VS (2026-12-16)

The owner's note on the side-by-side card: "looks great. add a nice "VS" in between the teams, roughly in the middle of
the top panel." The legacy board had no pregame `VS` to borrow; its only "vs" was lowercase, inside a scrolling line of
starters.

**Offered, three variants on the quad:**
- **A:** `VS` in 9×15B white, centered on the tiles' rows (ink on rows 5–14), as each club's code and record are.
- **B:** A in the card's gold.
- **C:** A centered on the top panel's rows 0–31 instead (ink on rows 11–20).

**As built: A.** It reads with the codes as one line, `POR VS MIN`, where gold would join the gold records and `TIP`.
- 9×15B is the bold face a size over the tip's 6×13. Its V and S are clean at 17 px; 7×14B's S and 8×13B's V aren't,
  and 10×20 is thin.
- Centered across the board, its ink takes columns 55–71: the V on the left top panel and the S on the right, with
  the blank column between them at the seam.
- Beside the widest records a season reaches (`41-41`), it keeps seven blank columns at left and eight at right.
- Nothing else moved. The pixels that changed in each golden are all inside the `VS`.

**Compromises:**
- The stack and the single have no `VS`. On the stack, the only rows between the clubs hold the odds, and they're
  blank only on a card without odds, where a `VS` would come and go. On the single, the clubs' rows meet.
