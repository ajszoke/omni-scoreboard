# Status — Omni Scoreboard

_Living status doc: what runs today, what's open, and what's next. Keep it short and current. Update it when state
changes, and move finished detail out instead of piling it up here. The history is in git (`git log`, the PRs) and
in the external review's log (`~/omni-review/plans/omni-build-fidelity-REVIEWS.md`, machine-local)._

## Now (2026-12-13)

**Where things stand:**
- **`main`** @ `4256b32`: PRs #1–#160 are merged.
- **Gates:** 5,710 tests; `omni/` and `cloud.market_service` at 100% line and branch (`fail_under = 100`); mypy strict and black clean.
- **External review:** rounds 1–10 are done. Round 9 (2026-11-28) designed the family service (ratified in #145) and set a safety batch, now merged (#147–#149); its follow-ups on setup, the RESET button and the Danger Zone are settled (2026-11-30). Round 10 (2026-11-30) made leverage the core of card selection: the model registry and the pinned NFL win probability (#154), the NFL pregame card (#156), and the red-zone factor the owner ratified (G105), running as policy 5 in shadow (#159). Round 11, briefed 2026-12-13, reviews every change since round 10 and designs the new telemetry.

### What runs

- **The shared board** (`python -m omni.app`) runs MLB, NFL and NBA on one queue. Each league has its own delay-safe pipeline, and all share one poll plan, a quota ledger per provider account, and the tower's rotation.
  - **Defaults in code** (since 2026-12-10, the owner's rule: a policy feature the owner wants is on by default, with an opt-out flag): `--board-policy 4` with policy 5 in shadow beside it (`--no-shadow`), the live meter (`--no-meter`), and the preseason nerf and the postseason buff. Leagues, plans, favorites, scroll speed, time zone and the sink's brightness stay flags: `--leagues mlb` and Free plans unless told (a paid plan is never a default).
  - **The user's launch:** policy 4 (policy 3 with NFL primetime) with policy 5 in shadow beside it (permanent since 2026-12-10, and a code default under /4; it decides nothing shown), the live meter and the pregame odds on, NFLMeta Builder, BALLDONTLIE ALL-STAR, favorites `nfl:CAR` and `nba:CHA`, `medium` scroll, and 80% brightness. The exact command is in the `run-on-board` skill.
  - **How frames reach the panel:** they render on the dev machine (WSL) and go over SSH to the Pi's display process (`tools/board_frame_sink.py` with `omni/app/receiver.py`). The receiver acknowledges each frame, and a card is booked on its confirmed first frame.
    - **Before a swap** the receiver checks the frame again: one whose session ended, or that the watchdog overtook, while it was drawn never goes up. Frames from a session it blanked are ignored. NFL captions and the NBA panel move on only for confirmed frames that put their card up or continued it (#148).
  - **One sink at a time** (#138): a starting sink takes the panel's lock and stops the one that held it, and the Pi's sshd drops a vanished client within about a minute (`tools/pi/sshd-omni-keepalive.conf`). A relaunch needs no cleanup. The lock is one file, `/run/lock/omni-board-sink.lock`, and a sink that can't open it won't start (#148). Two *apps* can still trade the panel: the displaced app respawns its sink, so one app per board is BACKLOG M5-009 (#146).
- **NFL's fallback** is the single-game runner, `python -m omni.app.football`.
- **Retention:** the expiry sweep runs in the shared app at start, hourly and at exit (#135). Run the board from the main checkout so the sweep covers its `build/`.

### By league

- **MLB** (off-season):
  - **Cards:** pregame, live, final, big-play and no-hitter, plus a perfect-game bid from a complete play log. They're built on StatsAPI behind a typed provider.
  - **Visuals:** logo tiles with alts for a clash, the win meter (Polymarket US first, then MLB's model), and Bovada's pregame odds.
  - **Statuses:** every StatsAPI status is mapped (#134), so a game under review or challenge stays live.
- **NFL** (NFLMeta Builder on the user's board):
  - **Cards and strip:** the live card with timeout and challenge pips, possession, and a play strip.
  - **On Builder,** every live game is read with its plays, so each card has its pips and its latest line (#129).
  - **The meter** comes from Polymarket US's public quotes.
  - **Weighting:** a 10-point win swing is offered at any time, and the first half's last two minutes get the late boost. A rotation card shows its game's latest line while that line is recent.
  - **The pregame card** (review round 10): on all three profiles, from 90 minutes before kickoff until kickoff, a window the card carries so the queue keeps to it under any policy. Each club's W-L-T is counted from nflverse's schedule (CC BY 4.0), read at most daily, and is for the card alone.
- **NBA** (BALLDONTLIE ALL-STAR on the user's board):
  - **Cards:** v6, on all three profiles (#121), with the 2026-11-28 batch (#140):
    - **Lanes:** in play, each team's lane shows its code and record for 3 s, then its fouls this period and timeouts left for 3 s (`4×FLS`, `9+`). The fouls are boxed in red while the other side is in the bonus. A team with no timeouts left has its `0×TOL` faded to dim gold. At every break and at a final the lanes hold the code and record.
    - **The period** reads in words (`3rd`, `OT`; `END` over `1st`). `--nba-period pips` keeps the pips.
    - **An observed run** (`MIN 7-0` over `LAST 1:28`) comes from a tracker over the released slate (`omni/events/basketball_run.py`). It's hidden late in a close game. Every released sample recomputes it, read against the score the card shows: `LAST` is the game clock from its baseline to the newest sample, so it runs on between scores. An answer keeps it one 12 s turn from the answer's first showing as the interval (`MIN 7-2`, then `MIN 7-4`). Three scoring changes since it went on decide it afresh. Any other end takes it off at once.
    - **Captions** lead with the team's code. A play held a whole turn shows its players' stat lines in its second half. Turnovers and steals caption as filler.
    - **A risen score** turns green as it clears the delay, before its play is captioned. The play up when it rises comes off unless it scored for that side, and the green holds through the scoring caption. A later play or the other side's score ends it sooner. With no caption it ends after 60 s, or after one 12 s turn on the slate alone (`omni/app/nba_score_hold.py`). While it holds, the score steps with its scoring captions: the points of those still waiting stay off it (and off the line score, the stat panels' lines and the run) until each takes the panel, so an and-one reads 12, then 13 beside its free throw. The score never drops below one already shown.
    - **An and-one** (a basket and the other side's lone shooting foul at its moment, joined only when the shooter's lone free throw follows) shows as one caption, `MIN: 2PT FG + FOUL` (the stack: `MIN: 2PT + FOUL`), with the scorer over the fouler. The free throw keeps its own caption.
    - **A foul-out** (the sixth personal foul in a player's line, an offensive one included; overtime starts no count over) shows as `LAL: FOULED OUT` over `L.Doncic (6th foul)` (the stack: over the name alone) in place of the foul's caption. It holds a whole turn, even in a run, with a ruling's 120 s to start; its second half shows the player's line. An and-one whose foul is the sixth is told apart: the basket, the foul-out, then the free throw. Until the final, the player leaves the live duel, never ahead of that caption: once it has taken the panel or been dropped, at the next showing, the duel starting over. A board that began watching after the foul reads it from the line itself and leaves them out from its first showing; a correction back to five fouls puts them back. The team box and the final's panels keep them, and the sixth counts toward the team's fouls. The single shows only the team's count.
    - **Stat lines** use a half space between a number and its label, and show the plus-minus wherever it fits. An even plus-minus reads `±0`. On the stack, a name too long for its line beside the plus-minus scrolls, and the plus-minus holds at the right edge.
    - **Pregame standings** cut one-word divisions with a period (`Atl.`, `Cen.`, `Pac.`; #141).
    - **The quad pregame** (2026-12-15) sets the clubs side by side across the top, a tale of the tape: code over gold record beside each tile, a white `VS` (9×15B) between them (2026-12-16; the quad only), and the standing (5×7) under each tile; then the odds (5×7) over a one-line tip.
    - **The box score's second line** (2026-12-16) follows the first in the stat rotation, a whole turn of its own: `PF FT OREB STL BLK` on the quad, each team's game totals (the lanes keep the period's fouls), in the first line's shape, a count then a made-att pair; `PF 25-35` over `FT 35/44 30/39` on the stack. The single has no panel.
  - **Records** count each final as the board has shown it, through the delay: a season read leaves out the games the board holds, and a corrected winner moves the records once, when it's released (#149).
  - **Timeouts:** a timeout is taken as a long TV break only when its quarter's order is known. A quarter first read past its full clock, read in a catch-up, or with a count down by two, isn't; nor is Q4 near its 3:00 cap until two of its timeouts were seen (#147).
  - **Feed:** the provider gives records and ranks (#122). The feed deriver turns reads into baskets, free throws, fouls, technicals, timeouts by length and challenges (#127).
  - **Shared board:** NBA's breaks for the director and NBA's odds (#128): Bovada's pregame line and Polymarket's meter.
  - **Fouls across a restart:** each live game's foul count is kept under `--state-dir` (`nba-fouls.json`, at most every 5 s and at exit). A restart or a host's gap takes it up from the first lines read after, if that read is within 15 minutes, in the same period and not behind, with every player kept still there and none two fouls down. A period begun in the gap stays unknown, as before.
  - **Captions:** no `i/N` queue count (#130). A long player name scrolls (#126).
  - **The board's own recording** (2026-12-16, on by default; `--no-nba-recording` turns it off): while NBA reads BALLDONTLIE live, the shared app keeps every answer it gets, in the standalone recorder's format and with no request of its own, and a `shown.jsonl` of what the panel showed of NBA (a line a change, at the display's word: the card up, its clock, the score as shown (a held point off it until its caption) and each side's green, counts, the bottom panel's words and lines, the run as drawn), read through the renderer's own rules. A folder a night, by the US Eastern date: `build/recordings/balldontlie/nba/board/<date>/`. Kept, and gzipped once two days past. NBA alone: no NFL, meter or odds.

### Board policy and visuals

- **Policy 3** (`omni-board-policy/3`, `BOARD_POLICY.md`): v2's design with the 60–90% favorite floor, named on 2026-11-28 so no trace passes for /2's. Opt-in with `--board-policy 3`; the retired `2` is read as 3 and says so. The user's launches used it until policy 4.
  - **Rotation:** debt-based toward leverage-weighted targets, and the same card may repeat.
  - **The favorite floor** is `0.60 + 0.30·max(G)` (60% in a blowout, 90% close and late).
  - **Leverage** is a labeled proxy in every league until a model passes validation.
- **Policy 4** (`omni-board-policy/4`, 2026-12-07): policy 3 plus primetime, the default since 2026-12-10 (`--board-policy 4`), and the user's launch. An NFL game kicking off on any day but Sunday, or on a Sunday at 6:00 PM Eastern or later (widened 2026-12-10, the day /4 went live), counts as a second favorite, so it shares the floor with a favorite about evenly (MNF 39% beside CHA's 33% at equal leverage, against 8% beside 72% under /3). NFL only: the NBA has no national-TV data. Policy 3 stays selectable for rollback.
- **The preseason nerf and the postseason buff** (2026-12-10, `BOARD_POLICY.md` §3.2): two settings, both on by default (`--no-preseason-nerf`, `--no-postseason-buff` turn them off), that policies 3 and 4 honor, and policy 5 in shadow.
  - **The nerf:** a game in the preseason drops one tier: a first favorite counts as a second, a lower favorite or a primetime game as a matinee, and a matinee weighs 0.4. Only MLB's StatsAPI marks the preseason (spring training and exhibitions); NFLMeta and BALLDONTLIE don't, so NFL and NBA preseason games aren't nerfed. Not yet seen live.
  - **The buff:** the stakes' `J` for a postseason game or an NBA Cup knockout, as it always was; off, they weigh as the regular season's.
- **Policy 5** (`omni-board-policy/5`, `BOARD_POLICY.md` §3.6): /4 plus the red-zone factor, in shadow only, over whichever of /4 or /3 the board runs. On by default under either since 2026-12-10, with its model loaded as the app starts; `--no-shadow` turns it off, and under policy 1, or when its model fails its checks, none runs and the app says why. It decides nothing the board shows, and it can't stop the board: it steps after each frame is handed over, on the input the board's cue decided from, and one that fails or overruns its budget is stopped for the run with a `shadow stopped` line while the board paints on. The user's launch runs it beside /4. Its packet (with /4 as the control, a primetime night with CHA among its runs) and its historical check pass. On a primetime night the bump comes out of CHA's share, up to about 1.1 points. The owner canary waits on the model's holdout gates, the Pi budget and physical receipts.
- **Clash:** two tile colors clash under CIE76 < 25 or CIEDE2000 < 20 (#124). Home keeps its primary, and away switches.
- **Meters** are lifted to WCAG 4.5:1 against black (#133). Charlotte shows a teal hornet on purple, with a teal meter.
- **Marquees** only scroll forward: they hold at the head, travel, hold at the tail, then jump back (#137). A line back in its lane after a frame without it (a player panel come round again, a play's words after its players) starts at its head and holds its full 2 s (2026-12-15); it used to resume its old cycle, often mid-scroll.
- **Tiles:** the Pacers' P on navy and white tiles, and the Grizzlies a pixel lower (#139).
- **Render cost** (#131): each string's raster and each matchup's treatment is cached, and the canvas pastes in C. A quad frame on the Pi 3A+ fell from 104 ms to 11.7 ms. A Pi Zero 2 W is projected from that to fit every profile (about 16 ms a quad frame, scaled by clock), until a native canary measures it.

### Data rights and retention

- **The terms:** each source's terms are typed in `omni/providers/rights.py`, with the user's display ruling beside them (`AGENTS.md`, "Data policy").
- **NFLMeta** allows no standing copy, and the user's rule is one week. Since 2026-12-13 an ordered trail that could recover a game counts as a copy, in any words. So recordings, run logs and the shared app's log are stamped, and the sweep mines each one into counts pooled by day (`build/telemetry/<kind>/<date>.json`; no ids, times of day or scores), then deletes it. No redacted log is kept.
- **The shared app's log** goes to `build/logs/shared/<UTC time>/app.log` with `--log-dir build/logs/shared`: stamped before its first byte, a new folder every day, swept within the week.
- **`tools/redact_run_log.py --check`** gates anything bundled or shared, and fails closed on anything it can't vouch for.
- **2026-11-25:** every raw NFLMeta copy on the dev machine was mined or redacted. That includes the round-4 review bundle, whose one raw log was swapped for its redaction.
- **BALLDONTLIE's key** never goes onto a friend's board.
- **BALLDONTLIE's data may be kept:** the recorder's nights and the board's own (`build/recordings/balldontlie/nba/board/`) are stamped to keep, and the sweep passes them by. Neither holds the key: a record keeps only the answer's own headers, never one that could carry a credential, and the HTTP client withholds the key from any answer that echoes it.

## Open

- **Family boards: decided 2026-11-28** (review round 9, ratified).
  - A central AWS collector holds the keys and releases each board's state after that board's delay. Boards keep the director, rotation and rendering.
  - The lanes are NFL and NBA first, within a $20 a month AWS envelope.
  - The design is `docs/design/family-service-2026-11.md`. Setup is QR-first, assigned at handoff, with authorized browsers (2026-11-29). Then the owner pivoted the same day: a hard RESET button, no paper setup card, and a passkey only for the Danger Zone (Wi-Fi and networking, hardware admin, identity). The button's behavior and the paper-free Wi-Fi handoff are settled (2026-11-30, review round 9's second follow-up) and in the design record.
- **On the device:**
  - `MatrixDisplaySink`/`MatrixCanvas` set pixels one at a time from Python; render into `PillowCanvas` and push one `SetImage`.
  - The app doesn't run on the Pi yet. The first family board (a Zero 2 W and a Triple Bonnet) lit all four of its panels through the sink on 2026-12-21, one at a time, with no panel type (`HARDWARE.md`).
  - A family quad runs `--parallel 2` on the Triple Bonnet. The sink's default of 6 PWM bits shows nothing under about 13% brightness, so a board that dims needs more bits (`HARDWARE.md`).
- **Board:**
  - one health for the whole board (its healthiest league's), so dimming isn't per league yet;
  - leverage models in shadow, to replace the proxies;
  - one app per board (BACKLOG M5-009): the newest app takes the board, and the one it replaces exits;
  - the stateless decide-every-tick board, which the user parked on 2026-11-25.
- **NFL:**
  - a persisted play cursor, to save a full re-read (about 280 rows a game) at each restart;
  - playoff overtime, where the pips are hidden and the rules not modeled.
- **NBA,** from dogfooding:
  - timeout breaks;
  - the order of two plays in one read;
  - a timeout's onset during free throws;
  - win swings and play promotions, as NFL has;
  - Bovada's NBA coupon sometimes answers `{}`.
  - After a restart, records and standings wait for the day's season read, 13 pages, which takes about 2–3 minutes at night.
  - A team's foul count is approximate: the players' lines can't tell an offensive foul or a technical from another foul.
  - **Which player a line names:** players with a 0 plus-minus and no stats are often picked for the player-line panel. Review round 9 designed a selector (a contribution score first, then the plus-minus), in Next.
- **MLB's stat lines** (`5.2IP 7K`, `2-4 2HR 3RBI`) don't use NBA's half spaces yet. That's the user's call. NFL has no player stat lines.
- **Cloud:** `ConsistentRead` on board tokens before a private fleet, and CI deploys.
- **From the upstream review** (2026-11-25, worth porting, none urgent):
  - the batter's AVG and the pitcher's ERA on the quad;
  - a `--profile` flag for the data thread;
  - hzeller's newer driver pin, when the friend boards are set up;
  - an MLB play-text line, which needs a layout round.

  Upstream code itself isn't merged: Omni runs none of it, and `upstream/dev` drops `bdfparser`, which Omni's renderers use.

## Next (review rounds 9 and 10, 2026-11-28 and 2026-11-30)

Its first step, safety and policy identity, is done (#147–#149).

1. **The app on the Pi:**
   - target a Zero 2 W with the Adafruit Triple LED Matrix Bonnet (its panels need no panel type);
   - push one `SetImage` a frame;
   - run as a `systemd` service;
   - choose PWM bits for the dimmed brightness levels, against the refresh rate;
   - measure p50/p95/p99 data costs (render is measured: a quad frame takes about 3.7 ms at the median on a Zero 2 W, `HARDWARE.md`).
2. **The family service and device basics** (BACKLOG M5-007 and M5-001 to M5-004, M5-008), in the design reference's phases.
3. **The enclosure** (M5-005), once the panels arrive to measure. A quad of Waveshare P4 64x32 panels is 512×256 mm, so it prints in sections.
4. **NBA and NFL presentation:**
   - the player-line selector (contribution first, then plus-minus);
   - cue the foul count as an estimate.
5. **Leverage live:** policy 5 (the red-zone factor) drives the board only once its gates pass: the model's holdout
   and calibration, the Pi's timing budget, physical frame receipts, and the owner's acceptance.
6. **The new telemetry:** round 11's design.

## Milestones

| When | What | PRs |
|---|---|---|
| 2026-06 | Revived from upstream MLB-LED-Scoreboard v9.1.5; the typed domain, profiles, goldens and queue; the A0 spine and MLB's lifecycle cards | #1–#94 |
| 2026-11-01 | Live-card design round; market data (Polymarket US, Bovada) | — |
| 2026-11-15 | AWS market service; the NFL display and live runner; review round 4 | #96–#100 |
| 2026-11-16 | A1a, the tower's first slice: frames apart from decisions, `PollPlan`, play strip, card rotation; NBA research and probe | #101–#108 |
| 2026-11-17 | Round 5's gates C1–C4; NBA tiles; dogfood fixes D1–D4; round 7's policy v2 | #109–#113 |
| 2026-11-18 | H5, the data boundary; policy v2 and NFL on the shared board, opt-in; round 8 and its closeout | #114–#119 |
| 2026-11-19 | NBA: timeouts research, cards v6, the provider; NFL strip yardage | #120–#123 |
| 2026-11-25 | NFL Sunday dogfood fixes; NBA events and NBA on the shared board; clash, logos, no `i/N`, render caching, meter floor, MLB statuses, NFLMeta redaction | #124–#135 |
| 2026-11-28 | Forward-only marquees; one sink at a time; Pacers and Grizzlies tiles; the NBA batch (fouls and timeouts in the lanes, the period in words, observed runs, captions with stat lines); division labels | #136–#141 |
| 2026-11-29 | Design records; the ratified family-service policy and design; one app per board (backlog); round 9's safety batch: policy /3, NBA timeout inference, the frame path's rechecks, NBA records from released finals, finals across a gap | #142–#150 |
| 2026-11-30 | Round 9's setup follow-ups folded in; NFL dogfood visuals (penalty lines, the halftime pair, the timeout lane); NBA ±0; the model registry and the pinned NFL win probability | #151–#154 |
| 2026-12-07 | NBA stack names scroll; the NFL pregame card with nflverse records | #155–#156 |
| 2026-12-10 | NBA fouls across restarts; policy /4 (NFL primetime as a favorite); policy /5, the red-zone factor in shadow; policy defaults on, NFL's must-show line, the older-answer guard, whole log lines | #157–#160 |

## Environment

- **Remotes:** `origin` is `ajszoke/omni-scoreboard` (HTTPS). `upstream` is `MLB-LED-Scoreboard/mlb-led-scoreboard`. `legacy` is `ajszoke/omni-scoreboard-legacy`.
- **Dev:** uv with `.venv` (Python 3.12); the emulator runs headless (`docs/dev_setup.md`). The gates are in the `test` skill.
- **The reference board:** a Raspberry Pi 3 Model A+ driving four 64x32 panels through an Adafruit HAT (the PWM mod). It's `ssh omni-board`; details are in `CLAUDE.local.md`. It shows the shared app's frames.
