# Board policy: which card the shared board shows, and when

**Version:** `omni-board-policy/4` = `/3` + primetime: a primetime NFL game ranks as a favorite (§3.2), from the
user's dogfooding on 2026-12-07. `/3` stays selectable (`--board-policy 3`), unchanged, for rollback. The rest of
this document is `/3`'s, which `/4` keeps. `/4` was amended 2026-12-10, the day it went live, to count every non-Sunday
game; no `/4` decision recorded before the change differs (the one NFL game it had decided, that Thursday night's, is
primetime under both), so it keeps its name, against the rule that changed arithmetic gets a new one.

**The preseason nerf and the postseason buff** (§3.2), settings since 2026-12-10, are user settings (§8), both on by
default, not policy constants, so `/3` and `/4` keep their names: the config line says how each is set
(`postseason_buff=on;preseason_nerf=on`). A config line without a key predates its setting: its run ranked a preseason
game as any other, and weighed a postseason game's stakes as the buff on does.

**Presentation within a turn, grandfathered (the owner's ruling, 2026-12-28, after review round 12).** Three changes
edited §6's presentation rows under `/4` with no new name: #167 (a newer play needs a start's runway to take a line's
place), #173 (the NFL quad's stat panels in the strip and its matchup rows) and #176 (NBA's stat lines and the
`|+/-|` duel). They stay under `/4` as a named exception: each changed what a card draws within its turn, under fixed
scheduling. The replays bear that out. #167 and #173 changed no replay fixture. #176 changed only the NBA replay's
`panel` lines (which panel a card draws), and #178 (NBA's score steps with its captions), the other change to touch
it, only its `skip` lines (which captions are set aside). Every `up`, `down`, `card`, `base`, `break`, `lease`,
`guest` and `final` line is the same, so no choice, length, lease or credit moved.

**What bumps the version, from now on.** Any changed rule that can change service or credit gets a new name. Once a
showing's length comes from what it draws (`/6`), that includes a new mandatory lane, a phrase template that changes
length, font metrics, precedence, a fallback that changes duration, visibility credit, and ranking, admission or
scheduling constants. A palette change with the same metrics, a longer name in the feed, or a speed some version
already names needs none. A correctness or rights repair applies to every selectable version, as a new
implementation revision (the versions line's `source` commit names it), and its PR records any replay baseline it
moves as historical drift; a new scheduling rule is never shipped as a repair. `/6`'s versions line pins the effective
inputs: the policy and its effective base, the config digest, the layout and metrics version, the profile, the speed,
the plan schema and the build.

**The versions ahead (the owner's ladder, 2026-12-28).** `/5`, the red-zone factor, stays in shadow (§3.6). `/6` is
full life over `/4`: a showing's time comes from what it draws, each phase at least 5 s and one full pass of its
longest lane, a showing at most 30 s. `/7` is the closing turn on `/6`'s timing, with its accepted contents and the
3-minute final rule. Then `/8` partial information, `/9` pregame and `/10` NFL big plays. `/11`, a shadow experiment
with the leverage weight `G` (§3.1) within nonfavorite opportunities, comes only if warranted.

**`omni-board-policy/3`:** v2's design with the 60–90% favorite floor (§3.4), adopted 2026-11-28.
- **Why a new name:** the floor rose from 30–70% to 60–90% on 2026-11-22 (#129), and the name stayed
  `omni-board-policy/2`, so a /2 trace can't say which floor made it. `/2` is retired: its traces still read
  back as a typed name (`omni/policy/names.py`), but no run decides under it. Every other constant is v2's.
- **Ratified by the user** 2026-11-17, from the design in review round 7. The favorite floor scales with
  leverage (§3.4); the rest is as designed.
- **Built** with NFL on the shared board (2026-11-17), on H5's types: `ARCHITECTURE_TYPED_DOMAIN.md`, "The
  board policy". The app decides with it under `--board-policy 3`; `--board-policy 2` is still accepted, is read
  as 3, and says so at startup and in the versions line. `--board-policy 4` (`/3` with primetime) is the default
  since 2026-12-10, the owner's rule; `--board-policy 1`, the scheduler's old bands (`omni/queue/scheduler.py`),
  stays selectable, and the NFL single-game runner keeps its own focus as the rollback.
- **In shadow:** `omni-board-policy/5`, `/4` plus the red-zone factor (§3.6): a layer over the board's own policy.
  It runs beside the board whenever the board runs `/3` or `/4` (since 2026-12-10; `--no-shadow` turns it off), for
  the trace alone, and no setting can choose it to drive the board.
- **Not yet built:**
  - **leverage models:** every league runs the labeled proxy (§3.1), so no action interrupt can qualify
    from leverage; only verified feats do (§4);
  - **records:** MLB's come from the pregame details, frozen at the start; NFL's are unknown (§10);
  - **break signals the feeds lack:** NFL TV timeouts, injury timeouts and reviews in progress; MLB
    equipment and umpire stoppages. A break that can't be detected is never lent.
- **NBA** is on the shared board (#128): its breaks (§5: TV timeouts at 165 s from the inferred onset, later and
  overtime ones at 60 s) and its odds, under the same proxy.
- **Readings settled after review round 8 (2026-11-18)**, built in the closeout: leases anchored at the pinned
  release less the age at detection, and a guest's grant checked again at its first frame (§5); a new
  independent interval supersedes a shorter lease (§5); a promotion names a card fixed for its event's revision,
  and a withdrawn offer never airs (§4); an unseen decisive event leads its final as a result summary (§4);
  stale games out of the targets (§3.2); final repeats and the non-base cap on confirmed time (§6); and the
  wake and output-loss contract (§6).
- Every constant here is a policy default. Changing one bumps the version; it isn't a user setting unless
  §8 says so.

**The user's intent, in brief:**
- A favorite gets a large share of the board while it's in action. That share shrinks when its game
  matters less, as in a blowout.
- Ranked favorites are a proportional factor, not an override.
- Big moments elsewhere cut in at most once a minute, and only when they matter enough. They prefer the
  favorite's micro-breaks, and wait up to 24 s for one.
- A close, late game gets about 2.5x a blowout's airtime.
- A national night NFL game gets about as much of the board as a favorite playing at the same time (`/4`, §3.2).

## 1. Inputs: released state only

- Every decision reads one atomic **released** generation: the delayed state, never a raw receipt. That
  covers:
  - contest, league and provider identity;
  - phase, state, revision and quality;
  - break evidence;
  - the model result;
  - schedule and stakes metadata;
  - the usable display window.
- A raw receipt may schedule fetches and embargoes. It never moves ranking, favorites, records, alerts or
  the "why" text early. Today's unreleased final must not leak through a record, a standings rank or a
  playoff implication.
- Each board keeps its own per-league viewer delay.
- Unknowns never become a tie, empty bases, zero timeouts or a final.

## 2. Leverage

**Leverage is the chance for the next outcome to change who wins.** It isn't what just happened, nor how
much this game matters to the season. Per league and model version:

```text
W(s)  = P(home win) (or named win equity where ties are possible)
A(s)  = E[ |W(next state) - W(s)| ]           expected absolute swing, home perspective
LI(s) = A(s) / mean A over the model's reference population
```

- **Signed** change cancels out, so it's not used.
- **A terminal state** has no leverage. Its decisive event keeps its released predecessor's LI.

**Models.** All are built offline, versioned, and validated before they gain permissions. None is trained
on-device or downloaded automatically. Each needs a model registry entry (below).

| League | Win-probability base | Leverage | Until it passes validation |
|---|---|---|---|
| MLB | an original WP table from Retrosheet transitions: fit 2023–24, hold out 2025; rule modes for the automatic runner and postseason extras | a WP/LI lookup table, about 0.45 MiB | `PROXY` |
| NFL | the pinned nflfastR non-spread WP, fastrmodels 2.1.0 `wp_model` (MIT), **built** (2026-11-30): compiled to a flat artifact and a pure-Python evaluator (`omni/models/`), in **shadow** with one grant, the touchdown reference's (§3.6; 2026-12-07) | a fitted `\|ΔWP\|` estimator on nflverse history (CC BY 4.0; **no FTN columns**, which are share-alike), not built yet. **Never trained on NFLMeta** (its terms bar it) | `PROXY`; no action interrupts from it |
| NBA | an original WP table fitted on the BALLDONTLIE sampled-state archive (its terms allow it) | a 24 s game-clock horizon, no possession (Free has none) | `PROXY`. No displayed WP; close-game snapshots only (§6; designed, not built) |
| NHL | later: a goal and manpower model | a 30 s horizon | n/a |

**The NFL win-probability model, as built** (`omni/models/nfl_wp.py`):
- **The artifact:** the upstream booster (65 trees, 1,871 nodes), unchanged and repacked by
  `tools/models/build_nfl_wp.py` into an 18,864-byte table, with a manifest that pins the upstream commit and
  hashes and carries the MIT notice, labeled Omni's conversion.
- **Parity:** its margins match native XGBoost's bit for bit. On nflverse's 2025 play-by-play it reproduces the
  stored `wp` to within one float32 step on all 34,273 complete regulation pass and run rows.
- **Its inputs:** nflfastR's 11, from a released state. Only a regular-season regulation scrimmage snap at a home
  site, in seasons 2025–26, with every input known. A first-half state also needs who receives the second half's
  kickoff. Anything else is `Unavailable` with a typed reason, never a stand-in.
- **The site** is a released venue fact: nflverse's schedule `location` (Home or Neutral) for the game matched by
  the records' typed identity, with the snapshot it came from. NFLMeta never says. A game either source calls
  neutral is out; one neither speaks for is unknown, and out too.
- **The second half's receiver** is the opening kickoff's, released with the state once the play feed has been read
  through. No feed reports the toss, so it's always a guess, and a guessed receiver marks the estimate reduced: no
  first-half estimate is complete today.
- **Its figure:** the home team's chance to win *given a winner*, never an unconditional win probability. A final
  is its result: 1 or 0, and 0.5 for a tie.
- **Not built yet:** next outcomes, drive outcomes, expected swing and LI are unavailable until their models exist.
  The touchdown reference branch is built, for `/5` (§3.6).

**The registry** (`omni/models/registry.py`):
- **An entry** is immutable and ships with the app. It holds identity, artifact pins, evidence, permission, and
  provenance and limits.
- **Before a model loads**, its rules, manifest, artifact digest and size, forest structure and pinned parity rows
  are checked. A failure is a typed refusal, and the board keeps the proxy.
- **Permission** is the lifecycle (candidate, shadow, approved, retired) plus explicit per-use grants: rotation,
  the touchdown reference, a competitive promotion, a viewer's display. A candidate or a retired model has none.
- **A reading's status** (`VALIDATED`, `REDUCED`, `PROXY`, `UNKNOWN`) says how complete its inputs were, not what
  it may do. Only a validated reading its own model granted the competitive-promotion use, approved for live
  decisions, can let an event cut into a favorite's action.
- **The versions line** names each model a run loaded, with its artifact digest and effective capability:
  `models NFL wp-fastr-2.1.0@f833d26ff10b [shadow:td-ref] manifest cd285638f9a4`. A model loads with the policy 5
  shadow, which a ranked board runs by default (`--no-shadow` turns it off), or with `--shadow-model`; only policy 5
  in shadow reads it. With neither, the line reads `models none`.

**Attribution:**
- Retrosheet's notice ships with the MLB asset and in About.
- The NFL model's MIT notice ships in its manifest.
- Tango's tables are a sanity reference only: his terms bar revenue.
- Every estimate carries its model and artifact digest, its rule table, its feature coverage (complete or
  reduced) and its model's capability.

**Validation gates:**
- calibration no worse than the simple baseline;
- expected-swing decile checks;
- held-out mean LI between 0.9 and 1.1;
- ranking stable under duplicate polls;
- no embargo leak;
- a measured Pi budget: MLB p99 < 1 ms, NFL p95 < 5 ms per slate update, NBA < 1 ms a game.

## 3. Allocation

### 3.1 The game's leverage weight `G`

```text
z = clamp((LI - 0.5) / 2.5, 0, 1)          # LI <= 0.5 -> 0, LI >= 3 -> 1
G = 0.75*z + 0.25*R                         # R: EWMA of z, 90 s half-life of active time
R_new = 2^(-dt/90)*R_old + (1 - 2^(-dt/90))*z_new
```

**`R` counts only fresh action time:**
- a single uncertain interval is capped at 30 s;
- `R` is frozen in confirmed breaks and on duplicate polls;
- it's reset from the current estimate after an outage.

**A reduced model** contributes at most `G = 0.2` (LI = 1), unless its missingness mode has passed
calibration.

**The proxy, while no model has passed.** It's labeled `PROXY` and is never called LI or WP:

```text
P = completed regulation fraction (<= 1),  r = remaining fraction,  d = |score difference|
C = 1 / (1 + (d/M)^2)
G_proxy = clamp(C * (0.30 + 0.70*P^2), 0, 1)
M_MLB = 1 + 2r      M_NFL = 3 + 11r      M_NBA = 3 + 15*sqrt(r)
```

- **MLB:** progress is completed scheduled outs, counting each half transition once. Extras set `r = 0`.
- **NFL:** 3,600 regulation seconds. **NBA:** 2,880.
- **Overtime:** `P = 1`, and the margin scale uses the remaining OT seconds over regulation.
- **The first half's last two minutes** (NFL and NBA; the user's rule, 2026-11-22) get the game's own late boost at the same score.
  - **How it's computed:** `G` is the higher of two readings, the half's own and the one with `P` and `r` read as if the same clock were in the fourth quarter.
  - **Why the higher:** a lead that would all but settle the game that late doesn't settle it at the half, so it never weighs less than it did.
  - **Where it starts and stops:** in the NFL it starts at the two-minute warning. The half's own 0:00, and the break after it, weigh as before.
- **Without score, time or progress:** `G = 0.2`, and nothing model-derived.

### 3.2 Favorites, rank and stakes

**The live pool:** fresh, released, unmuted games with a drawable card, each contest once.
- A favorite in a confirmed break leaves the pool while alternatives exist.
- A suspension or delay is a status card, not a weighted game.
- A stale favorite loses its boost at once. A stale game is out of the weighted targets entirely: it earns no
  base credit, wait or floor, and its dim last-safe card airs only as a fallback when nothing fresh is usable.

**Favorite rank.**
- **Defaults:** MLB `[ATL, COL]`, NFL `[CAR]`, NBA `[CHA]`.
- When two favorites meet, the better rank counts. A mute always wins.

```text
F = 1 + 3/rank   for a favorite in action  (rank 1: 4, rank 2: 2.5);  F = 1 otherwise (0.4 for a preseason matinee)
```

**Primetime (`/4` only).** The user asked on 2026-12-07 that a national night game get about as much of the board
as a favorite playing at the same time ("'favorite' vs 'primetime game' should get similar play"), always, not as a
setting. Under `/3`, Monday Night Football beside a Hornets game gets about 8% to the Hornets' 72%.
- **Primetime:** an NFL game whose scheduled kickoff, read in Eastern time (the league's own), is on any day but
  Sunday, whatever the hour, or on a Sunday at or after 6:00 PM (the user's rule, 2026-12-07, widened 2026-12-10 to
  every game off Sunday). So Thursday, Monday (a doubleheader's both), Saturday and Friday games count, Thanksgiving's
  and Christmas's afternoons among them, and on Sunday only the night game does: never Sunday's 1:00 and 4:05–4:25 PM
  windows, nor a Sunday-morning international game. The day and the hour are both read in Eastern time (a kickoff
  late on a Saturday night Eastern is Saturday's, though it's Sunday in UTC), and the start is an instant, so the
  reading follows daylight saving time; a start still to be set isn't primetime (`omni/domain/primetime.py`). Most
  preseason games are played off Sunday, so they count too, and then the preseason nerf (below; on by default,
  `--no-preseason-nerf` turns it off) drops each a tier, to a matinee.
- **The rule:** under `/4` a primetime game counts as a **second favorite** (`F = 2.5`), as if one of its teams
  were that favorite (`omni/policy/pool.py`, `primetime_rank`). It's a favorite in every respect: it shares the
  floor (§3.4), rests in a confirmed break, sets the favorites' moment for promotions (§4), and its own cards are
  a favorite's. When a team of its own ranks better, that rank counts, once; a tie counts as the team's. A mute
  always wins.
- **Why second, not first:** the floor splits between acting favorites by their blended shares (§3.3), so the
  NFL's short-season boost counts. A first favorite's `F = 4` would give the night game about 18 points more than
  a Hornets game at the same leverage (45% to 27%, §9); a second favorite's `F = 2.5` puts the two within about
  5 (39% to 33%). Leverage still decides between them, as it does between any two favorites.
- **The trace** says it: the base line's `F 2.50 primetime`, and the "why" sentence's `Eagles at Commanders:
  primetime`. The versions line names `omni-board-policy/4`, and the config line `policy=omni-board-policy/4`.
- **NFL only.** The NBA has no such window (most of its games tip at 7:00 PM Eastern or later) and BALLDONTLIE
  carries no national-TV flag, so no NBA game is primetime, nor any MLB game.

**Season stage: the preseason nerf and the postseason buff.** Two user settings (§8), both on by default, so neither
needs a flag: `--no-preseason-nerf` turns the nerf off, and `--no-postseason-buff` the buff. `/3` and `/4` honor both,
and so does `/5` in shadow, which reads the board's own settings. The config line always carries both, `on` or `off`
(`postseason_buff=on;preseason_nerf=on`). Both read the stage the schedule files a game under, and they live side by
side, with their constants, in `omni/policy/season_stage.py`.

*The preseason nerf.* The user's rule (2026-12-10): the nerf "downgrades each preseason game one full tier (pre-season
primetime = reg-season matinee)", on with no flag (`PolicySettings.preseason_nerf`).
- **The tiers,** top to bottom: (1) a first favorite, `F = 4`; (2) a second or lower favorite (`F = 1 + 3/rank`), or
  a primetime game under `/4` (`F = 2.5`); (3) a matinee, `F = 1`; (4) a preseason matinee, `F = 0.4`, which is
  `1/2.5`, the matinee-to-primetime ratio. The first two are favorites, in the floor; the last two aren't.
- **The rule:** a game in the preseason drops exactly one tier after its ranking is decided (the better of its teams'
  ranks and its primetime slot's).
  - A first favorite counts as a second (`F = 2.5`), still a favorite in every respect.
  - A second or lower favorite, or a primetime game, becomes a matinee (`F = 1`), a favorite in no respect: out of
    the floor, no rest in its breaks and no guests in them, no favorites' moment for promotions (§4), its cards not
    a favorite's own, and the "why" sentence doesn't call it one.
  - A matinee becomes a preseason matinee (`F = 0.4`). `/3` has no primetime tier, so its preseason night game is one.
  - A mute still wins. With the setting off, every game ranks and weighs as it did before.
- **The preseason** is the schedule's stage, `preseason` or `exhibition`: MLB's spring training (`S`) and its
  exhibitions (`E`) both count. A game whose stage is unknown isn't in the preseason.
- **Which sources mark it** (`SOURCES.md`): only MLB's StatsAPI. NFLMeta gives a game's week alone and BALLDONTLIE its
  `postseason` flag alone, so a preseason NFL or NBA game, if one is listed, reads as the regular season's and isn't
  nerfed. None of it has been seen live: spring training starts in late February, the NFL's and NBA's preseasons in
  August and October.
- **The trace** says when the nerf set a game's tier: the base line's `F 2.50 preseason`, `F 1.00 preseason` or
  `F 0.40 preseason`, and "preseason" in the "why" sentence (`Panthers: second favorite, preseason`, `Eagles at
  Commanders: preseason`). A nerfed first favorite resting in a break weighs 1 for its break, as any favorite does,
  unmarked.

*The postseason buff,* the nerf's twin (2026-12-10): the stakes' stage term `J` (below), as a setting
(`PolicySettings.postseason_buff`).
- **On,** the default, `J` is what it always was: 1 for a confirmed postseason game, 0.5 for an NBA Cup knockout,
  else 0.
- **Off,** `J = 0` for every game, so a postseason game or a Cup knockout weighs as a regular-season game would, and
  the "why" sentence doesn't give "postseason" as a reason.
- **The base weight's alone:** an interrupt's `I` keeps its own `0.35*J` (§4) either way.
- **The trace** has no note for it; the base line's `T` shows what it weighed (a postseason game at `Q = 0.5`:
  `T 1.150` on, `T 1.000` off).

**Matchup quality `Q`.**
- Each team's shrunk win fraction is `(W + 0.5*T + 4) / (games + 8)`, from complete, permitted records.
- `Q = clamp((mean of the pair - 0.25) / 0.50, 0, 1)`.
- **Unknown records:** `Q = 0.5` for rotation, but `Q = 0` for an interrupt.
- Records freeze at the game's start.

**Stakes:**
- **`J`:** 1 for a confirmed postseason game, 0.5 for an NBA Cup knockout, else 0: the postseason buff, so 0 for
  every game with it off.
- **`C_season`:** 1 only for a verified clinch or elimination game, else 0. Never inferred from a record,
  games back or the week.
- **`N`:** 1 only for verified US national TV, else 0. Today only MLB has it (`schedule?hydrate=broadcasts`).

```text
T = 1 + 0.20*(Q - 0.5) + 0.15*J + 0.15*C_season + 0.03*N      # 0.90 .. 1.43
b = (1 + 1.50*G) * T * F                                        # a game's base weight
```

v2 has no rivalry, comeback, market or story bonuses.

### 3.3 League and game shares

Season length gives a small boost to short seasons:
- `s_l = (162/N_l)^0.25`, with `N_l` = MLB 162, NBA 82, NFL 17;
- user league weight `u_l`: default 1, allowed 0.5–2.0.

```text
mass_l = u_l * s_l * sum(b in league l)
q_l    = 0.80 * mass_l / sum(mass) + 0.20 / L      # L = leagues with eligible games
q_g    = q_l * b_g / sum(b in l)                    # no within-league blend: 2.5:1 stays exact
```

### 3.4 The favorite floor: ratified with leverage scaling

When favorites are in action, their **combined** share has a floor that rises with the leverage of the most
important favorite game:

```text
floor_F = 0.60 + 0.30 * max(G of the acting favorites)        # 60% in a blowout .. 90% close and late
if Q_F = sum(q_g of acting favorites) < floor_F:
    favorite q'_g    = floor_F     * q_g / Q_F
    nonfavorite q'_g = (1-floor_F) * q_g / (1 - Q_F)
```

- Recompute `Q_l = sum(q'_g in l)` and `p_g = q'_g / Q_l`. Don't reapply the league blend.
- **No projection** is needed when every candidate is a favorite.
- **A favorite's confirmed break** suspends its membership in the floor.
- **On a full slate** (ATL plus 14 other games, or CAR plus 8 others), an acting favorite gets about 90% when
  its game is close and late, 70% when typical, and 60% in a blowout. The user raised the floor from 30–70% to
  60–90% on 2026-11-22, after watching a full NFL Sunday slate.
- **With few games on,** the multiplier usually gives it more than the floor anyway.
- The floor applies to eligible base airtime, not sleep, unavailable output or auxiliary cards.

### 3.5 Turns, debt and rescue

**Accounting** runs per league, then per game, on **confirmed** visible base airtime. A matching sink receipt
counts; a cue or a write doesn't.
- Each interval `dt` adds `Q_l*dt` to each eligible league's debt, and `p_g*dt` within the shown league.
- What was actually shown is subtracted.
- Nothing accrues during alerts, results, auxiliary cards, unavailable display, or source outages.

**Selection:**
- For a 12 s slot, pick the largest `debt + 12*target`: league first, then game.
- **Ties:** the longest eligible wait since service, then the stable typed ID. Debts are rounded to
  microseconds for comparison.
- Each debt is clamped to ±24 s, and every clamp is traced.
- A shortened turn credits only its actual time.
- The same game winning twice keeps its frame, with no flicker.

**Rescue.** An item is overdue when one of these holds:
- a league has `misses >= max(6, L, ceil(2/Q_l))`;
- a game has `misses >= max(n_l, ceil(2/p_g))`.

Then:
- The oldest overdue item (by eligible wait) goes first.
- Only completed full base turns while the item was eligible count as misses.
- A confirmed service resets the count; an unacknowledged cue doesn't.
- A confirmed break freezes debt and age, and clears the miss streak.
- A final, a mute, an expiry or a service loss retires an entry; returning from an outage starts it at zero.

**After a break, a favorite gets its weight back, not ownership.**
- A still-valid background live turn may finish its 12 s.
- A card admitted only because of the break yields after its minimum.
- A reserved base recovery finishes its full turn.
- Then selection runs again.
- A correction, a hard expiry, a mute or a device blank clears at once.

### 3.6 The red-zone factor (`omni-board-policy/5`): shadow; not selectable

**Status.** Built 2026-12-07 from review round 10's design; the factor's form was ratified by the user on 2026-12-01
(G105). It runs only in shadow, for the trace: under `--board-policy 4` or `3` a second director runs beside the board
by default (since 2026-12-10; `--no-shadow` turns it off, and `--shadow-policy 5` names it), over the board's own input,
with its own queue, ledger and simulated receipts (`omni/tower/shadow.py`), and its model, `wp-fastr-2.1.0`, loaded and
checked as the app starts. A model that fails its checks leaves it off, and the app starts without it and says why;
so does policy 1, which it can't layer over. No setting chooses it to drive the board, and nothing it decides reaches
the board, its credit or its requests.
- **It can't stop the board:** each paint hands it a step once the board's frame is drawn and handed to the display,
  on the very input the board's cue was decided from (`BoardCue.input`; each step carries that input's generation). On
  the running board it steps on a worker thread of its own that the paint never waits on: the step's inputs are
  immutable (the published input whole, the paint's reading, the interruptions since), at most 5 steps wait, and what
  it decided comes back a paint or more later, each line at its own instant. A shadow that raises, or that overruns (a
  step, timed whole, past its budget of 500 ms, its catch-up stopping partway once it is; or 5 steps already waiting
  when the next is handed over), is stopped for the rest of the run, and the board paints on; what a late step decided
  is discarded. Its comparison is unusable from that step's instant: the trace says so once (`shadow stopped`, an
  overrun in counts alone), as it does when the shadow's own lines can't be written (`shadow untraced`). It isn't
  restarted, nor are steps skipped: a fault that recurs on the same input would cost every frame, and a fresh or
  thinned shadow would have none or only part of the board's history to compare. A replay, which paints without a
  clock, steps it on its own thread after each frame, untimed.
- **A layer:** /5 is `/4` plus the red-zone factor: the factor over the board's own policy's weights
  (`DirectorPolicy.base`), primetime ranked exactly as `/4` ranks it (§3.2), the factor multiplying that weight.
- **Its base is the board's policy:** with `--board-policy 4` the shadow is `/4` plus the factor; on a board rolled
  back to `/3` it's `/3` plus the factor, so the shadow always differs from the board by the factor alone. A
  director refuses rules that are neither its settings' policy nor a layer over it. The versions line and the trace
  name the base. The candidate that may drive the board is `/4` plus the factor; a shadow over `/3` is a comparison.
- **Before it may drive the owner's board:** the model's holdout and calibration gates (§2), the Pi budget, physical
  receipts, and the owner's acceptance of the differences in confirmed cards. The fleet waits for the owner canary.

**The measure** (`omni/policy/red_zone.py`; the branch in `omni/models/touchdown.py`):

```text
S  = max(0, W_offense(reference touchdown) - W_offense(now))
RZ = 1 + min(0.40, 2 * S)
```

- **The reference touchdown** (`td-ref/1`): the team with the ball scores on this snap and makes the kick, and the
  other team has first-and-10 at its own 35, six game seconds later, with the timeouts both had before the snap.
  It's a typed hypothetical that names its anchor, never a released state.
- **Both figures** are the pinned model's (§2), from the original offense's view: the payoff *given* the touchdown,
  not its chance. The raw signed gain stays in the trace; the factor floors it at zero.

**Eligibility.** NFL's pipeline measures each newest released state (`RedZoneLens`); the director applies what only a
decision knows (`RedZoneGate`). The factor is 1, with a typed reason (`RedZoneMask`), unless the game has:
- a released, fresh, drawable next scrimmage snap in regular-season regulation, with known possession, a valid down
  and distance, and 1 to 20 yards to the goal (`in_red_zone` alone doesn't check the down or the interval);
- complete inputs in both states (a known site, counted timeouts, and in the first half a receiver no one guessed),
  and the model's `td-ref` grant;
- no set piece, interval, break, timeout or review: no open lease, and no released break evidence that later action
  hasn't closed;
- more than 30 s left in its quarter, and not Q4's last 2:00 with the scorer still behind after seven.

**No reset surprises.** A break, staleness, an outage or an interruption holds the factor at 1 until a newer released
state arrives (each game counts its released states). A lease running out doesn't bring it back.

**Allocation** (§3.2 to §3.4, with the factor):

```text
b0_g      = (1 + 1.50 G_g) * T_g * F_g
b_turn_g  = b0_g * RZ_g                          # within its league, in full
b_mass_g  = b0_g * (1 + 0.25 * (RZ_g - 1))       # in its league's mass, a quarter of the increment
mass_l    = u_l * s_l * sum(b_mass_g in l)
q_l       = 0.80 * mass_l / sum(mass) + 0.20 / L
q_g       = q_l * b_turn_g / sum(b_turn in l)
q'_g      = the favorite floor's projection (§3.4)
```

- **The cap** moves a league's mass by a tenth at most: about 1.9 points of its share before the floor. Two equal NFL
  games at 1.40 and 1.00 go from 50/50 to about 58/42 within the league.
- **A binding floor** can absorb some or all of the bump. A primetime game under `/4` is a favorite itself, so its
  bump moves share within the floor instead.
- **No promotion, reminder or interrupt** reads the factor.

**Traces.** The versions line carries `| shadow omni-board-policy/5 over omni-board-policy/4`, and each shadow line is
marked `shadow`, once named with its base; a `shadow stopped` or `shadow untraced` line ends its comparison. A /5 base
line adds its game's `RZ`, `b0`, `b_turn` and `b_mass`, and its league's target with every factor at 1. An `rz` line
writes each change in a game's factor: why it's 1 if it is, `W_now`, `W_reference`, the signed and clamped points, the
model, the branch and the release generation, both `b` values, and the game's and its league's shares with and without
the factor, before and after the floor.

**The evidence so far:**
- **The shadow packet** (`tools/red_zone_packet.py`; `tests/fixtures/replay/red-zone-packet.md`): /4 and /5 over
  it as shadows of one board, on the committed mixed days and eleven synthetic pathologies. Over /4 the guard holds:
  with a factor above 1 in the pool, the per-league target change after the floor is p95 1.72 points and at most
  1.75, and no game's longest wait grows by more than 12 s, an allowance pinned in seconds. 66 of 73 released
  red-zone moments qualify; the mixed days' NFL games have no season stage, so none of theirs do, and there the two
  policies turn alike to the second. Their Sunday afternoon games aren't primetime, so those runs are the same over
  /3.
- **What the verdict rests on:** the pathologies that exercise the bump are material, each over the base it's judged
  on: ten over /4, and the primetime night over /3 as well. The one whose snaps are all kept at 1 isn't, nor are the
  mixed days. Before anything is compared, each material slate must be in the packet over its base, with at least
  one qualified red-zone moment and a bump; one that isn't makes the verdict insufficient, so an empty or partial
  packet never reads as holding. The tool exits 0 when the packet holds, 1 when the guard fails over /4 and 2 when
  the evidence is insufficient, and says which. The packet can't certify the season stage or timeouts: its synthetic
  games carry what their scripts set, and the mixed days have no verified stage. A verified stage and current timeout
  counts stay a gate before /5 may drive a board.
- **A primetime night** (the owner's Monday, Thursday and Sunday nights): a primetime game, tied late with a
  red-zone drive each way, while CHA plays. Under /4 the two share the floor, so the bump moves 0.67 to 1.13 points
  of target from CHA to the primetime game, and the rest of the slate keeps its share; in confirmed turns the game
  gets one more of 75. Over /3, where CHA holds the floor alone, the bump takes 0.04 to 0.10 points from each other
  NBA game, and no game's airtime changes, but one game's longest wait grows by two turns (384 to 408 s), which the
  starvation check counts as a failure. That comparison isn't the candidate: /5 is /4 plus the factor.
- **The historical check** (`tools/models/red_zone_history.py`; `docs/research/red-zone-history-2026-12-07.md`):
  on held-out nflverse games (2025 weeks 15–18 and 2026 through week 13), the reference after-state against the
  actual restart of 725 conventional touchdowns in 226 games: bias −0.78 points, mean absolute difference 1.07; every
  material cohort by score and clock within ±1.2 points. It passes the round's ≤5-point and ±3-point limits.

## 4. Interrupts

A promoted event's value uses its **released predecessor's** leverage, never the terminal state's:

```text
I = B * (0.5 + 0.5*z_pre) * (0.65 + 0.35*Q + 0.35*J + 0.25*C_season)      # Q = 0 when records are unknown
```

| Event | `B` | Evidence required |
|---|---:|---|
| Confirmed perfect game | 3.5 | a complete outcome and a complete reach ledger; never inferred from partial stats |
| Confirmed no-hitter | 2.8 | a complete final with verified hit totals |
| A decisive late winner: an eligible walk-off, or a result-changing reversal | 1.2 | a typed event with a coherent predecessor and successor. NFL: Q4 ≤ 5:00 or OT. MLB: the 9th or extras |
| A win swing (the user's rule, 2026-11-22): a play that moved either side's win probability by 10 points or more, at any time. It takes `z_pre = 1`, because the swing is the evidence of what was at stake, and keeps its predecessor's leverage basis, so on NFL's proxy it waits for a break | 1.2 | the meter's readings around its answer: as of `METER_LAG` before the predecessor's arrival and before its own. One play per answer gets the swing: its first score, turnover or ruling, else its last play. A decisive late winner keeps its own class. NFL only, for now |
| Another major competitive event (a close-game HR, a late one-score turnover) | 0.8 | typed and coherent |
| Routine scoring, bookkeeping, an injury notice | 0 | the normal field, strip and status |

**Leverage evidence.**
- A `PROXY`, `REDUCED` or `UNKNOWN` predecessor can't qualify an event for an **action** interrupt.
- For break-only scoring, a coherent proxy predecessor uses `G_proxy` in place of `z_pre`.
- A verified rare feat uses `z_pre = 0`.

**The bars**, over all the healthy live favorites:

| Context | Required `I` |
|---|---:|
| Any favorite in action | **1.10** |
| None in action, one in a valid micro-break, the rest in breaks | **0.85** |
| All in ordinary breaks, or no live favorite | **0.35** |

One favorite's timeout doesn't lower the bar over another favorite's live drive.

**What the bars mean in the regular season:**
- **During favorite action:** only a feat (a perfect game 1.14, a no-hitter 1.16 at average `Q`) or a
  decisive late winner between two ~.630 teams clears the bar.
- **An average walk-off** scores 0.99 and waits for a micro-break.
- **A last-second NBA winner between the two worst teams** scores 0.78 and waits for a real break. On Free
  the board can only say "narrow final", never "buzzer beater".

**Cooldown:**
- **One promoted card per 60 s, board-wide**, counted from its confirmed start. It covers events, snapshots
  and reminders, the favorite's own included.
- Ordinary live turns, ordered finals and in-place strip updates don't spend it.
- An unshown cue doesn't consume it.
- It survives a config reload.

**Durations:**
- Promoted majors run 12 s (minimum 8); snapshots 8 s (minimum 6).
- Dedupe by contest, event and revision, and merge a scoring summary with its play.
- No alerts from a first baseline or outage catch-up.

**The 24 s hold.** One monotonic episode starts when the first usable outside event needs a better moment.
Its deadline is `first eligible + 24 s`, and later candidates don't extend it.
- **An ideal moment** is a verified break whose remaining lease fits the whole card plus a 6 s return
  margin, or open rotation with no live favorite.
- **An ideal card** is coherent, new, drawable on the profile, above the bar, compatible with the released
  story, outside the cooldown, and with no unresolved decisive predecessor.
- **Choosing:** the highest `I`, then the earliest expiry, then the oldest, then the typed ID. A better
  candidate can replace the choice.
- **At expiry:** an action-qualified candidate starts at the next legal boundary if its lifetime still fits.
  Below the action bar, it stays break-only until its own expiry, then goes to the results queue: a decisive
  event or confirmed feat that expires unseen becomes a result summary (its still with the final's score) that
  leads its own final in end order, spends no cooldown, and is fresh until the earlier of the final's expiry and
  5 minutes after the final became eligible; past that, the final airs plain and says its decisive play is gone.
- **An offer names its exact event:** a card fixed for that event's revision. A published view that no longer
  carries an offer withdraws it; a revision replaces it without a fresh clock; a story that has aired (promoted,
  in its own game's turn or as a result) is never promoted again. An unscored snapshot or reminder plays only in
  an ordinary break or open rotation.
- **The hold never forces a cut-in below the bar,** never overrides the cooldown, and never chains a
  second hold.

**Lifetimes.** A routine promoted event must start within 60 s of eligibility, a major within 120 s. Both
are gone by 120 s, so a 12 s major starts by +108 s. These are separate from the NFL strip's +90/+150 s
hard ends (`CLOCK_AND_SCHEDULING.md`).

## 5. Breaks and leases

**A typed `BreakObservation`** records:
- contest and kind;
- the onset, when credible;
- first receipt and release;
- its confidence, identity, explicit end and evidence revisions.

**What can open or end a lease:**
- Repeated rows, a completed ruling or an old substitution never open a new lease.
- Later released action revokes it.
- A frozen clock alone grants nothing.

**Leases are ceilings, not promises.** Each is anchored once on the delayed timeline, at its evidence's pinned
release: `ends = pinned release + ceiling − age at detection`, however late the decision that reads it.
- The age is the source's own `as_of − onset` plus a plausible transport; with the onset uncertain, one poll
  interval is subtracted and marked. A local provider hold (NFL's halftime) is aged on our own clock.
- Severe backfill gets no lease: more than half the ceiling gone at the decision. Stale or unsupported evidence
  is refused at once. Each refusal records the age and the guard.
- Only released action **after** the break began closes it.
- No stacking: a nested event of the same or lower precedence adds nothing; a new independent interval of
  higher precedence (a rain delay over a mound visit, an ordinary break over a micro one) supersedes the open
  lease from its own onset.
- A guest's grant names its exact leases and is checked again when its first frame is confirmed; one that no
  longer fits is discarded unseen (booked as an accidental display if its pixels were up).

**A guest needs its whole card plus a 6 s return margin** inside the remaining lease. Duplicates don't renew
a lease.
- When a provisional lease expires without resumption evidence, the favorite returns to weighted
  eligibility under the action bar. That's not a claim that play resumed.
- With two favorites, the shorter applicable opportunity limits a cut-in.

| League | Opportunity | Ceiling and use |
|---|---|---|
| MLB | inning break | `inningBreakLength` (120/145/175 s) − 15 s; **60 s** if unknown. Cancel on next-half action |
| MLB | mound visit; pitching change | **36 s, one turn.** The preferred hold moments. A change inside an inning break doesn't extend it |
| MLB | replay review in progress (`reviewDetails.inProgress`) | **48 s, up to two turns** |
| MLB | injury, equipment, umpire (active evidence only) | **30 s, one turn** |
| MLB | ABS challenge (~15 s), batter timeout, pinch hitter, pickoff, step-off, automatic runner, between pitches | none |
| MLB | rain or suspension | open rotation while the status stands |
| NFL | a positively identified TV timeout | **120 s.** No feed signal identifies one yet |
| NFL | an official timeout (reason unknown; captioned "OFFICIAL TIMEOUT") | **30 s, one turn** |
| NFL | team timeout | **30 s, one turn** |
| NFL | two-minute warning (explicit marker) | **90 s** |
| NFL | quarter break | **90 s** |
| NFL | halftime | the **13-minute polling quiet hold**, then up to 120 s of grace |
| NFL | injury timeout (active) | **30 s, one turn** |
| NFL | review in progress (no marker yet) | 36 s, one turn, once detectable. A ruling grants nothing |
| NFL | score → try → kickoff; a turnover; a snap gap | none |
| NBA | a one-team timeout decrement, coherent, that is the first or second of a regulation quarter whose order is known (the TV timeouts) | **165 s from inferred onset** (twelve 12 s turns after 15 s detection and the margin). Cancel when the clock runs again. Measured: play resumed 220 s after the clock stopped (median; p5 182 s, n 150) |
| NBA | a later decrement in the quarter, any decrement in a quarter whose order is unknown, or one in overtime | **60 s from inferred onset** (three 12 s turns after 15 s detection and the margin). Cancel when the clock runs again. Measured: 113 s from the decrement's receipt (median), with a tail that resumes inside 30 s |
| NBA | a quarter's order unknown: its first read past its full clock, a read in an outage's catch-up (a read taken while the game's card is stale), or a count down by two or more in play | its timeouts may have gone unseen, so none of its decrements is taken as the first or second |
| NBA | a decrement at a period's full clock (taken in the break) | none of its own: the break's ceiling holds |
| NBA | a drop the league's caps make: to 4 at Q4's full clock; to 2 at Q4's first stoppage at or under 3:00, once Q4 was watched from its start and two of its timeouts were seen | none: it isn't a timeout, and it doesn't count toward the quarter's order |
| NBA | a drop to 2 at or under Q4's 3:00 before then | none: it may be the cap or the quarter's second mandatory timeout, so it's told as nothing, and Q4's order is unknown from there |
| NBA | a coach's challenge | none of its own. It begins as a decrement and gets that ceiling; a won challenge's restored count arrives 1–2 minutes later, with play resuming soon after |
| NBA | END Q1, END Q3 | **135 s** local or unknown; **195 s** verified national (the rule is 150/210 s) |
| NBA | halftime | **840 s** (the rule is 900 s) |
| NBA | before OT | **135 s.** A `:00` reading alone never declares OT or final |
| NBA | free throws, fouls, injuries, endgame inbounds | none |
| NHL | later, provisional | team timeout 30 s; TV timeout 30 s until rules and traces support more; intermission 16 min; reviews 36 s; icing and goals none |

**Tuning** comes only from residual-time traces: onset → publication → receipt → release → resumption. Never
from a median of a few gaps.

## 6. Ordinary cards and the non-base cap

**Priority at each legal decision:**
1. device controls, corrections and hard expiry;
2. an owed full base recovery;
3. an overdue base rescue;
4. an eligible promoted alert;
5. an initial ordered result, when the context permits;
6. a due highlight or auxiliary card;
7. the ordinary weighted base.

Minimums are always protected.

**The non-base cap:** after **30 s** of consecutive non-base cards, admit no more. Finish the admitted one,
then reserve a full 12 s base turn. This is independent of the 60 s cooldown. The run counts confirmed non-base
airtime only while a live base is on hand (neutral circulation with no live game counts nothing); an owed
recovery survives an outage, and a short or failed one stays owed.

| Card | Behavior |
|---|---|
| Live base | 12 s (minimum 8). Weight applies during favorite action as well as breaks. Same-game updates refresh in place |
| NFL strip in rotation (quad) | the game's newest play line (the user's rule, 2026-11-22). It shows while it still describes the field and the score, up to 5 min after its release, and starts only with at least 4 s of the turn left. Once up, it holds to the turn's end. A newer play replaces it in place on the same terms as a start; with less than 4 s of the turn left, the line that's up stays beside the newer field and the newer play opens its game's next turn, so a moment's flash never spends a must-show (a ruling on the play that's up, which may have reversed it, leaves the field alone instead; the owner's report, 2026-12-13). It may show on every turn of its game. Otherwise the field only. A score or a turnover (`FootballEvent.must_show`; never a kickoff or a punt) holds the line until a confirmed frame has carried it, and a turn of its card after that, within its 5 min; newer lines wait behind it, oldest first. It gives way sooner once the game has moved past it, so a held line never contradicts the field beside it: a score once a newer score is released (its own try isn't one), a turnover once the ball has changed hands again (a punt, a kickoff after a score, another turnover). The line never goes back in game order: a play released after a newer one never shows. A line that goes unseen is logged by its label, with why (the owner's rules, 2026-12-10) |
| NFL strip, vacant (quad) | with no line up, the strip shows the game's panels, as NBA's bottom panel does. One rule picks them in every state: between plays (a timeout or the two-minute warning included, when no line is up), at the end of the 1st or 3rd quarter, at the half, at regulation's end, at an overtime period's end, and at the final. The order is what's next at a break a kickoff ends (the half, a tied regulation's end), then the line score, the team stats, the passers and the players in the latest plays, each only once the plays vouch for its numbers (the line score alone until the plays are read through). Each holds its card's whole turn (12 s live, 8 s on the final) from the first confirmed frame that carried it, then the next takes its place, picking up where it left off; a line takes the strip at once. The final keeps its score and its winner's treatment above, and turns to the next panel each time it comes back (the owner's ask, 2026-12-14). A play with a winner and a loser (an interception, a sack, a lost fumble, a touchdown pass) shows its two players every other 6 s of its line's time, after its words (the owner's ask, 2026-12-14). The stack and the single have no strip, so no panels or players |
| NFL strip, focused | the current field plus the newest compatible major. At most three waiting routines. No backlog on return. A first start by +60/+120 s, gone by +90/+150 s |
| NBA bottom panel (quad, stack) | the live card's 12 s turn in two 6 s halves (`omni/app/nba_panel.py`). A play's caption released through the delay takes the panel at a half boundary: alone, a whole turn, its players in its second half; two or more waiting run 6 s each. With none waiting, the rotation: the line score, the two teams' box scores (their first line, then their second: the fouls, free throws, offensive rebounds, steals and blocks), then one player a team, the duel (the minutes, then the stats ranked by their Game Score share, those that moved the plus-minus's way first), a whole turn each. The duel ranks each team's players still in the game by the size of the plus-minus, either way (a tie to the higher Game Score, then the more minutes): its first showing is each team's first, each later one the next rank while no player's plus-minus has changed, and a change on either team, a player leaving it, or going past five ranks or the longer roster, starts it over at the first. A player whose line shows six fouls leaves it until the final, never ahead of the foul-out caption that says so: once that caption has taken the panel or been dropped, or at once when none is on its way (a board that began watching after the foul), and only at the next showing, never mid-showing. A timeout's turns leave out the line score. Every break goes through one rule (`at_break`): the end of a quarter, the half, the end of regulation, an overtime's intermission and the final show no caption, and the rotation runs on as in play; a caption still waiting when play resumes goes up if its latest start (60 s after release, 120 s for a timeout, a ruling or a foul-out) hasn't passed. The final's card has its own rotation, from its line score (on the stack, each team's best player): an 8 s repeat shows the next panel, and a final left up cycles every 12 s. A timeout is no break: its captions show. The single has no bottom panel |
| Pregame | 8 s, from 90 min before the start. Due every 300/120/60/30 s across the ramps at 90–30/30–10/10–2/2–0 min. With live games, at most one per four base turns, in a break or open rotation. NFL's card carries that window itself (available 90 min before kickoff, expiring at kickoff, an 8 s turn that must fit before it), so the queue keeps to it in neutral rotation and under policy 1 too |
| Initial final | one 8 s turn, in confirmed end order. An unseen decisive predecessor goes first. While a favorite acts, unrelated finals wait for a break unless promoted |
| Final repeats | at most two 8 s repeats, at ≥5 and ≥15 min after its first physical start, each only if its whole turn ends by 30 min after confirmation; one path with or without a live base |
| NBA Free highlights | **Designed, not built:** NBA's policy view offers nothing yet. A close-game snapshot (≤3 pts in the last 2 min), a new tie or lead change there, or a confirmed OT. Breaks and open rotation only, at most one per 90 s and two a game, and within the cooldown |
| Reminders | an MLB no-hit or perfect bid after six completed innings: when new, then every 60 open seconds, three at most. An NFL late one-score red-zone drive: one. Never into favorite action |
| Delay or suspension | a fresh explicit status opens rotation; a favorite's at most once per 120 open seconds |
| No live base | pregame, results and statuses at neutral weight; else the clock and the next favorite start. A confirmed empty slate is offday, not offline |
| Embargo or startup | the amber "Syncing..." frame. No speculative score, model value or early final |
| Stale or offline | dim at 40%; a stale live card goes at 2 min; a source is offline at 10 min |
| Wake or output loss | presentation state and old leases are invalid. A complete fresh reading is required, with at most one labeled recap. A host gap (suspend, stall) voids pre-gap polls, held state, captions and offers, and distrusts the clock; an output loss stops accounting at the receiver's last word and keeps cooldowns and debt (`ARCHITECTURE_TYPED_DOMAIN.md`, "Output and interruptions") |

## 7. Panels

**All three profiles make the same selection and timing decisions.**
- `single_64x32` and `stack_64x64` keep their compact layouts and declared compromises. `quad_128x64` adds
  the strip.
- An alert's value never depends on whether its text fits. Use a compact equivalent, or reject it with a
  traced reason.
- No leverage number or debug reason is drawn on the LED by default.

## 8. Configuration and diagnostics

**User settings:**
- ordered favorites per league;
- league and team mutes;
- per-board and per-league delay;
- league weights (0.5–2.0);
- the turn length, within safe bounds;
- promotions on or off. Off keeps weighted live rotation;
- the preseason nerf and the postseason buff, each on (the default) or off (§3.2).

A policy feature the owner wants is on by default, with an opt-out flag (the owner's rule, 2026-12-10).

A team mute excludes the contest even when the other team is a favorite. Everything else in this document
is the versioned policy, except the presentation the preamble grandfathers under `/4`; the preamble also says what
bumps the version.

**Applying config** (designed in H5; there's no reload yet):
- **The safe boundary:** on the decision thread, after one refresh returns and before the next starts.
  Never during a paint.
- **One swap:** the new config is built and validated whole, then replaces the old as one value. A config
  that fails validation leaves the old one in force.
- **Carried over:** cooldowns, debt, the takeover total, break and halftime holds, on-air minimums, the
  poll plan's due times and the quota ledger. None restarts at the reload. A shorter delay never releases
  held state early: what's held keeps its release instant.
- **At once:** a mute or blank. The muted contest's cards leave at the next paint, and a blank shows at once.
- **The trace:** each run's trace opens with a `versions` line (policy, config schema and digest, rules,
  models, the shadow and its base when one runs, the code's commit, and any older setting read as today's) and a
  `config` line that renders the digested settings (`omni/app/versions.py`). Each is written once a run: nothing
  reloads config yet. An `ended` line closes the trace as the run ends (`omni/app/trace.py`): stopped or failed,
  then counts alone, the frames drawn and confirmed and the cards put up. A trace without one was cut off (a kill,
  a hard crash or a pulled plug), so what came after its last line is unknown.

**The trace writes** (`omni/app/trace.py`; the decision lines only under /3 and /4, and under /5 in shadow, none
under /1):
- the policy, config and model versions, once a run;
- the source's health (fresh, stale or offline, and why) on a refresh line, when it changes;
- `G` (with what it rests on), `F` (marked primetime or preseason when that set it), `T` and `Q`, on each base line;
- the target share, the league's and the share within it, and the actual share so far;
- debt and the league's, any rescue, and each debt clamped at its limit;
- a promoted card's `I` (its event and what that rests on) and its bar, with the bar's context;
- each lease opened, revoked, ended, lapsed or superseded; a promotion's hold and cooldown;
- refusals when they change, not each time they're weighed: a wait line when a candidate's reason or revision
  changes; a guest refused when its reason changes; a cap line as the non-base cap starts binding, and again after
  a base turn; and a lease refused, with its reason, the break's age and how that's known, and how much of its
  ceiling had gone. A duplicate's refusal isn't written.

**Not yet emitted**, and not promised:
- a reload marker, or why a new config failed validation: there's no reload;
- the source answer's revision, or the break evidence's confidence (explicit or inferred). A wait line names its
  candidate's revision, and the versions line the code's commit, not the source's;
- every option weighed: an option not chosen, a repeated wait or guest refusal, and a ladder refusal other than the
  cap leave no line.

**The "why this card" sentence:** the last field of each base, card and promotion line (`why: ...`), such as
"Rockies: second favorite, close late game; Braves in inning break". It never reveals an embargoed candidate.

## 9. Reference numbers for acceptance

These are allocation targets, all games healthy with settled `G`, from the policy arithmetic. Production
acceptance runs them through real adapters, released generations and sink receipts on all three profiles.

| Scenario | Targets |
|---|---|
| Two same-league non-favorites, `G` = 1 vs 0 | 71.43% / 28.57%: **2.5:1** |
| ATL and COL both acting, equal `G` = .4, no other game | 61.54% / 38.46% |
| COL close and late, ATL blowout | COL 60.98% / ATL 39.02%: leverage can beat rank |
| CAR and ATL only, equal | CAR 60.98% / ATL 39.02% (NFL's short season) |
| MNF + 8 NBA, no favorite, `G` = .4 | NFL 22.50% |
| 1 NFL + 15 MLB, no favorite | NFL 18.39% |
| 4 high-leverage NBA, one postseason | 27.71% for the postseason game, 24.10% for each other |
| CHA high leverage + 2 high-leverage others | CHA **90.00%** (the floor binds), others 5.00% each |
| CHA blowout + 2 high-leverage others | CHA **60.00%** (the floor binds; 44.44% before it), others 20.00% each |
| CHA blowout + 1 high-leverage other | CHA 61.54%, the other 38.46% (the floor doesn't bind) |
| ATL + 14 high-leverage MLB: ATL blowout / ATL close | ATL **60.00%** / **90.00%** |
| September Sunday (9 NFL, 10 MLB, `G` = .4): both favorites acting | CAR 44.21%, ATL 27.79% (72% combined); NFL 60.61% |
| The same, only CAR acting / only ATL acting | CAR 72.00% / ATL 72.00% |
| CHA + MNF + 6 NBA (`G` = .4), `/3` | CHA 72.00%, MNF 8.35%, others 3.27% each |
| The same, `/4` (MNF a second favorite) | CHA 33.39%, MNF **38.61%** (72% combined), others 4.67% each |
| The same, MNF as a first favorite (not chosen) | CHA 27.2%, MNF 44.8%, others 4.67% each |
| CHA + MNF alone, `/4` | CHA 51.53% / MNF 48.47% |
| ATL + SNF + 9 MLB (`G` = .4), `/4` | ATL 29.92%, SNF 42.08%, others 3.11% each (`/3`: SNF 7.27%) |

**Primetime through the board** (`tests/test_policy_primetime.py`): an hour of a Monday-shaped night, CHA's second
half against MNF's first and six other NBA games, each game's confirmed airtime.

| Leverage | `/3`: CHA / MNF / others | `/4`: CHA / MNF / others |
|---|---|---|
| Every game at `G` = .4 | 72.0% / 8.3% / 3.0–3.3% | 33.3% / 38.7% / 4.7% |
| CHA close and late (.45 to .85), MNF early (.30 to .45), others .10 to .70 | 79.3% / 6.3% / 1.7–3.3% | 40.7% / 38.7% / 2.7–4.3% |

**Interrupt values:**
- the NBA example: 0.78;
- a confirmed perfect game in a blowout: 1.1375;
- a no-hitter at average `Q`: 1.155.

**Interrupt timing:**
- **A mound visit releasing at t = 18** takes an action-qualified cut-in at 18–30.
- **With no break,** an `I` = 1.2 event starts at 24–36; `I` = 0.78 never starts in action.
- **Four promoted events in open rotation,** eligible at 0 with a hard end at 120: promotions at 0–12 and
  60–72 only.

**Breaks:**
- **A generic official timeout** gets one 12 s guest.
- **A positively identified TV timeout** (with 10 s detection) gets eight 12 s guests, 0–96.
- **MLB inning breaks** of 120/145/175 s give 96/120/144 s of guest airtime at zero detection age.
- **An NBA decrement** gives twelve turns at most when it is a quarter's first or second, and three otherwise.

## 10. Deferred

- season and playoff simulation (standings leverage beyond `C_season`);
- NFL and NBA national-TV signals (`N`). `/4`'s NFL primetime (§3.2) is read from the kickoff, not a TV signal;
  the NBA has neither, so it has no primetime;
- rivalry and comeback bonuses;
- displayed NBA WP;
- NHL and PGA models.

**Records sources:**
- **NFL:** the NFLMeta standings endpoint (to be probed), or nflverse results. **Never a season archive built
  from NFLMeta finals:** its terms bar systematic accumulation.
- **NBA:** a ledger of permitted finals.
