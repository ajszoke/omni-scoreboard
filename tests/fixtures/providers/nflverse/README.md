# nflverse schedule excerpt

NFL schedule data: Lee Sharpe / nflverse (CC BY 4.0). Regular-season records calculated by Omni.

`schedules-2026-excerpt.csv` is a cut of the official schedules release
(https://github.com/nflverse/nflverse-data/releases/tag/schedules, asset `games.csv.gz`), as observed on
2026-12-01 at 05:23 UTC:

- the release's `timestamp.json`: `{"last_updated":"2026-12-01 00:15:49 EST"}`;
- the SHA-256 of `games.csv.gz` as fetched: `1a719294365b513c1bd1be7eeb553489e86ba8b2e7238e7135e43045c14801ce`.

The rows are every 2026 game through week 13 with Carolina, Minnesota, San Francisco or the Giants in it, plus one game
from each of the two seasons before (`2024_18_CAR_ATL`, `2025_19_LA_CAR`). Columns are cut to the ones the records need
and a few they don't (`location` to `stadium`), so the reader's selection shows. The rows are otherwise as nflverse
published them: kickoffs in US Eastern time, the Rams as `LA`, and the 2026 week-5 Giants-Commanders tie.

| Club | Through week 12 | Bye |
|---|---|---|
| CAR | 6-5 | week 5 |
| MIN | 8-3 | week 6 |
| NYG | 7-3-1 | week 8 |
| SF | 10-1 | week 8 |
