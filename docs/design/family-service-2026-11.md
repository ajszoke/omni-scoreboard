# The family-board service: design reference (November 2026)

_This record comes from external review round 9 (2026-11-28), its follow-up on setup and claim (2026-11-29), and the
owner's decisions on both. The owner ratified the policy wording in `AGENTS.md` on 2026-11-28. This is the plan of
record._

## The decision: central feeds, local display policy

- **One AWS collector** in the Omni account (Ohio) runs the feeds.
  - It holds the provider keys and polls each source once per account.
  - It normalizes, joins and derives events, and admits every physical HTTP request against its plan's quota.
  - It keeps only a **10-minute in-memory ring**, with no feed database.
  - It decides what can leave AWS, and when: after each board's own league delay.
- **Each board** runs the director, rotation, favorites, the board's own acknowledged credit, deadlines, brightness and
  sleep, and renders locally. It decides what to put on the panel now. This keeps one board's schedule and its real
  swap timing in one place.
- **No provider key on any board.** An encrypted key on a Pi someone else owns is still the owner's key used from their
  device. BALLDONTLIE's terms (§§5, 7(b)) bar credential sharing, and root on the Pi can recover any key the board must
  decrypt to call the API. The server makes the provider call.
- **The owner's board** uses the same path, once each source lane is approved. The standalone mode stays for
  development, diagnosis and canaries.

## Delivery and delay

- **Boards pull typed, released-only updates:** every 10 s during live windows, every 60 s when awake and quiet, every
  5 min while asleep, with jitter. A conditional read that finds nothing new is cheap. Push or long-poll waits until
  measurements justify it.
- **Per-league delay is 0–180 s per board,** 45 s by default.
  - A delay is checked on the server.
  - Raising one blocks delivery until the safer boundary passes.
  - Lowering one applies only going forward, and never releases held work early.
- **Nothing that could reveal a result** leaves before its cohort releases: scores, results, records, standings,
  highlights or odds.
- **Retention:** the ring is RAM only. Responses are `Cache-Control: private, no-store`. Provider wording never reaches
  logs, backups or telemetry.
- **When the service is lost:**
  - Freshness lasts 30 s.
  - After that, the last-safe fields dim (to at most 40% of the scheduled brightness) and show a stale label.
  - A local clock and the service status follow.
  - After ten minutes with no contact, the board shows OFFLINE.
  - Sleep and manual off always win.

## Source lanes for family boards (2026-11-28)

| Source | Family lane |
|---|---|
| NFLMeta Builder | yes: the collector is the only caller, and only Omni's display data leaves it |
| BALLDONTLIE ALL-STAR | yes: the collector owns the key |
| MLB StatsAPI | waits for MLBAM's written permission |
| Polymarket US (meter, odds) | off until Polymarket confirms the scope in writing (§§19, 22) |
| Bovada | excluded from central collection and family display |

Each source gets a launch flag and a dated rights manifest: who may read it, where it may show, its copy classes and
its expiry. These are applied at ingress, at the rendering egress, in diagnostics and on deletion.

## Hosting and identity

- **NearlyFreeSpeech** keeps the domain and DNS.
  - It serves the static dashboard at `https://andyszoke.com/omni-scoreboard/`, with short aliases `/O` and `/o`.
  - `omni-api.andyszoke.com` is a CNAME to a regional API Gateway custom domain, with an ACM certificate.
  - `omni-feed.andyszoke.com` points at the collector.
- **Sign-in:** invite-only Cognito Essentials, with an email one-time code. An opaque server session sits in a
  `__Host-` cookie, with CSRF protection and exact-origin CORS.
- **Board identity:**
  - A per-device key is made at imaging. No fleet-wide secret is ever in the image.
  - Signing a fresh nonce mints a scoped 24-hour session. Only its digest is stored.
  - Revocation is checked on every data decision.
- **Roles:** one primary owner per board at first, with roles modeled for a household manager later.

## Setup and claim: QR-first, assigned at handoff, authorized browsers (2026-11-29)

> **The owner's pivot, later on 2026-11-29:**
> - **A RESET button.** Every board ships with a hard RESET button. Holding it for 10 s factory-resets the board, with
>   the settings restored on request, searches for updates, and does basic self-recovery.
> - **No paper.** No printed setup card if it can be avoided: scan a QR, a quick walkthrough, and the board comes to
>   life.
> - **The Danger Zone.** The lighter tier covers everything outside it (see "Authorized devices").
>
> The button's behavior and the paper-free Wi-Fi handoff are out for a second review follow-up. Until it returns, the
> card, the recovery secret and the 45-second cold-boot window below are **superseded and not to be built**.

**Bench and handoff:**
- **Registered at the bench:** each board gets a random board ID, a printed label, a per-installation public key and a
  generation. It's preassigned to the recipient's invite-only account (its immutable Cognito `sub`).
- **The setup card:** each board ships with a **private printed card** holding its setup-AP password (12 random
  characters), an optional Wi-Fi-join QR, and a separate local recovery secret.
- **At delivery,** the owner marks the assignment *ready* (it expires after 7 days) and hands over the card. Boards
  are invite-only and delivered in person, so the first claimant is taken as genuine.

**First boot to live, with no button:**
1. Power-on opens a **10-minute WPA2 setup AP** and shows the public guide QR, `HTTPS://ANDYSZOKE.COM/O`. That's a
   version-1 code, 29×29 px with its quiet zone, so it fits the single's 32 rows.
2. The phone joins the AP from the card (typed, or with the card's Wi-Fi QR). The panel then shows the local portal QR,
   `http://10.42.0.1`.
3. The household Wi-Fi password goes only to the Pi, and never to the cloud, logs or URLs.
4. The Pi tries the network with the AP down. A failure reopens a bounded AP. If Wi-Fi works but AWS doesn't, the
   board shows `WI-FI OK / SERVICE WAIT`.
5. The recipient signs in (an email code), sees their assigned board, and creates a passkey on that browser. One
   transaction then commits the claim: the Pi's live key proof, the recipient, the unused handoff grant, and that
   browser and passkey. No code, no tap.
6. Settings sync, then live after a safe first frame.

**Authorized devices:**
- **What one is:** an approved **browser profile** (an opaque `__Host-` grant cookie) plus a user-verified **passkey**.
  A web app can't see a MAC address, and phones rotate theirs.
- **An approved browser alone** (no passkey prompt) may change anything observable (owner's decision, 2026-11-29):
  - favorites, leagues and ranking;
  - mutes and weights;
  - per-league delays;
  - brightness and its schedule, and sleep;
  - scroll speed, period style and other display options.
- **The Danger Zone** needs a fresh passkey assertion, bound to that exact action and payload. It's shown as a
  red-bordered section, as on GitHub. It covers:
  - Wi-Fi and networking;
  - admin actions that touch the hardware: restart, reboot, update, rollback, factory reset, panel topology;
  - linking, removing or transferring a board;
  - adding or revoking browsers and passkeys;
  - account and identity, and data export or deletion.

  The final list comes with the second follow-up.
- **Viewing** needs only the signed-in account.
- **Owners add and remove browsers themselves.** A new browser is approved from an already-approved one.
- **When every browser is lost:** a fresh email code, then an **8-character code shown on a linked board** (valid
  2 minutes, 5 tries). Failing that, the owner recovers it in person. Email alone never restores write access.

**Recovery without a button:**
- **Prepare to move:** after 2 minutes of failing Wi-Fi, the board opens a 10-minute recovery AP. Using it needs the
  card's secret, and it changes only the Wi-Fi profile.
- **Cold boot:** a protected 45-second AP window before joining saved Wi-Fi.
- **Factory reset** (from an approved browser) keeps the owner lock.
- **Transfer** needs a confirmed wipe or a reimage, then a new handoff.

These hold throughout:
- A QR is drawn as dark modules on a lit field, with four quiet modules on each side.
- The public QR carries no board ID or secret.
- The Wi-Fi-join QR (version 3, 37 px) doesn't fit 32 rows, so it lives on the card.

## Onboarding and the dashboard

- **The steps:**
  1. Connect the board.
  2. Claim it.
  3. Time zone (suggested from the browser), plus an optional coarse location: a city, or a cell of about 0.5°
     rounded on the phone, never exact GPS.
  4. Leagues and ranked favorites.
  5. Common settings: brightness and its night step, sleep, per-league delay, alerts.
  6. A pointer to the advanced settings.
  7. Live, once the board acknowledges the settings revision and its first safe frame.
- **Dashboard v1:**
  - a list of the owner's boards, with each one's health, version and mode;
  - restart, reboot, update or roll back (signed releases only);
  - brightness and sleep overrides, and unpair or transfer;
  - destructive actions confirm first, and commands expire.

  Later: card history, upcoming games, and tuning the policy's curves.
- **Settings:**
  - Desired settings are the cloud's truth, and applied settings the board's.
  - Each change is a transactional revision. At most 30 are kept, for up to 90 days.
  - A restore is a new revision.
  - An offline edit waits for the board; nothing merges last-writer-wins.
- **Brightness:**
  - up to eight fixed time steps in the board's time zone (the owner's: 100%, then 40% from 16:10);
  - sunrise and sunset from the coarse location, later;
  - applied at run time by the display process, without a restart.
  - Sleep and manual off outrank the schedule.
- **Telemetry:**
  - Operational health is always on.
  - Analytics are optional and **off by default**: setup steps, settings choices bucketed, reliability counts. Events
    are kept 30 days and coarse aggregates 90 days, under a pseudonymous key.
  - Never collected: SSIDs, passwords, exact location, IP history, provider data or card content.

## Updates and security

- **Updates:**
  - The release manifest is signed with an offline root key.
  - Images are staged A/B and verified before they're used.
  - A watchdog confirms boot and render before the update commits.
  - Rollback goes only to a signed known-good release.
- **The board:** its client runs unprivileged, with a narrow display broker. There's no inbound SSH by default, and
  only outbound HTTPS.
- **Operations:** MFA on the AWS operator, budget alerts, rate and egress ceilings, and verified lifecycle deletes.

## Cost (approved 2026-11-28)

- **AWS:** about $12–15 a month at 10 boards and $13–18 at 50. The collector is a `t4g.micro` (about $11.38 with
  its disk and IPv4), and the control API, DynamoDB, S3 and CloudWatch add a little.
- **The envelope** is **$20 a month** incremental, with alerts at $15 and $20. A larger host needs a new approval.
- **The data plans** are separate: NFLMeta Builder and BALLDONTLIE ALL-STAR, $21.99 together.
- **The provider quota** is the tighter limit. It scales with games, not boards, so favorites that overlap are
  coalesced and fast lanes are capped.

## Phases

| Phase | Gate |
|---|---|
| 0. Prototype | A native Zero 2 W with the bonnet and panels on all three profiles: render-to-swap p50/p95/p99, RAM, thermals, wake and reboot |
| 1. Private data plane | A recorded multi-league replay across two boards with conflicting delays, epochs, corrections, a rollover and a server restart, with no spoilers |
| 2. Claim and controls | The local portal, the claim, settings revisions, commands, runtime brightness, sleep. Physical QR scans on iOS and Android on every profile |
| 3. One owner board and one friend | The signed updater and rollback, proof of deletion, revocation, outage states, real costs and peak quota, a week's soak |
| 4. Tens of boards | After the documented acceptance and a sample of rates and costs |

Production deploys, new family sources, wider access or retention, and spend above the envelope each need the owner's
approval (`AGENTS.md`).
