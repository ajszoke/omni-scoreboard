# The mixed day under omni-board-policy/3

Confirmed base airtime: 16873.3 s.

## Test scope

- **What it exercises:** a fixture replay through the board's decisions. Recorded feeds run through the leagues' pipelines and delays, the policy director's turns, promotions and leases, and a recording display's commits, on the replay's own clock.
- **What it doesn't:** physical panel swap timing, live provider behavior (latency, outages and rate limits as they really come), and the Pi.

## Leagues

| League | Target | Actual |
|---|---:|---:|
| mlb | 7316.2 s (43.36%) | 7373.8 s (43.70%) |
| nfl | 9557.0 s (56.64%) | 9499.4 s (56.30%) |

## Games

| Game | Favorite | Target | Actual | Longest wait | Missed turns |
|---|---|---:|---:|---:|---:|
| mlb:mlb_statsapi:401 | - | 219.4 s (1.30%) | 216.2 s (1.28%) | 180.2 s | 0 |
| mlb:mlb_statsapi:776102 | - | 1500.0 s (8.89%) | 1500.0 s (8.89%) | 0.0 s | 0 |
| mlb:mlb_statsapi:776201 | - | 127.2 s (0.75%) | 132.2 s (0.78%) | 156.2 s | 0 |
| mlb:mlb_statsapi:776203 | - | 530.7 s (3.15%) | 551.4 s (3.27%) | 108.1 s | 0 |
| mlb:mlb_statsapi:776205 | 1 | 2090.4 s (12.39%) | 2090.3 s (12.39%) | 72.1 s | 0 |
| mlb:mlb_statsapi:776206 | 2 | 2848.5 s (16.88%) | 2883.8 s (17.09%) | 84.1 s | 0 |
| nfl:nflmeta:401 | - | 1433.2 s (8.49%) | 1405.8 s (8.33%) | 144.1 s | 2 |
| nfl:nflmeta:402 | - | 1252.3 s (7.42%) | 1261.6 s (7.48%) | 156.2 s | 0 |
| nfl:nflmeta:403 | - | 1682.4 s (9.97%) | 1679.7 s (9.96%) | 48.0 s | 0 |
| nfl:nflmeta:404 | 1 | 5189.2 s (30.75%) | 5152.2 s (30.53%) | 36.0 s | 3 |

## Whole board

| Up | Seconds |
|---|---:|
| big_play | 20.0 |
| final | 168.3 |
| frame held | 45.0 |
| frame idle | 33236.7 |
| live_game | 16853.2 |
| pregame | 5476.7 |

## Decisions

- Base turns while the favorite floor bound: 554; debts clamped: 6; rescues: 7.
- Promotions made: none. Held for a better moment: 0. Ran out of time: 3.
- Candidates' reasons: already_shown 1, below_bar 1, below_every_bar 3, expired 3.
- Leases: lapsed 32, opened 33, revoked 31; opened by kind: mlb inning break 25, mlb mound visit 1, nfl halftime 3, nfl official timeout 1, nfl quarter break 1, nfl team timeout 1, nfl two-minute warning 1; evidence refused: none.
- Guests admitted: 20; refused: no_room 3.
- Overruns: 0. Premature breaks: 0.

## Sources

| Account | Requests | Rows |
|---|---:|---:|
| MLB StatsAPI | 7416 | 0 |
| NFLMeta | 2189 | 4910 |

Leverage behind each base turn: proxy 1185. Games whose records were never known: 10.

Spoilers: 0.
