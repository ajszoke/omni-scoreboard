---
name: run-on-board
description: Run, check, or stop the Omni Scoreboard on the physical 2x2 (quad_128x64) Raspberry Pi board over SSH. Use when asked to deploy to, run on, restart, stop or check the real hardware panel.
---

# Run on the physical board (quad_128x64)

A real 2x2 board (logical 128x64) is on the LAN. **Its SSH target is machine-local:** it's the `omni-board`
host alias in `~/.ssh/config`, documented in `CLAUDE.local.md`. Both are git-ignored and not in this public repo.
Always use the alias in committed files, never a hardcoded IP. Key-based SSH is set up, so commands run
non-interactively from WSL.

## How it runs today

**On the dev machine:** the shared app (`python -m omni.app`) renders every frame and pipes it over SSH.

**On the Pi:** `tools/board_frame_sink.py` is the display process. It runs as root under the Pi's system Python
(3.9, which has the `rgbmatrix` bindings).
- It loads the wire protocol from `omni/app/receiver.py` beside it, and its lock from `omni/app/sink_lock.py`.
- The Pi's `~/omni` holds a copy of the sink and of the repo's `omni/` package.
- It acknowledges each frame it shows, and it blanks the panel if the app goes quiet for 8 s, the stream ends, or
  it gets SIGTERM.
- It is the panel's only display process. A starting sink takes `/run/lock/omni-board-sink.lock` and stops the
  sink that held it (SIGTERM, then SIGKILL after about 3 s), logging `replaced pid N` on stderr.

The pre-revival code (`~/omni-scoreboard`, `run.sh`, a `screen` session) no longer runs.

**Check first (read-only, safe):**
```bash
pgrep -af "^/opt/omni-scoreboard/.venv/bin/python -m omni.app --profile"   # the app, here
ssh omni-board 'pgrep -af board_frame_sink.py | grep -v pgrep || echo "(no sink)"'
```

**Re-sync the Pi's copy after changing the sink or a module it loads (`receiver.py`, `sink_lock.py`):**
```bash
rsync -a --delete omni/ omni-board:omni/omni/ && scp tools/board_frame_sink.py omni-board:omni/
```

**On a new board, install the SSH keepalive** (`tools/pi/sshd-omni-keepalive.conf`) in `/etc/ssh/sshd_config.d/`,
then `sudo systemctl reload ssh`. Without it sshd never notices a client that vanished (the dev machine slept), so
the stale sink keeps running, blocked on stdin. With it, sshd drops a silent client after about a minute, and the
stale sink blanks and exits:
```bash
scp tools/pi/sshd-omni-keepalive.conf omni-board: && ssh omni-board \
    'sudo install -m 644 sshd-omni-keepalive.conf /etc/ssh/sshd_config.d/ && sudo systemctl reload ssh'
```

**Launch** from the **main checkout** (`/opt/omni-scoreboard`). The expiry sweep's roots are the checkout's own
`build/` folders, so a board run from a worktree sweeps the wrong ones. The user's defaults are:
- the live win meter on (a code default since 2026-12-10; `--no-meter` turns it off);
- policy 4, the ranked policy 3 with NFL primetime games ranked as favorites (a code default since 2026-12-10;
  `--board-policy 3` is the rollback, and the retired `2` is read as 3 and says so);
- policy 5 in shadow (permanent since 2026-12-10): /4 plus the red-zone factor, run beside the board for the trace
  alone. It decides nothing the board shows. It's a code default under policy 4 or 3, with its model, so the launch
  names no flag for it (`--no-shadow` turns it off);
- the user's favorites;
- NBA's TV delay at the flag's own default, 2 s, so the launch names no `--nba-delay` (the owner's since 2026-12-28).
  The delay is mostly the viewing source's, but BALLDONTLIE's score beat even an antenna by up to about 2 s (a made
  free throw). NFL showed no such lead on the same channel, so its default stays 0 s. NBA's was 20 s from 2026-12-20;
- `--scroll-speed medium`;
- 90% brightness (the owner's default since 2026-12-20; 80% from 2026-12-10).

```bash
cd /opt/omni-scoreboard && setsid -f .venv/bin/python -m omni.app --profile quad_128x64 \
    --leagues nfl,nba --nflmeta-plan builder --balldontlie-plan all-star \
    --favorite nfl:CAR --favorite nba:CHA --scroll-speed medium --timezone America/Denver \
    --sink-command "ssh -o ServerAliveInterval=15 omni-board sudo python3 omni/board_frame_sink.py --brightness 90" \
    --log-dir build/logs/shared > /dev/null 2>&1 < /dev/null
```

**The log** names NFLMeta's games and plays with the time, so under the owner's rule (2026-12-13) it's a copy of
NFLMeta's data, kept a week at most. `--log-dir` has the app write it itself, before anything else, to
`build/logs/shared/<UTC time>/app.log`: the folder is stamped to expire in 7 days before its first byte (when NFL is
on), the app moves to a new folder every day, and the expiry sweep mines each folder into counts and deletes it.
Never redirect the app's output to a file of your own: nothing would sweep it. If no new folder appears, run the
same command in the foreground, without `setsid -f` and the redirect, to see why.

**NBA's recording:** with NBA on, the app also records what it reads from BALLDONTLIE and what the panel showed
of NBA, with no request of its own, in `build/recordings/balldontlie/nba/board/<US Eastern date>/` (`games.jsonl`,
`stats.jsonl`, `season.jsonl`, `shown.jsonl`). It's on by default (`--no-nba-recording` turns it off), kept, and
gzipped two days on. Nothing of NFL or any other source goes in it, and it puts nothing in the log but a line as
it starts, packs a night or stops.

**Leagues:** add `mlb` to `--leagues` in season. NFL needs `NFLMETA_API_KEY` and NBA needs `BALLDONTLIE_API_KEY`,
both read from the git-ignored `.env`. Never read or print that file; the app reads it.

**After launch,** check the log (the newest folder's) by its startup lines and counts alone. Its `up`, `field:`,
`try:` and decision lines carry NFLMeta's game and play ids with the time, and whatever a command prints lands in
the session's transcript, a copy no sweep deletes. So never `head`, `tail`, `cat`, `less` or plain `grep` the log;
print only the content-free lines and counts below:
```bash
cd /opt/omni-scoreboard && log="$(ls -d build/logs/shared/*/ | tail -1)app.log" && echo "$log" \
    && grep -m1 '^omni\.app: this log is ' "$log"; grep -m1 '^versions: ' "$log"
grep -m1 -E '^omni\.app: [a-z0-9_]+, leagues ' "$log"; grep -m1 -E '^omni\.app: .* (runs|isn.t running) in shadow' "$log"
for kind in '^up [0-9]' '^up .* \| away .* meter #[0-9A-F]{6} \| home .* meter #[0-9A-F]{6}' '^refresh [0-9]' \
    '^(refresh|paint) failed' '^shadow (stopped|untraced)' '^expiry' '^Traceback'; do
  printf '%7d  %s\n' "$(grep -c -E "$kind" "$log")" "$kind"; done
```
The first line says where the log is and when it's deleted by. The leagues line should say `meter on` for every
league, and the `versions` line `policy omni-board-policy/4`, `models NFL wp-fastr-2.1.0@… [shadow:td-ref]` and
`| shadow omni-board-policy/5 over omni-board-policy/4`. A model that fails its checks at startup is left out with a
line saying why (`… isn't running in shadow: its model didn't pass its checks`), and the board runs /4 as before.
A few minutes on, run the counts again: cards should be going `up`, nearly every one with a meter color for each
side (the second count), and the failure and `Traceback` counts should stay 0. An `expiry` count is the sweep's
own lines (folders deleted, or ones it found with no readable stamp); they name folders and counts, never content.
No new folder at all means the app refused to start: a `--log-dir` outside `build/logs/shared` is refused before
anything opens, with the reason on the launch's stderr, which the launch line sends to `/dev/null`.

**Stop** gracefully. The sink blanks the panel as the stream ends.
```bash
kill -INT "$(pgrep -f '^/opt/omni-scoreboard/.venv/bin/python -m omni.app --profile')"
```

**NFLMeta's lock:** only one process at a time polls NFLMeta. While the board runs NFL, `tools/nflmeta_record.py`
and the single-game runner (`python -m omni.app.football`, NFL's fallback) refuse to start.

## Cautions

- This drives a **physical** panel that is often already running. Check first, and never restart casually.
- The user sometimes powers the Pi down by pulling the plug. If SSH times out, ask before assuming it's broken.
- **Next for the board:** running the app on the Pi itself, with no dev machine in the loop. That's the
  friends-and-family path, through a safe updater.
