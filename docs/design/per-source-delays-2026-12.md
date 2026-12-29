# Per-source viewing delays: design reference (December 2026)

_This record comes from the owner's rulings of 2026-12-28 and 2026-12-29 on league offsets, viewing sources,
per-station and per-app delays and how they combine, and from the broadcast-listings research of the same days. Its
first building blocks are in the code, unwired: `omni/domain/broadcast.py` (outlets and listings),
`omni/domain/viewing.py` (a viewer's sources, the matcher and the hold), `omni/preferences/viewing.py` (a viewer's
settings) and `omni/providers/nba_team_pages.py` (NBA's listings). No board uses them yet. External review round 13
reviews it, with the age floor and the open questions at the end. It describes a generic viewer: a real viewer's
stations, apps and market are their own machine-local settings, never the repo's._

## Why per source

A board's news has to reach the viewer no sooner than their picture does. How far a picture trails live depends
mostly on what it comes through, not on the league: an antenna is live, a streaming app trails it, and an unofficial
streaming website trails it further. So the hold for a game is a sum: how far the league's feed runs from a live
antenna picture, plus how far the viewer's source runs behind live.

## The hold: one sum, clamped last

- **A game's hold = max(0, league offset + source delay).**
  - Always a sum, never an override. A setting the viewer gives for one app or one station is that source's delay,
    and the league's offset still adds to it.
  - The hold is one function that sums typed terms (`hold_of`, `HoldTerm`, `HoldPart`). A term added later (a
    per-game adjustment, say) adds the same way. The clamp at 0 comes last, after every term.
- **The league offset** (`ANTENNA_OFFSETS`) is signed, measured against a live antenna picture:
  - positive when the league's feed runs ahead of the picture, negative when it trails it;
  - **NBA +2 s**: the worst spoil seen against an antenna, with the caption-timing fixes in flight;
  - **NFL −5 s**: even on an antenna at 0 s, NFLMeta's plays never came within 5 s of the picture;
  - **MLB unmeasured**: MLB keeps today's whole-hold `--delay` (45 s) until its offset is measured.
- **The source delay** is the viewer's explicit setting for that source when they gave one, else its class's default
  (`ViewingSource.default_delay`):

  | Class | Default | NBA hold | NFL hold |
  | --- | --- | --- | --- |
  | Antenna | 0 s | 2 s | 0 s |
  | Cable (as the antenna, for now) | 0 s | 2 s | 0 s |
  | Streaming app | 20 s | 22 s | 15 s |
  | Website (one generic source) | 60 s | 62 s | 55 s |

- **Unset is not zero.** Every source's delay is unset until the viewer sets it (`delay: None`), so a changed default
  reaches every source that never chose one, and no one's settings need rewriting. A set delay stays as set.
- **A viewer measures against live.** A source's delay is how far its picture trails an antenna's (or another live
  picture) for the same moment. The league's offset is added on top, so a measure never includes the feed's lead or
  lag. Measuring is the viewer's job; Omni ships only the defaults.
- **The NFL antenna case clamps to 0.** −5 + 0 is −5, held 0 s. The −5 doesn't vanish: it's also the age floor
  proposed below.

## A viewer's sources

Each entry is one source the viewer watches on, with its own delay (`ViewerSources`):

- **Antenna channels** (`AntennaStation`), one per channel the antenna receives, keyed by call sign and channel
  (`KZZA` on `4.1`):
  - the broadcast network it carries, or none for an independent station;
  - its own delay, default 0 s.
  - Two channels of one station are two entries. A station's copy of its main channel on another subchannel (`4.4`)
    may run its own delay, so it gets its own setting.
  - An antenna may carry several networks' affiliates, plus an independent station with a team's free-TV package.
- **Streaming apps** (`ViewerApp`), each with its own delay, default 20 s. Peacock, Prime Video and the ESPN app may
  each differ.
- **A cable or satellite lineup** (`CableLineup`): the networks it carries (its local stations by their networks),
  with one delay, the antenna's default for now.
- **One generic website** (`Website`), default 60 s. It stands for any unofficial streaming site the viewer uses,
  with the risks the viewer accepts. Omni never names, links or checks a site. It carries any game.
- **Where the viewer is:**
  - `region`: which half of a split network telecast their stations show, East or West (below);
  - `market` (`Market`): for each league they describe, the clubs whose home market they're in, perhaps none. A
    league they don't describe is unknown.

### Where the settings live

- **Now: a machine-local file**, outside the repo, beside the board's other local settings. The parser
  (`parse_viewing`) reads its JSON object; every key is checked, so a misspelled one is an error naming its field.
  An invented viewer:

  ```json
  {
    "region": "west",
    "market": {"nba": ["BOS"], "nfl": []},
    "antenna": [
      {"call_sign": "KZZA", "channel": "4.1", "network": "nbc"},
      {"call_sign": "KZZA", "channel": "4.4", "network": "nbc", "delay": 1},
      {"call_sign": "KZZB", "channel": "20.1"}
    ],
    "apps": [{"app": "peacock"}, {"app": "prime_video", "delay": 25}],
    "cable": {"networks": ["espn", "nbc"]},
    "website": {}
  }
  ```

- **Not `config.json`.** It looks like the natural home, but:
  - it belongs to upstream's MLB loader (`data/config`), and nothing in `omni.app` reads it (Omni's settings are
    flags);
  - `config.example.json` is generated from upstream's schemas (`schemas/README.md`: "Do not edit example files
    directly");
  - upstream's `validate_config.py` deletes any key the schema doesn't know, unless it's listed as ignored.

  So a `viewing` block there would be wiped by the next validation. The proposal is an Omni-owned file named by a
  flag (`--viewing PATH`), defaulting to `viewing.json` under `$XDG_CONFIG_HOME/omni/` (else `~/.config/omni/`).
  Its wiring comes with the pipelines' use of the hold.
- **Later: the family dashboard.** A board's sources become part of its desired settings on the family service,
  edited in the browser dashboard and kept in their bounded revision history, like the league delays today. The
  amendment the family design needs is below.

## Matching a game to the viewer's sources

### Outlets

A game's listing (`GameListing`) names its outlets. Each outlet (`Outlet`) has:

- an **identity**: a national network or service (`Network`), a local station by its call sign (`Station`, with
  its subchannel when the listing names one), or an outlet the provider names that Omni can't type
  (`UnknownOutlet`). A provider's names stay in its boundary module;
- a **scope** (`OutletScope`): national; regional (a broadcast network's regional telecast, its region said or not);
  or one club's market, home or away;
- a **medium** (`OutletMedium`) that follows from the identity: over the air, cable or streaming.

### Which entries carry a game

Each entry surely carries a game, may carry it, or doesn't (`Carries`), and its best answer over the game's outlets
counts:

- **The website** carries any game.
- **A local telecast** (home or away) reaches the viewer only in its club's market: yes in it, no out of it, maybe
  for a league whose market the viewer hasn't described.
- **An antenna channel:**
  - its network's national telecast: yes;
  - a regional one: yes when the listing's region is the viewer's; maybe when it differs or either is unsaid, since a
    station may take the other half's game (never a no);
  - its network's local telecast: as a local telecast;
  - a listing naming its call sign: yes for the subchannel named, or with none, for the main channel (`.1`); maybe
    for another channel of that station, which may copy the main one.
- **A cable lineup:** its broadcast networks as the antenna's; its cable networks' national telecasts, yes unless a
  club's own telecast reaches the viewer too, when the national one may be blacked out (maybe); a named station of
  its market, maybe.
- **An app** streams what its table says (below): a network's telecasts nationwide, or the viewer's local station of
  a broadcast network.
  - A broadcast network's national or regional telecast through a nationwide app is a yes: it isn't blacked out,
    since the network's own stations carry it.
  - A local-station app (Paramount+, FOX One) shows what the viewer's station shows: as the antenna's answer for
    that network. A station named by call sign is a maybe for it, unless the viewer's channel map gives that call
    sign another network.
- **An outlet Omni can't type** may be on any entry, within its scope.

### The choice

`game_hold` judges each candidate by its summed hold:

- **the fastest entry that surely carries the game** (a tie goes to the entry listed first);
- with none, **the slowest entry that may carry it**, so the board never runs ahead of whichever of them the viewer
  is watching;
- with neither, **no source term**: the viewer can't be watching the game, so its hold is the league's offset alone,
  clamped.

**Unknown carriage** (no listing, or a listing that names no outlet) makes every entry a maybe, so the slowest
declared source sets the hold: the website when it's declared at its default. This is the clock design's "never
shrink the embargo".

It assumes the viewer watches a game on the fastest of their sources that carries it. A wrong answer can still
spoil:

- a false **yes** on a fast entry (a station whose region's game is listed wrongly, say) holds too briefly if the
  viewer is on a slower source;
- a false **no** removes an entry the viewer may be watching.

The rules lean to maybe wherever the facts are thin, and maybes resolve to the slowest.

### What each app streams

As checked on 2026-12-28 (`StreamingApp.feeds`):

| App | Streams | Source |
| --- | --- | --- |
| Peacock | NBC's NBA games (both halves of a split Tuesday) and its Sunday-night NFL games; NBCSN's NBA games, which are Peacock's own exclusives | Wikipedia, [Peacock](https://en.wikipedia.org/w/index.php?oldid=1393734666) ("Simulcasts regular season and playoff games televised by NBC", "All Sunday Night Football and playoff games in simulcast with NBC") and [NBA on NBC](https://en.wikipedia.org/w/index.php?oldid=1393624379) ("Both games will stream nationally on Peacock"); The Streamable, [NBA](https://thestreamable.com/best-streaming-service-nba-2026) (NBCSN "will simulcast any NBA games that are Peacock exclusives") |
| Prime Video | Its NBA games (an 11-year deal from 2025-26) and Thursday Night Football | Wikipedia, [NBA on Prime Video](https://en.wikipedia.org/w/index.php?oldid=1393097206) and [Thursday Night Football](https://en.wikipedia.org/w/index.php?oldid=1393721732) |
| ESPN (the Unlimited tier) | ESPN, ESPN2 and "ESPN on ABC programming"; NFL Network since 2026-07-30 | Wikipedia, [ESPN (streaming service)](https://en.wikipedia.org/w/index.php?oldid=1392892424); The Streamable, [NBA](https://thestreamable.com/best-streaming-service-nba-2026) ("any live NBA games appearing on ABC or ESPN") |
| Paramount+ | The viewer's local CBS station's NFL games ("in-market NFL games on CBS with both Paramount+ plans"; the live station feed on the higher plan only) | The Streamable, [the 2026-27 NFL season](https://thestreamable.com/how-to-watch-the-2026-27-nfl-season) and [Paramount+](https://thestreamable.com/sports/nfl/paramount-plus) |
| FOX One | "Any live NFL games appearing on their local Fox station" | Wikipedia, [Fox One](https://en.wikipedia.org/w/index.php?oldid=1393642074); The Streamable, [the 2026-27 NFL season](https://thestreamable.com/how-to-watch-the-2026-27-nfl-season) |
| Netflix | Its NFL games (in 2026, Week 1, Thanksgiving Eve, Christmas and Week 18) | Wikipedia, [NFL on Netflix](https://en.wikipedia.org/w/index.php?oldid=1393319844) |
| HBO Max | No NBA or NFL game: TNT's NBA contract "ended with the conclusion of the 2024–25 season" | Wikipedia, [NBA on TNT](https://en.wikipedia.org/w/index.php?oldid=1385589586). No source says outright that it has no NFL; every source agrees |
| NFL (as a whip-around viewer has it) | No individual game: RedZone's whip-around, and live local games on phones and tablets only | Wikipedia, [NFL+](https://en.wikipedia.org/w/index.php?oldid=1387422973) and [NFL RedZone](https://en.wikipedia.org/w/index.php?oldid=1392232584); The Streamable, [2026-12-28](https://thestreamable.com/how-to-watch-detroit-lions-vs-new-york-giants-2026-12-28) |

- **YouTube has no entry.** It streamed an NFL game in 2025 but has none in 2026 ([The
  Streamable](https://thestreamable.com/nfl-schedule-release-2026-27): "YouTube won't get a game at all this
  year").
- **The networks:** NBA TV carries 60 non-exclusive games a season ([Wikipedia](https://en.wikipedia.org/w/index.php?oldid=1392459705)).
  NBCSN launched on 2025-11-17, on pay TV only ([Wikipedia](https://en.wikipedia.org/w/index.php?oldid=1393680897)).
- The quotes came through a summarizing fetch; check their wording before quoting them elsewhere.

## Listings by league

### NBA: the team schedule pages

- **What:** each team's page on NBA.com (`/<team>/schedule`) embeds its season as JSON (`__NEXT_DATA__`), each game
  with national, home and away broadcasters. Local entries carry stations' call signs; NBC's carry a region on split
  Tuesdays (`West`). The reader (`omni/providers/nba_team_pages.py`) keeps only typed outlets.
- **Rights:** NBA.com's terms §1, under the owner's ruling (2026-12-28, and for the team pages 2026-12-29): "you may
  download material displayed on the Services to any single computer only for your personal, noncommercial use".
  So it's for the owner's board alone, from one computer. Family boards need NBA's written permission first, since
  §1 bars Basketball Content being "transmitted, ... distributed" without it (`rights.py`, `DataSource.NBA_COM`).
  NBA's JSON feeds refuse scripted reads, and nothing gets around that.
- **The plan:** once a day, at a randomized time before the day's first game, read the page of each home club on
  the day's slate:
  - at most one read per team a day, and at most 15 pages (the most games an NBA day has);
  - an honest `User-Agent` naming Omni with no contact details; no cookies, no browser headers, no retries;
  - every read counted on its own quota account (`ProviderAccount.NBA_COM`).
- **Cost:** about 800 KB a page, so at most about 12 MB a day.
- **The cache** keeps the day's typed listings and which pages were read, never a page. The next day's first read
  replaces it.
- **Failure:** the first refusal (a status other than 200), unreadable page (a challenge or a redesign) or missing
  answer ends the day's reads, and the stop is kept across a restart. A game without a listing has unknown
  carriage, held for the slowest declared source.
- **Matching a listing to the board's game** is by US Eastern date and clubs, since NBA.com's game ids aren't
  BALLDONTLIE's (`DayListings.find`).
- **Split nights:** NBC's late Tuesday game says `West`; the early one's label hasn't been seen. When one NBC game
  of a day is regional, the reader takes a nationwide NBC game the same day as the other half. That can only turn a
  yes into a maybe.
- **Staleness:** a change after the morning read (a flex, a late simulcast) is missed until the next day.

### NFL: NFLMeta's network

- `broadcastNetwork` is on every `/api/v1/games` row (a string such as `CBS`, or null). The provider
  (`omni/providers/nflmeta.py`) doesn't read those rows yet, and nothing here calls NFLMeta.
- **The plan:** read the current week once a day on the account the board already uses, keep only that week, and
  let it expire, under NFLMeta's retention rule (no season of it is ever kept).
- **Rules the network string needs:**
  - a national broadcast-network window is on every affiliate;
  - a cable or streaming national game (Monday on ESPN, Thursday on Prime Video, Netflix) is simulcast over the air
    in each club's home market: the boundary adds home and away outlets with an unknown station;
  - a regional CBS or FOX game is a regional outlet with no region: a maybe on the viewer's affiliate, since no
    affordable feed says which stations take it.
- What it holds for Prime Video, Netflix and ESPN/ABC simulcasts, and whether it follows a flex, is unverified.

### MLB: StatsAPI, in season

- `schedule?hydrate=broadcasts(all)` lists each game's broadcasts with a call sign, `homeAway`, `isNational` and an
  availability code (`national`, `local_in_market`, `local_out_of_market`). The provider already hydrates
  `broadcasts` for its national-TV flag. Its reader comes in season, with MLB's measured offset.

## Settings for the family service

- **Desired settings** gain the board's sources: its antenna channels, apps, cable lineup, website, region and
  market, each delay unset or set.
- **The server releases** a board's data for a game after that board's hold for it, as it does after the board's
  league delay today, so one board's sources never shorten another's. It needs the game's listing for that.
  NBA's can't reach the server without NBA's written permission, so until then a family board's NBA games have
  unknown carriage: held for its slowest declared source.
- **The amendment to the family design** (proposed, not applied). Today: "Per-league delay is 0–180 s per board,
  45 s by default." Proposed:

  > Each board's hold for a game is the league's signed offset plus the delay of the viewer's source that carries
  > it, never below 0. A league offset is −60 to +180 s, its default the measured one (NBA +2 s, NFL −5 s, MLB 45 s
  > as a whole hold until measured). A source delay is 0–300 s, unset by default (antenna and cable 0 s, app 20 s,
  > website 60 s). Both are checked on the server. Raising either blocks delivery until the safer boundary passes;
  > lowering applies only going forward and never releases held work early.

## The age floor (round 13; design only)

A negative league offset also says how old each item is when it arrives. With NFL's −5 s, every NFLMeta play is at
least 5 s old on receipt:

- **Event time:** a play's event time is at most receipt − 5 s, or its credible write time if that's earlier.
- **What follows from the earlier event time:**
  - the air clock places the play sooner on the viewer's timeline;
  - a caption's latest start (60 s routine, 120 s major, from air eligibility) counts from that earlier time, so a
    late play expires sooner;
  - liveness decay starts 5 s sooner, so the strip's freshness is judged honestly;
  - the director's urgency rises: the card is due sooner, before liveness decay bites.
- **Questions:**
  - Release already subtracts a play's credible age. The floor must not count the same 5 s twice: take the earlier
    of the two times, never their sum.
  - Does the floor apply when the hold clamps at 0 (an antenna viewer), or only to the hold's own arithmetic? The
    owner's words say it applies to timing in general.
  - A positive offset (NBA's +2 s) is a lead, not an age, so it has no floor.
  - `DurationSeconds` rejects a negative, so `--nfl-delay -5` would stop the app today. The offset needs the signed
    type (`OffsetSeconds`) wherever it's configured.

## Open questions for round 13

1. **The t0 rule.** A scoring caption releases at max(its arrival, t0 + the game's delay), t0 the read where the
   numeral rose. With per-source delays, "the game's delay" is the game's hold (league offset plus source delay),
   and the numeral and its caption share it. When the hold changes mid-game (a listing arrives, a setting changes),
   a shorter one applies only to what arrives after it and never releases held work early. Is that the rule for a
   caption already waiting on its t0, too?
2. **Right of way.** The ladder (a correction, then a scoring caption, a non-scoring caption, a secondary line)
   ranks items by their release ("slot") time. Two games with different holds release out of their event order: a
   later play of a game on an antenna may slot before an earlier play of a game on an app. Is the ladder per panel
   (so a faster game's scoring caption cuts a slower game's line), or per game?
3. **The website's reach.** A declared website surely carries every game, so every game on none of the viewer's
   other sources holds about 60 s. Options: a per-night switch, the website for favorites only, or a "watching via"
   setting for tonight.
4. **RedZone.** The NFL app counts for no game, so a viewer on RedZone gets the board's NFL news at the league's
   offset alone: up to its app delay early. Should a whip-around viewer's Sunday-afternoon CBS and FOX games count as
   maybes on the NFL app?
5. **Regional sports networks** are typed unknowns, so a cable viewer's home-team games are maybes on every entry.
   A per-market table of networks would make them yes or no.
6. **Blackouts for NFL.** A national streaming game (Prime Video's Thursday game) isn't blacked out in the clubs'
   markets, but the rule's maybe treats it as if it might be. Should the NFL boundary mark such games?
7. **NBC's split.** The early Tuesday game's label is unverified (likely `East`). Some Mountain stations take the
   Eastern game and some the Western one, and a station may air both: the region is the viewer's to set, per
   station. Should a default come from the board's time zone, with Mountain left unset?
8. **Plan tiers.** Paramount+'s live station feed is on its higher plan only; the ESPN app's networks are its
   Unlimited tier's. Should an app entry name its tier?
9. **The NBA cache.** The pages say `cache-control: no-store`. Keeping only the derived listings for the day is the
   proposal; confirm it fits §1 and the ruling.
10. **MLB's offset** is unmeasured; until it is, MLB keeps its whole-hold 45 s and ignores the viewer's sources.
11. **The amendment's bounds:** −60 to +180 s for a league offset and 0–300 s for a source delay are proposals.
