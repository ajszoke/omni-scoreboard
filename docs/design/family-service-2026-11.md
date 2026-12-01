# The family-board service: design reference (November 2026)

_This record comes from external review round 9 (2026-11-28), its follow-up on setup and claim (2026-11-29), its
second follow-up on the RESET button, paperless setup and the Danger Zone (2026-11-30), and the owner's decisions on
all three. The owner ratified the policy wording in `AGENTS.md` on 2026-11-28. This is the plan of record._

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

## Setup and claim: assigned at handoff, paperless, a RESET button (2026-11-29; settled 2026-11-30)

The first follow-up (2026-11-29) set the foundation: assignment at an in-person handoff, the first claim with a passkey,
owner-managed browsers, and a recovery code shown on a linked board. The project's owner then pivoted the same day:
- **A RESET button** ships with every board. A 10 s hold factory-resets the board, with the settings restored on
  request, searches for updates, and does basic self-recovery.
- **No paper:** scan a QR, a quick walkthrough, then watch the board spring to life.
- **A passkey only for the Danger Zone:** Wi-Fi and networking, hardware admin, and identity.

The second follow-up (2026-11-30) settled the details of all three. There's no printed card, no card recovery secret
and no cold-boot AP window. The button is the proof of physical presence.

### Bench and handoff

- **Registered at the bench:** each board gets a random board ID, a label, a per-installation public key and a
  generation. It's preassigned to the recipient's invite-only account (its immutable Cognito `sub`). Before handoff it
  may connect as a bootstrap device, with no family feed or settings rights.
- **At delivery,** the operator marks the assignment *ready* (it expires after 7 days). Boards are invite-only and
  delivered in person, so the first claimant is taken as genuine.

### Paperless setup

**The setup AP:**
- A fresh or reset board opens a **10-minute WPA2 setup AP** on its own. A linked board opens one only from the
  button's Wi-Fi repair gesture. A power cycle alone never opens one on an enrolled board.
- Each AP window gets a fresh random SSID suffix (6 Crockford characters, `OMNI-XXXXXX`) and passphrase (12 Crockford
  characters). A fresh SSID keeps a phone from silently reusing an earlier window's password.
- The credentials show only on the physical panel and last only for the window; a retry within it reuses them. The AP
  closes on success, expiry or cancel, and the credentials are cleared. They and their QR stay out of remote previews,
  logs and recordings.
- Showing them on the panel is accepted at this scale: boards are delivered in person, the panel is inside the home,
  and the window is short.

**What each profile shows.** A QR is drawn as dark modules on a lit field, with four quiet modules on each side and
integer pixels. Sizes include the quiet zone.

| Step | Single 64×32 | Stack 64×64 | Quad 128×64 |
|---|---|---|---|
| First frame | The guide QR, `HTTPS://ANDYSZOKE.COM/O` (23 alphanumeric characters, v1-L, 29×29 at (0,1)). Beside it, five rows of 4×6 text: `JOIN`, `OMNI-`, the suffix, and the password split 6+6. A short press shows the credentials and the local address full width. | The Wi-Fi join QR, `WIFI:T:WPA;S:OMNI-<6>;P:<12>;;` (41 bytes, v3-M, 37×37 at (13,0)), with `SCAN TO JOIN`, the SSID and the password below it in 4×6 text. | The same Wi-Fi QR at (4,13), with the instructions and credentials in the right lane. |
| Phone joined the AP | The local QR, `http://10.42.0.1` (16 bytes, v1-L, 29×29), with `OPEN / SETUP`. | The local QR at 2× (58×58), with `10.42.0.1` below. | The local QR at 2×, with the full URL and the manual steps beside it. |
| The Pi tries the network | `JOINING`, or `WIFI ERR` and back to the first frame while the window lasts. | The same, with a brief next step. | The same, with longer recovery text. |
| Ready for the web | The guide QR and `WEB / SIGN IN`. | The guide QR at 2× (58×58) and `SIGN IN`. | The guide QR at 2× and `RETURN TO PHONE · SIGN IN`. |
| Window expired | `SETUP END / HOLD 3s`: the Wi-Fi gesture opens a fresh window. | The same, with the next action. | The same, with the next action. |

- **The single can't show the Wi-Fi QR.** Version 3 needs 37 rows with its quiet zone. A compact payload (a
  5-character SSID and an 8-character password, 31 bytes) reaches v2-L, which is still 33×33. Trimming the quiet zone
  to three modules (31×31) decodes in software but is outside the spec and unproven on an LED field. So the single
  keeps the guide QR, the 12-character password and a manual join.
  ([DENSO version and capacity table](https://www.qrcode.com/en/about/versionPage/versionPage1_10.html))
- **The phone sequence:**
  1. Join the setup AP from the camera's prompt (stack and quad) or the phone's Wi-Fi settings (single, reading the
     panel).
  2. If the phone opens a local sign-in sheet, use it. Otherwise stay on the no-internet network and scan the local QR
     or type `http://10.42.0.1`.
  3. The local page lists networks (plus **Other network**), takes the household password, offers a retry, and says
     the temporary network will close. It asks for no account or cloud secret.
  4. After **Connect**, the phone goes back to home Wi-Fi or cellular and its usual browser. If a captive sheet closed,
     scan the guide QR the panel shows once the Pi joins, or type `andyszoke.com/o`.
  - The stack and quad take two scans on the happy path: the Wi-Fi QR, then the guide QR. The single reuses the guide
    page it opened first. A phone with no internet at the start still gets through on the panel's text and the local
    QR, and the claim waits for connectivity.
  - Android's Wi-Fi Easy Connect (DPP) and Web Bluetooth don't work on iOS, so they add no required step.
- **The household Wi-Fi password** goes from the local form straight to the board's restricted network store. It never
  goes to the dashboard, AWS, logs, URLs, backups or support data.
- **The local portal** is bound to the AP, with client isolation, a Host check and a session nonce, and no WAN
  forwarding. Its assets are local, its form and responses aren't cached, and there's no HTTPS interception and no
  certificate warning. It does no account authentication, and has no erase or ownership authority.
- **Failures:**
  - A wrong password or a failed DHCP reopens the active AP with a retry state. The prior station profile stays until
    a replacement works.
  - Wi-Fi without the service shows `WI-FI OK / SERVICE WAIT` and retries AWS.
  - A cloud outage alone never opens an AP.

**The claim:** the recipient signs in (an email code), sees their assigned board and its label, and creates a passkey
on that browser. One transaction then commits the claim: the Pi's live key proof, the recipient, the unused handoff
grant, and that browser and passkey. No code, no tap. Settings sync, then live after a safe first frame.

### The RESET button

One recessed, normally open momentary switch on the enclosure, labeled **RESET / HOLD 10s**.

| Stable press | Result | Single | Stack | Quad |
|---|---|---|---|---|
| Released before 1 s | Status for 8 s. In setup, the manual instructions for a moment, or the QR again. Asleep, a brief status view, then back to sleep or off. | `STATUS` or `SETUP HELP` | Status, connection and the next step | The same, larger |
| Released at 1–3 s | Cancel. While it's held, the panel shows the holds on offer. | `WIFI 3s` / `RESET 10s` | `HOLD 3s FOR WI-FI` / `10s FOR RESET` | The same, with a progress bar |
| Released at 3–6 s | **Wi-Fi repair:** the setup AP for up to 10 minutes, settings kept. The working profile stays until a new one joins. | `LET GO` / `FOR WIFI` / `RESET 7…` | `RELEASE FOR WI-FI` and the reset countdown | The same, with `SETTINGS KEPT` |
| Released at 6–10 s | Cancel, so someone who started a reset can back out without opening an AP. | `RESET IN 4…` / `LET GO` | `RESET IN 4…` / `RELEASE TO CANCEL` | The same, with `ERASES WI-FI ON THIS BOARD` |
| Held through 10 s | **One factory reset,** committed durably. | `RESETTING` / `LET GO` | `FACTORY RESET` / `RELEASE BUTTON` | The same, with the current step |

The numbers on the panel (`RESET 7…`, `RESET IN 4…`) are examples of the live countdown.

**Timing:**
- Timing starts after a 50 ms stable press. Both edges are debounced, on monotonic time, and an ambiguous or
  overflowed edge sequence is discarded.
- After a boot or a service restart, the button arms only after a stable release, so a button stuck low can't loop
  resets.
- At 10 s the pin is checked again, and the hold must have been unbroken. Once a reset commits, letting go changes
  nothing, and holding on can't start a second one.
- A status scene goes through the existing display owner, and never extends a live frame's deadline.

**The reset sequence:**

| Step | What happens | Single | Stack and quad |
|---|---|---|---|
| 1. Commit and isolate | A separate recovery supervisor records the reset durably before any side effect, then blanks live results, stops normal work and fences the local runtime epoch. The wipe is serialized with installs and the display lock. A committed reset resumes at boot. | `RESETTING` | `FACTORY RESET · STARTING` |
| 2. Erase household state | Erases the saved Wi-Fi profiles, local settings, runtime sessions and tokens, derived feed and render caches, old frame leases, AP credentials, and logs that carry household data. Keeps the installation identity and profile (stored apart), the trust roots, and the verified boot and rollback material. A wipe journal or a reset generation keeps a reboot from returning to the old state. | `ERASING` | `ERASING LOCAL STATE` |
| 3. Self-recovery | Clears regenerable state, restarts the watchdog and output under a new epoch, and picks a known-good slot from verified metadata. A writable ext4 partition is checked in early recovery, unmounted. Only supported failures are repaired. If the installed slots fail their checks, the signed factory rescue slot boots. An unreadable boot medium, an unsafe repair or a dead kernel needs service or a reimage. | `CHECKING`, then `RECOVER` or `SERVICE` | `CHECKING STORAGE`, `ROLLBACK` or `SERVICE NEEDED`, with the next action |
| 4. First-run setup | Verified local software opens the QR and AP setup. The reset journal schedules a release check for the first station connection. | The setup frame | The setup frame |
| 5. Update check, once online | Checks the approved channel with a short deadline (about 20 s): fresh signed metadata, the image hash, the hardware profile and the rollback policy. A newer approved build stages in the inactive slot, and a bounded boot trial commits it after a real setup or status frame; the board needn't be reclaimed first. A failure falls back to a known-good build or the rescue slot. If DNS, the time or the release service is down, the update waits and the board carries on, so long as its build meets the security floor. Never an arbitrary URL, and never an unapproved downgrade. | `UPD CHECK`, `UPDATING` or `UPD LATER` | `CHECKING FOR UPDATES`, `INSTALLING`, `ROLLING BACK` or `UPDATE PENDING` |
| 6. Relink, then restore or start fresh | The board's signed proof registers the new reset generation. The same owner relinks from an approved browser with a fresh passkey, then picks **Restore display settings** (favorites, display settings and schedules, as a new revision validated against the current schema and profile) or **Start fresh**. A restore brings back no network credentials, tokens, membership, hardware mapping or release state. Live once the revision applies and a safe first frame shows. | `OWNER LINK` → `SYNC` → live | `RELINK TO YOUR ACCOUNT` → `APPLYING SETTINGS` → live |

- **The update check follows Wi-Fi setup,** because the reset erased every old network credential.
- **The reset works offline and with the app hung.** It's a physical control for a reset the OS manages. A kernel,
  power or media failure needs a separate watchdog or the operator.
- **The cloud keeps** the ownership (the owner lock), the recovery-board choice, the authorized browsers and the
  settings backup. Nobody else can claim a reset board without a transfer.
- **AWS learns of a local reset on reconnect.** A signed reset notice then fences the old machine tokens, queued
  commands and recovery attempts at once. The owner can revoke sooner from the dashboard; until then, credentials
  already issued expire as usual.
- **A file wipe isn't media sanitization.** A transfer to a new owner still needs the verified erase or reimage, and
  the credential rotation.
- **An update's activation and a recovery-code display never overlap.** Before a planned reboot, a pending code is
  canceled through the control channel, and the phone shows a retry.

**Hardware:**
- **The pin:** BCM26, physical pin 37, active low to ground, with a pull-up to 3.3 V of about 10 kΩ and an optional
  1 kΩ series resistor on the switch (prototype values), wired to a verified header or breakout point.
- **Why that pin:** with all three chains and row address E, the Triple Bonnet uses BCM2–27 (GPIO 0 and 1 are kept for
  HAT identification), so nothing is free. In hzeller's `regular` mapping, BCM26 drives port 3's second red (R2). So
  **port 3 stays disconnected and is marked reserved**: two chains at most (parallel ≤ 2), which covers the single,
  stack and quad layouts.
  ([Triple Bonnet pinout](https://learn.adafruit.com/adafruit-triple-led-matrix-bonnet-for-raspberry-pi-with-hub75/pinouts),
  [hzeller's wiring table](https://github.com/hzeller/rpi-rgb-led-matrix/blob/master/wiring.md))
- **The image** reserves the pin, and starts the button service only under the `regular` mapping with parallel ≤ 2.
  Installer topologies and rollback manifests can't override the reservation.
- **Not with `adafruit-hat-pwm`:** that mapping drives GPIO26 (row address B), so the reference board takes no button
  (`HARDWARE.md`).
- **A future board that needs all three ports** takes a separate input, such as a USB GPIO controller, and is
  qualified again.
- **The service:** a small supervised libgpiod reader at normal priority, off the refresh core if one is isolated. It
  timestamps press and release edges, checks the pin is still low before writing the durable request, and sends typed
  intents and progress to the display owner (or the one recovery display owner). Nothing blocks hzeller's refresh
  thread on GPIO, UI, filesystem or network work. The pin's direction and event delivery are verified in both the live
  and the recovery image.

### Authorized browsers and the Danger Zone

- **An authorized device** is an approved **browser profile** (an opaque `__Host-` grant cookie) plus a user-verified
  **passkey**. A web app can't see a MAC address, and phones rotate theirs.
- **An approved browser** means an active invited-account session, its matching grant cookie, and current membership
  and role. It may change anything observable with no passkey prompt (the owner's decision, 2026-11-29).
- **The Danger Zone** needs a fresh passkey assertion for that exact action. The dashboard shows it as its own
  red-bordered section, as on GitHub, after **Common** and **Advanced display**. Text labels and icons carry the
  meaning, so color is only a cue. The prompt follows the action's summary and its confirmation.
- **The button** is separate, physical authority over the board. It can erase local state or open Wi-Fi repair. It
  never grants an account, a browser or a claim.
- **Viewing** needs only the signed-in account.

| Approved browser | Danger Zone (fresh passkey) |
|---|---|
| Favorites, leagues among the lanes already authorized, ranking, mutes, weights, supported per-league delays | Wi-Fi and networking, prepare-to-move, remote maintenance and anything else that affects the network. Household Wi-Fi is entered only on the board's local portal. |
| Brightness, its schedule and a bounded override; the sleep window; a manual display off; scroll speed, period style and the other typed display options | Restarting the app, rebooting, updating, rolling back and factory reset. Panel topology, wiring mode and driver settings also need installer scope and a supported signed profile. |
| Viewing status, history and the current settings; applying display defaults, or restoring a compatible display-settings snapshot | Linking, relinking, removing or transferring a board; changing the recovery board; adding, approving or revoking browsers and passkeys. The first claim follows the handoff proof. |
| Viewing optional analytics, and opting out | Account and identity, roles, data export and deletion, including deleting analytics history. Opting in to analytics takes its own explicit consent; opting out works from any signed-in session. |

**The display-only write path:**
- Its own schema or endpoint: an allowlist with tight bounds, membership and live-grant checks, exact Origin and CSRF
  checks, compare-and-set on the revision, and idempotency keyed to the account, board and request.
- A body that mixes display and admin fields is rejected whole, never applied in part. A settings write can't become a
  command.
- Delay-generation fences and source entitlements still hold for ordinary changes.
- A Danger Zone challenge is single-use and expiring. It checks user presence and verification, the exact origin and
  RP, an active grant and role, the target, the board, config and credential epochs, and the canonical action payload.
  It's consumed with the mutation, and a retry reads the committed outcome.
- A queued command is checked again for authorization and expiry before the board runs it.
- The server enforces the split, whatever page sent the request.

**Owners manage their own browsers.** A new browser is approved from an already approved one, and any browser can be
revoked, including the last; both are Danger Zone actions. No routine add or remove needs the operator.

### Recovery

| Situation | Path |
|---|---|
| A new router, or a moved board | The 3–6 s gesture opens the repair AP, even when the old router is gone. Settings, owner and browsers are kept, and expiry or cancel returns to the saved network. On an online board, **Prepare to move** (Danger Zone) shows the steps. |
| Factory reset | The 10 s hold, or the Danger Zone command: the six steps above. The owner lock stays. |
| Every browser lost | A fresh email code, then an **8-character code shown on a linked board** (valid 2 minutes from its confirmed display, 5 tries). Failing that, the operator recovers it in person, with an audited handoff that expires. Email alone never restores write access. |
| Every browser lost, after a reset | Once Wi-Fi works, the owner-locked board uses its kept installation key to open a **recovery-only** channel under the new epoch, before relinking. After a fresh email code and a pending passkey, it can show and acknowledge the same owner's code. It carries no feed, settings, ownership or general commands. A short press wakes a pending code scene for up to 20 s during sleep. Recover the browser first, then relink with a separate fresh passkey. |
| Removing or transferring a board | Access is revoked at once. A new claim waits for a verified wipe or a reimage, then a new handoff with rotated keys. |

- **Pressing the button grants no browser.** The server still waits for the code's real first swap, and keeps its
  expiry, its attempt limit and its binding to the candidate browser.
- **A never-claimed board, or someone else's,** can't be this account's recovery board.

### State machines

The board:

```mermaid
stateDiagram-v2
    [*] --> Boot
    Boot --> Normal: Valid setup, no committed wipe
    Boot --> WipeRecover: Resume a committed reset
    Boot --> SetupAP: New installation
    Normal --> RepairAP: Released at 3 to 6 s
    Normal --> WipeRecover: 10 s hold or Danger Zone reset
    RepairAP --> Normal: Cancel, expiry or saved profile back
    RepairAP --> Joining: Candidate network submitted
    WipeRecover --> SetupAP: Erase and checks done
    WipeRecover --> Service: No verified bootable slot
    SetupAP --> Joining: Wi-Fi credentials submitted
    SetupAP --> SetupPaused: AP window expires
    SetupPaused --> SetupAP: Wi-Fi hold and release
    Joining --> SetupAP: First-setup or reset candidate fails
    Joining --> RepairAP: Linked repair candidate fails
    Joining --> ServiceWait: Wi-Fi up, AWS unreachable
    Joining --> Online: Wi-Fi and AWS reachable
    ServiceWait --> Online: Service reachable
    Online --> UpdateCheck: Reset left a release check pending
    Online --> ConfigSync: Ordinary connection
    UpdateCheck --> BootTrial: Approved release staged
    UpdateCheck --> ConfigSync: Build verified or check deferred
    BootTrial --> ConfigSync: Healthy boot or verified rollback
    ConfigSync --> Normal: Config applied and safe first frame
    SetupAP --> WipeRecover: 10 s hold
    RepairAP --> WipeRecover: 10 s hold
```

The claim:

```mermaid
stateDiagram-v2
    [*] --> Assigned
    Assigned --> Ready: Handoff marked ready, signed Pi online
    Ready --> Claimed: Intended owner and first approved browser
    Claimed --> OwnerLocked: Factory reset, by button or Danger Zone
    OwnerLocked --> RecoveryOnly: Wi-Fi and a signed new reset generation
    RecoveryOnly --> ApprovedBrowser: Email code, and the board code if needed
    RecoveryOnly --> Relinked: Approved browser and fresh passkey
    ApprovedBrowser --> Relinked: Fresh passkey
    Relinked --> Configured: Restore or start fresh
    Configured --> Claimed: Applied, safe first frame
    Assigned --> Closed: Assignment expired or canceled
    Ready --> Closed: Handoff expired or canceled
    Claimed --> RemovedOwnerHold: Authorized removal
    RemovedOwnerHold --> OwnerLocked: Verified wipe, same-owner relink
    Claimed --> TransferHold: Authorized transfer
    RemovedOwnerHold --> TransferHold: Authorized transfer
    TransferHold --> Assigned: Verified wipe, new assignment
```

On the reset path an approved update stages and reboots through the same wipe-safe supervisor before the board goes
live. The recovery-only channel is open while a release check is deferred, too.

### Security boundaries

| Boundary | Control, and what's left |
|---|---|
| The button | A recess, debounce, a visible countdown and a stable release at boot make an accident unlikely. Anyone with physical access can erase local state or start Wi-Fi repair. Ownership, credentials and browsers need account proof. |
| The setup AP and the panel | The temporary WPA2 credential is visible on purpose. Someone in view could copy it, disrupt setup or imitate the network. Fresh credentials for each window, short windows, setup inside the home and an isolated portal bound that. The first claim still needs the intended account and the genuine registered Pi. |
| A local wipe, and the AWS fence | The local epoch advances at once. AWS revokes on reconnect, at expiry, or on the owner's remote revoke. The owner lock stays, and the recovery-only channel serves only the matching owner and generation. A committed wipe resumes before old household services can start. |
| Update and recovery | Only approved signed releases for the matching hardware profile. The rescue slot boots on its own and is restricted. A test boot, a rollback and an erase are distinct outcomes. The button can't clear media or kernel faults. |
| Browser authorization | Approved browsers save validated display fields; membership, revocation, CSRF and revision checks still apply. Danger Zone actions keep exact passkey proof, which the server enforces whatever page is used. |
| The recovery code | A local status or wake helps the owner see a pending code. Its real display, a fresh email code, the candidate binding and rate limits still gate recovery. The code is proximity evidence and can be relayed. A reset or a repair never changes who's eligible. |

The public guide QR carries no board ID, invitation, credential or recovery challenge.

## Onboarding and the dashboard

- **The steps:**
  1. Connect the board (paperless setup, above).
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
  - destructive actions confirm first, and commands expire;
  - the Danger Zone actions in their own red-bordered section (above).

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
  - A signed factory rescue slot boots when the installed slots fail their checks. It does setup and servicing only.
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
| 2. Setup, claim and controls | The local portal, the RESET button, the claim, the two authorization tiers, settings revisions, commands, runtime brightness, sleep. Physical QR scans on iOS and Android on every profile |
| 3. One owner board and one friend | The signed updater and rollback, reset rehearsals, proof of deletion, revocation, outage states, real costs and peak quota, a week's soak |
| 4. Tens of boards | After the documented acceptance and a sample of rates and costs |

**Phase 2 also proves** (second follow-up, 2026-11-30), on the actual Triple Bonnet on every profile:
- BCM26 stays an input under the production and rollback mappings and through sustained refresh, with no GPIO conflict
  and no reset loop from a button held low.
- Bounce, the 1, 3, 6 and 10 s boundaries, a missed release, a cancel and lost events.
- iOS and Android camera joins, the quiet zones on the stack and quad, the single's text path, no paper, a manual join
  and the typed address, a closed captive sheet, a wrong password, a router swap, and no cloud with Wi-Fi up.
- A revoked grant and a mixed display/admin body can't write. Display writes go through with no prompt, and every
  Danger Zone action takes a fresh passkey bound to its target.

**Phase 3 also proves:**
- A reset with the app hung, with the network down, after a bad update, and with the power cut during the erase and
  during slot activation.
- The erase and boot journals recover, storage-only recovery works, unrepairable media goes to service, and both a
  known-good boot and the signed rescue slot work.
- Restore versus start fresh, the same-owner lock, recovering every browser after a reset with no runtime token left,
  fencing of stale sessions and commands, and a transfer to a new owner.
- The earlier canary's timing, source, retention and cost gates still apply.

Production deploys, new family sources, wider access or retention, and spend above the envelope each need the owner's
approval (`AGENTS.md`).
