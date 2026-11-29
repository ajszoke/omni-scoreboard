# The mixed day under omni-board-policy/3

Confirmed base airtime: 16889.2 s.

## Test scope

- **What it exercises:** a fixture replay through the board's decisions. Recorded feeds run through the leagues' pipelines and delays, the policy director's turns, promotions and leases, and a recording display's commits, on the replay's own clock.
- **What it doesn't:** physical panel swap timing, live provider behavior (latency, outages and rate limits as they really come), and the Pi.

## Leagues

| League | Target | Actual |
|---|---:|---:|
| mlb | 7322.1 s (43.35%) | 7371.3 s (43.65%) |
| nfl | 9567.1 s (56.65%) | 9517.9 s (56.35%) |

## Games

| Game | Favorite | Target | Actual | Longest wait | Missed turns |
|---|---|---:|---:|---:|---:|
| mlb:mlb_statsapi:401 | - | 219.4 s (1.30%) | 216.2 s (1.28%) | 180.2 s | 0 |
| mlb:mlb_statsapi:776102 | - | 1500.0 s (8.88%) | 1500.0 s (8.88%) | 0.0 s | 0 |
| mlb:mlb_statsapi:776201 | - | 127.2 s (0.75%) | 132.2 s (0.78%) | 156.2 s | 0 |
| mlb:mlb_statsapi:776203 | - | 532.2 s (3.15%) | 540.7 s (3.20%) | 96.1 s | 0 |
| mlb:mlb_statsapi:776205 | 1 | 2090.3 s (12.38%) | 2090.3 s (12.38%) | 72.1 s | 0 |
| mlb:mlb_statsapi:776206 | 2 | 2853.0 s (16.89%) | 2891.9 s (17.12%) | 84.1 s | 0 |
| nfl:nflmeta:401 | - | 1439.4 s (8.52%) | 1405.8 s (8.32%) | 144.1 s | 2 |
| nfl:nflmeta:402 | - | 1257.3 s (7.44%) | 1261.6 s (7.47%) | 168.2 s | 0 |
| nfl:nflmeta:403 | - | 1683.6 s (9.97%) | 1690.4 s (10.01%) | 48.0 s | 0 |
| nfl:nflmeta:404 | 1 | 5186.8 s (30.71%) | 5160.0 s (30.55%) | 36.0 s | 2 |

## Whole board

| Up | Seconds |
|---|---:|
| big_play | 26.1 |
| final | 168.3 |
| frame held | 45.0 |
| frame idle | 38631.2 |
| live_game | 16863.2 |
| pregame | 66.3 |

## Decisions

- Base turns while the favorite floor bound: 554; debts clamped: 3; rescues: 8.
- Promotions made: none. Held for a better moment: 0. Ran out of time: 3.
- Candidates' reasons: already_shown 1, below_bar 1, below_every_bar 3, expired 3.
- Leases: lapsed 32, opened 33, revoked 31; opened by kind: mlb inning break 25, mlb mound visit 1, nfl halftime 3, nfl official timeout 1, nfl quarter break 1, nfl team timeout 1, nfl two-minute warning 1; evidence refused: none.
- Guests admitted: 19; refused: no_room 4.
- Overruns: 0. Premature breaks: 0.

## Sources

| Account | Requests | Rows |
|---|---:|---:|
| MLB StatsAPI | 7416 | 0 |
| NFLMeta | 2189 | 4910 |

Leverage behind each base turn: proxy 1186. Games whose records were never known: 10.

Spoilers: 0.
