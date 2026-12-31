"""NFL teams and live-card builders shared by the football tests, from the committed registry and tiles."""

from __future__ import annotations

from datetime import datetime, timezone

from omni.cards.base import CardId, CardKind, CardPriority, DedupeKey, DisplayTiming, LayoutSupport, ScoreboardCard
from omni.cards.football import LiveFootballCardPayload, StripPanel
from omni.core.colors import RGBColor
from omni.core.enum import DisplayPriority, GameStatus, League, PanelProfile
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds
from omni.domain.base import LogoAsset
from omni.domain.baseball import WinProbability
from omni.domain.basketball import BySide
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState, PlaySummary
from omni.domain.football_box import FootballBox
from omni.domain.football_records import FootballRecord
from omni.domain.teams import Team
from omni.providers.nfl_teams import NflTeamRegistry

SOURCE = SourceRef("nflmeta")
T = datetime(2026, 11, 16, 2, 30, tzinfo=timezone.utc)
ALL_PROFILES = (PanelProfile.SINGLE_64X32, PanelProfile.STACK_64X64, PanelProfile.QUAD_128X64)

_REGISTRY = NflTeamRegistry.default(source=SOURCE)


def nfl_team(abbreviation: str) -> Team:
    return _REGISTRY.resolve(abbreviation)


def nfl_game(away: str = "PIT", home: str = "CIN", raw: str = "22920") -> TeamGame:
    return TeamGame(
        id=LeagueScopedId(League.NFL, SOURCE, raw),
        league=League.NFL,
        status=GameStatus.LIVE,
        scheduled_start=T,
        away=nfl_team(away),
        home=nfl_team(home),
    )


def invented_club(code: str, primary: RGBColor, secondary: RGBColor) -> Team:
    """A made-up club in no registry, for tests whose input must be invented alone; its tile is never drawn."""
    name = code.title()
    return Team(
        id=LeagueScopedId(League.NFL, SOURCE, f"club-{code.lower()}"),
        league=League.NFL,
        display_name=f"{name} Club",
        short_name=f"{name}s",
        abbreviation=code,
        primary_color=primary,
        secondary_color=secondary,
        logo=LogoAsset(key=f"invented-{code.lower()}", path=f"invented/{code.lower()}.png"),
    )


AAA = invented_club("AAA", RGBColor(200, 40, 40), RGBColor(250, 250, 250))
BBB = invented_club("BBB", RGBColor(30, 60, 200), RGBColor(240, 200, 0))


def invented_game(raw: str, *, start: datetime = T) -> TeamGame:
    """A made-up game, AAA at BBB, scheduled for ``start``."""
    return TeamGame(
        id=LeagueScopedId(League.NFL, SOURCE, raw),
        league=League.NFL,
        status=GameStatus.LIVE,
        scheduled_start=start,
        away=AAA,
        home=BBB,
    )


def live_football_card(
    state: FootballGameState,
    *,
    last_play: PlaySummary | None = None,
    win_probability: WinProbability | None = None,
    game: TeamGame | None = None,
    break_ends_at: datetime | None = None,
    box: FootballBox | None = None,
    panel: StripPanel | None = None,
    records: BySide[FootballRecord | None] | None = None,
) -> ScoreboardCard[LiveFootballCardPayload]:
    return ScoreboardCard(
        id=CardId("nfl-g1:live"),
        kind=CardKind.LIVE_GAME,
        contest=game if game is not None else nfl_game(),
        timing=DisplayTiming(available_at=T, min_display=DurationSeconds(5), max_display=DurationSeconds(30)),
        priority=CardPriority(band=DisplayPriority.FAVORITE, score=50.0),
        layout_support=LayoutSupport(profiles=frozenset(ALL_PROFILES)),
        dedupe_key=DedupeKey("nfl-g1:live"),
        payload=LiveFootballCardPayload(
            state=state,
            last_play=last_play,
            win_probability=win_probability,
            break_ends_at=break_ends_at,
            box=box,
            panel=panel,
            records=records,
        ),
    )
