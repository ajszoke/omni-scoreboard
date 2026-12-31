# AGENTS.md — Omni Scoreboard

Read this first before changing code.

## Project intent

Omni Scoreboard is a friends-and-family LED sports scoreboard. It is not a full consumer SaaS/product company.

Prioritize reliability, local setup, typed code, fixture replay, and delightful small-display behavior over feature sprawl.

## Status & repository map

This file is the **single, agent-agnostic source of truth**. Tool-specific configs are thin
wrappers that defer here: `CLAUDE.md` (Claude Code) and `.cursor/rules/` (Cursor). Harness
config (permissions/skills) lives in `.claude/` but carries no project knowledge.

- **Current status:** `docs/agent_context/STATUS.md` (living — update when state changes).
- **Deep context:** `docs/agent_context/` — `ROADMAP.md`, `ARCHITECTURE_TYPED_DOMAIN.md`, `CLOCK_AND_SCHEDULING.md` (planned central clock/scheduler), `BOARD_POLICY.md` (which card the shared board shows, and when), `HARDWARE.md` (panels, Pi and adapter for family boards), `BACKLOG.yaml`, `SOURCES.md`.
- **Dated records:** `docs/design/` (how a look was designed) and `docs/research/` (provider research). They keep the reasoning; the current decisions are in `STATUS.md` and `SOURCES.md`.
- **Dev environment:** uv + project-local `.venv`; software emulator, no Pi needed — `docs/dev_setup.md`.
- **Code:** `main.py` (entry), `renderers/`, `data/`, local packages `bullpen/ standings/ news/`; `starter_code/` holds typed-domain sketches to grow into `omni/`; `cloud/` is the AWS market service (see its `README.md`).
- **Reference hardware:** a physical `quad_128x64` (2×2) board on the LAN; its SSH target is machine-local (`CLAUDE.local.md`, git-ignored). The shared app renders on the dev machine and pipes frames to the Pi's display process (`tools/board_frame_sink.py`). Use the `run-on-board` skill.

## Operating notes

- **Commit identity:** author as `ajszoke <aszoke1@gmail.com>`, set **repo-local** (not global). Push over **HTTPS + `gh`** — SSH may resolve to a different GitHub identity on some machines. Never force-push `main`.
- **Never commit:** secrets, `.env`, `config.json`, `emulator_config.json`, `.venv/`, build artifacts/caches.
- **Knowledge-base hygiene (keep it ingestion-optimal):** one concept per doc; keep this map lean (links, not prose dumps); prune docs for shipped/abandoned work; promote a thrice-repeated fact into a doc and a repeated procedure into a `.claude/skills/` skill; verify a referenced file/flag still exists before relying on it. Claude Code's machine-local auto-memory supplements but never overrides these committed docs.

## Supported displays

All significant UI work must consider these three profiles equally:

- `single_64x32`: 1x1 64x32 panel.
- `stack_64x64`: 2x1 vertical stack of two 64x32 panels, logical 64x64.
- `quad_128x64`: 2x2 matrix, logical 128x64.

A feature may compromise by profile, but the compromise must be explicit and tested.

## Repo posture

The revived repo should use `omni-scoreboard`, not `omni-scoreboard-v2` or similar.

The old fork should be preserved as `omni-scoreboard-legacy`. The new repo should be based on current upstream `MLB-LED-Scoreboard/mlb-led-scoreboard`, with old Omni work ported selectively.

Do not blindly merge the legacy fork into upstream. Use legacy code as reference/prototype material.

## Priorities

The bootstrap's first seven are done: a clean repo, the upstream emulator, the typed domain, display profiles,
fixture replay and goldens, MLB's P0/P1 fixes, and the delay/event/card queue. MLB, NFL and NBA run on the
shared board. What's next is in `docs/agent_context/STATUS.md`, under "Next". In broad order:

1. The friends-and-family path:
   - each board's data without the user's keys;
   - the app on the Pi itself;
   - a setup portal, a safe updater, a sleep schedule and physical button support;
   - an enclosure.
2. Then NHL and PGA, and NCAA later.

## Type policy

Do not introduce new raw stringly-typed league/team/event/card concepts.

Use typed enums and frozen/slotted dataclasses:

- `League`, not `"mlb"`.
- `BaseballTeam`, not `"COL"`.
- `BaseballGameEventType.HOME_RUN`, not `"home_run"`.
- `PanelProfile.SINGLE_64X32`, not `(64, 32)`.
- `DisplayTiming`, not loose `available_at`, `expires_at`, `min_seconds`, `max_seconds` primitives scattered across code.

Raw JSON may exist only in provider boundary modules and fixtures.

## Rendering policy

Renderers should consume typed `ScoreboardCard` payloads and a `PanelProfile`. They should not fetch data. They should not parse provider JSON. They should not own TV-delay semantics.

Every spacing/animation bug fixed should get a fixture or golden-image snapshot test.

## Data policy

Ratified 2026-11-28 (the design: `docs/design/family-service-2026-11.md`):

> Run shared provider polling, normalization and release in Omni's AWS account. Provider credentials stay server-side. Enforce per-source permissions, plan quotas, per-board league delays, bounded operational copies and redacted telemetry. The private rendering contract serves invited devices for transient display under the owner's interpretation. Confirm each provider's grant for that use and keep uncertain lanes disabled. A separate review is required for public display, commercial use or changes in retention and access. Development can use typed fixtures or separately authorized credentials.

- **Family lanes** (2026-11-28): family boards start with NFL and NBA.
  - MLB waits for MLBAM's written permission, since a shared cache changes the basis of each board asking for its own owner.
  - The Polymarket US meter and odds wait for Polymarket's written scope.
  - Bovada is excluded from central collection and family display.

Free/low-cost by default:

- MLB: upstream MLB StatsAPI integration.
- NFL: NFLMeta (chosen 2026-11-15; ESPN's terms bar automated access), behind a provider. The app defaults to Free; the user's board runs Builder (`--nflmeta-plan builder`, since 2026-11-22), which reads every live game's plays.
- NBA: BALLDONTLIE (chosen 2026-11-16), behind a provider. The app defaults to Free; the user's board runs ALL-STAR (`--balldontlie-plan all-star`, since 2026-11-18) for players' lines. Its terms bar sharing a key (§§5, 7(b)), so the key stays server-side and never goes onto any board, encrypted or not.
- NHL/PGA: not yet chosen; candidates in `docs/agent_context/SOURCES.md`.
- PGA probability/cut-line optional: DataGolf if worth the key/cost.
- MLB pregame odds: Bovada's public coupon, behind a provider; it sits behind a 10-minute CDN cache, so never use it for a live value. Its terms limit content to private personal use and bar storing it elsewhere without consent, so the cloud poller leaves it off by default.
- MLB in-game win probability: Polymarket US public market data first (MLB's own model ignores team strength), with the MLB feed as the fallback.
- Do not use Kalshi's API (its Developer Agreement limits use to a member's own trading) or polymarket.com's APIs from the US (its terms limit US residents to content features). Details: `docs/agent_context/SOURCES.md`.
- Commercial fallback only after free sources fail product needs.
- Each source's terms are typed in `omni/providers/rights.py`, with the user's ruling beside them: showing data on the family's own boards from a short-lived copy that expires is display, not redistribution (revisit before any commercial use). What to settle before any commercial use is listed in `docs/agent_context/SOURCES.md`, "Before any commercial use".
- NFLMeta's terms allow no standing copy, and the owner's rule (2026-12-13) counts any durable, ordered trail that could recover a game (score, clock, spot, down, play, timing or caption; in our words or theirs; by ids or ordinals) as one. So its recordings, the runner's run logs and the shared app's log (`--log-dir build/logs/shared`) are stamped with a 7-day delete-by (`RETENTION.json`), and the expiry sweep mines each into counts alone (no ids, times of day or scores; `build/telemetry/`), then deletes it (`tools/recordings_due.py --expire`; the NFL runner and the shared app sweep at start and exit, the shared app hourly too). No redacted log or other timeline is kept; `tools/redact_run_log.py --check` gates any bundle and fails closed. Every account's requests and rows are counted against its limits (`omni/app/quota.py`).

## Device policy

Ratified 2026-11-28. It replaces "local config and credentials" and "a board must keep working when the cloud is down":

> Omni is a cloud-backed scoreboard for an invited friends-and-family fleet. A local setup portal provisions Wi-Fi and supports recovery. The browser dashboard handles pairing, settings and maintenance. Wi-Fi credentials and device credentials stay on the device. The cloud stores desired settings and their bounded revision history. Boards render and schedule released data locally, enforce a local sleep and brightness schedule, and provide a physical control and signed `systemd` updates with rollback. During loss of service, show the prescribed last-safe and offline states. Support all three profiles.

Setup is QR-first and paperless: boards are assigned at an in-person handoff, and owners manage their own authorized browsers; a fresh passkey guards only the Danger Zone (Wi-Fi and networking, hardware admin, identity). Every board has a recessed RESET button, the proof of physical presence: a 3–6 s hold opens Wi-Fi repair, and a 10 s hold factory-resets it (`docs/design/family-service-2026-11.md`, settled 2026-11-30).

## Never do these without explicit human approval

- Delete or force-push legacy branches.
- Rewrite published history on `main`.
- Add paid data/API dependency as required default.
- Drop support for any of the three display profiles.
- Commit secrets, Wi-Fi credentials, or API keys.
- Deploy to production; enable a new source for family delivery; widen access or retention; or raise recurring spend above the approved budget ($20 a month of incremental AWS, alerts at $15 and $20, approved 2026-11-28).

The invite-only accounts and the AWS backend in `docs/design/family-service-2026-11.md` are permitted within its ratified scope (2026-11-28).
