"""NBA cards for the basketball tests: the locked design's specimens restated as typed cards, and their builders.

Every value is synthetic; the specimens whose states were transcribed from a recorded slate are restated here as
plain fixtures, each team's fouls this period added to agree with its bonus. Each specimen names the moments it's
drawn at, in seconds since its card went up: one moment for a card that holds all turn, two for a live turn's halves
(1 s into the first, the lanes naming the teams; 10 s, into the second and the lanes' counts); six for a long name's
scroll through both halves, the card drawn every half second on the way as a board draws it. A play queue's later
captions name the earlier ones that went up before them on the same turn. A specimen is drawn with the period in
words unless it names the pips.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from string import ascii_lowercase
from typing import Any
from zoneinfo import ZoneInfo

from omni.cards.base import CardId, CardKind, CardPriority, DedupeKey, DisplayTiming, ScoreboardCard
from omni.cards.basketball import (
    FINAL_LAYOUT,
    GAME_LAYOUT,
    PREGAME_LAYOUT,
    BasketballGameCardPayload,
    BasketballPregameCardPayload,
    BestPlayers,
    BlankPanel,
    BottomPanel,
    BoxLine,
    CaptionPanel,
    LineScorePanel,
    PlayerLinesPanel,
    TeamBoxPanel,
)
from omni.core.enum import DisplayPriority, GameStatus, HomeAway, League, PanelProfile
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinLossRecord, WinProbability
from omni.domain.basketball import (
    BasketballGameState,
    BasketballPhase,
    BasketballSide,
    BySide,
    CallChange,
    FavoriteLine,
    GameClock,
    PlayerCallChange,
    PlayerLine,
    ScoringRun,
    StandingRanks,
)
from omni.domain.contest import TeamGame
from omni.events.basketball import (
    BasketballCaption,
    CallReversed,
    ChallengeWon,
    FieldGoalMade,
    FoulOut,
    FreeThrow,
    FreeThrows,
    PersonalFoul,
    ShotValue,
    TechnicalFoul,
    TimeoutTaken,
    Turnover,
)
from omni.providers.nba_teams import NbaTeamRegistry
from omni.renderers.period_style import PeriodStyle

SOURCE = SourceRef("balldontlie")
ZONE = ZoneInfo("America/Denver")
ALL_PROFILES = (PanelProfile.SINGLE_64X32, PanelProfile.STACK_64X64, PanelProfile.QUAD_128X64)
QUAD, STACK, SINGLE = PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32
A, H = HomeAway.AWAY, HomeAway.HOME
LIVE = BasketballPhase.LIVE
T = datetime(2026, 11, 17, 2, 39, 42, tzinfo=timezone.utc)

_REGISTRY = NbaTeamRegistry.default(source=SOURCE)
_STATUS = {
    BasketballPhase.SCHEDULED: GameStatus.SCHEDULED,
    BasketballPhase.POSTPONED: GameStatus.POSTPONED,
    BasketballPhase.FINAL: GameStatus.FINAL,
}


def player(
    name: str,
    plus_minus: int,
    fgm: int,
    fga: int,
    tpm: int,
    tpa: int,
    ftm: int,
    fta: int,
    oreb: int,
    dreb: int,
    ast: int,
    stl: int,
    blk: int,
    tov: int,
    pf: int,
    *,
    minutes: int | None = None,
) -> PlayerLine:
    """A player's line in the stat rows' order, its points added up from the makes, and the minutes played (None
    for not known)."""
    return PlayerLine(
        name=name,
        points=2 * fgm + tpm + ftm,
        fg_made=fgm,
        fg_attempted=fga,
        threes_made=tpm,
        threes_attempted=tpa,
        ft_made=ftm,
        ft_attempted=fta,
        offensive_rebounds=oreb,
        defensive_rebounds=dreb,
        assists=ast,
        steals=stl,
        blocks=blk,
        turnovers=tov,
        fouls=pf,
        plus_minus=plus_minus,
        minutes=minutes,
    )


def nba_game(away: str = "POR", home: str = "MIN", *, status: GameStatus = GameStatus.LIVE) -> TeamGame:
    return TeamGame(
        id=LeagueScopedId(League.NBA, SOURCE, f"{away}-{home}"),
        league=League.NBA,
        status=status,
        scheduled_start=T,
        away=_REGISTRY.resolve(away),
        home=_REGISTRY.resolve(home),
    )


def game_card(
    payload: BasketballGameCardPayload, *, away: str = "POR", home: str = "MIN", game: TeamGame | None = None
) -> ScoreboardCard[BasketballGameCardPayload]:
    """A game card: a final's kind is FINAL, anything else's LIVE_GAME."""
    final = payload.state.phase is BasketballPhase.FINAL
    contest = (
        game if game is not None else nba_game(away, home, status=_STATUS.get(payload.state.phase, GameStatus.LIVE))
    )
    key = f"{contest.id}:{'final' if final else 'live'}"
    return ScoreboardCard(
        id=CardId(key),
        kind=CardKind.FINAL if final else CardKind.LIVE_GAME,
        contest=contest,
        timing=DisplayTiming(available_at=T, min_display=DurationSeconds(5), max_display=DurationSeconds(30)),
        priority=CardPriority(band=DisplayPriority.FAVORITE, score=50.0),
        layout_support=FINAL_LAYOUT if final else GAME_LAYOUT,
        dedupe_key=DedupeKey(key),
        payload=payload,
    )


def pregame_card(
    payload: BasketballPregameCardPayload, *, away: str = "POR", home: str = "MIN"
) -> ScoreboardCard[BasketballPregameCardPayload]:
    contest = nba_game(away, home, status=_STATUS[payload.phase])
    key = f"{contest.id}:pregame"
    return ScoreboardCard(
        id=CardId(key),
        kind=CardKind.PREGAME,
        contest=contest,
        timing=DisplayTiming(available_at=T, min_display=DurationSeconds(5), max_display=DurationSeconds(30)),
        priority=CardPriority(band=DisplayPriority.FAVORITE, score=50.0),
        layout_support=PREGAME_LAYOUT,
        dedupe_key=DedupeKey(key),
        payload=payload,
    )


def side(
    score: int, timeouts: int | None, bonus: bool, periods: tuple[int, ...]
) -> BasketballSide:  # the study's order
    return BasketballSide(score=score, periods=periods, timeouts=timeouts, in_bonus=bonus)


def live(
    away: BasketballSide,
    home: BasketballSide,
    period: int,
    clock: int | None,
    *,
    home_win: float | None,
    records: tuple[WinLossRecord | None, WinLossRecord | None] = (None, None),
    bottom: BottomPanel = LineScorePanel(),
    run: ScoringRun | None = None,
    timeout: HomeAway | None = None,
    phase: BasketballPhase = LIVE,
    break_ends_at: datetime | None = None,
    fouls: tuple[int | None, int | None] = (None, None),
) -> BasketballGameCardPayload:
    """A game card's payload from the study's terms: the market's reading for the home side, the clock in tenths, and
    each team's fouls this period (None when unknown)."""
    state = BasketballGameState(
        phase=phase,
        period=period,
        away=away,
        home=home,
        clock=GameClock(clock) if clock is not None else None,
        timeout=timeout,
    )
    win = WinProbability(home=home_win, away=100.0 - home_win) if home_win is not None else None
    return BasketballGameCardPayload(
        state=state,
        records=BySide(*records),
        win_probability=win,
        bottom=bottom,
        run=run,
        break_ends_at=break_ends_at,
        fouls=BySide(*fouls),
    )


def caption(event: BasketballCaption, *players: PlayerLine) -> CaptionPanel:
    return CaptionPanel(caption=event, players=players)


# --- the specimens ------------------------------------------------------------------------------------------


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


_POR, _MIN = WinLossRecord(wins=6, losses=8), WinLossRecord(wins=9, losses=5)
_ORL, _BOS = WinLossRecord(wins=8, losses=6), WinLossRecord(wins=7, losses=7)
_DET, _GSW = WinLossRecord(wins=10, losses=4), WinLossRecord(wins=8, losses=7)
_DEN_LATE, _LAL_LATE = WinLossRecord(wins=41, losses=30), WinLossRecord(wins=44, losses=27)
_POR_MIN = (_POR, _MIN)

_P = player  # name, +/-, FGM, FGA, 3PM, 3PA, FTM, FTA, OREB, DREB, AST, STL, BLK, TOV, PF

# POR at MIN through Q3 7:18 (58-68), with each player's minutes so far.
POR_Q3 = (
    _P("T.Camara", 3, 3, 5, 2, 3, 0, 0, 1, 3, 1, 2, 1, 0, 2, minutes=22),
    _P("D.Avdija", -4, 6, 12, 2, 5, 2, 2, 1, 5, 4, 1, 0, 2, 2, minutes=24),
    _P("D.Clingan", -6, 3, 5, 0, 0, 0, 2, 3, 6, 1, 0, 2, 1, 3, minutes=19),
    _P("J.Grant", -8, 2, 7, 1, 3, 2, 2, 0, 2, 1, 0, 0, 1, 1, minutes=21),
    _P("S.Sharpe", -9, 5, 13, 2, 6, 2, 3, 0, 2, 1, 1, 0, 3, 2, minutes=23),
    _P("J.Holiday", -11, 3, 8, 1, 3, 0, 0, 1, 1, 5, 1, 0, 1, 2, minutes=17),
)
MIN_Q3 = (
    _P("A.Edwards", 15, 8, 15, 4, 9, 2, 2, 0, 4, 3, 1, 0, 2, 1, minutes=25),
    _P("R.Gobert", 12, 4, 5, 0, 0, 0, 1, 3, 7, 1, 0, 2, 1, 2, minutes=23),
    _P("J.Randle", 9, 4, 9, 1, 3, 3, 4, 1, 4, 4, 0, 0, 2, 3, minutes=22),
    _P("J.McDaniels", 7, 4, 7, 1, 2, 0, 0, 1, 2, 1, 2, 1, 0, 2, minutes=21),
    _P("N.Reid", 4, 4, 8, 2, 4, 1, 2, 1, 3, 2, 0, 1, 1, 1, minutes=14),
    _P("M.Conley", 3, 2, 4, 2, 3, 0, 0, 0, 1, 6, 1, 0, 0, 1, minutes=18),
)
# The same game at the half (51-59).
POR_HALF = (
    _P("D.Avdija", 2, 5, 9, 1, 3, 2, 2, 1, 4, 3, 1, 0, 1, 1, minutes=18),
    _P("T.Camara", -1, 3, 6, 2, 4, 0, 0, 1, 2, 1, 2, 1, 0, 2, minutes=17),
    _P("S.Sharpe", -6, 4, 10, 2, 5, 2, 2, 0, 2, 1, 0, 0, 2, 1, minutes=16),
    _P("D.Clingan", -7, 2, 3, 0, 0, 1, 2, 2, 5, 0, 0, 2, 1, 2, minutes=13),
    _P("J.Holiday", -9, 2, 6, 1, 3, 0, 0, 0, 1, 4, 1, 0, 1, 1, minutes=15),
    _P("J.Grant", -10, 3, 7, 1, 3, 1, 2, 0, 2, 1, 0, 0, 2, 1, minutes=17),
)
MIN_HALF = (
    _P("A.Edwards", 12, 7, 12, 4, 7, 3, 3, 0, 3, 2, 1, 0, 1, 1, minutes=18),
    _P("R.Gobert", 10, 3, 4, 0, 0, 0, 1, 2, 6, 1, 0, 2, 0, 1, minutes=17),
    _P("J.Randle", 7, 3, 7, 1, 2, 2, 2, 1, 3, 3, 0, 0, 2, 2, minutes=16),
    _P("N.Reid", 6, 3, 5, 1, 2, 1, 2, 1, 2, 1, 0, 1, 1, 1, minutes=10),
    _P("J.McDaniels", 4, 3, 5, 1, 2, 0, 0, 1, 2, 1, 2, 1, 0, 1, minutes=15),
    _P("M.Conley", 1, 2, 4, 2, 3, 2, 2, 0, 1, 5, 1, 0, 0, 0, minutes=14),
)
# ORL at BOS after the first quarter (20-17), each player's minutes so far.
ORL_Q1 = (
    _P("P.Banchero", 5, 3, 6, 0, 1, 2, 2, 0, 3, 1, 0, 0, 1, 0, minutes=10),
    _P("J.Suggs", 4, 1, 3, 1, 2, 0, 0, 0, 1, 1, 2, 0, 0, 1, minutes=10),
    _P("F.Wagner", 3, 2, 4, 1, 2, 0, 0, 0, 1, 2, 1, 0, 0, 1, minutes=9),
    _P("W.Carter", 2, 1, 2, 0, 0, 0, 0, 2, 2, 0, 0, 1, 0, 1, minutes=8),
    _P("K.Caldwell-Pope", 1, 1, 3, 0, 2, 0, 0, 0, 1, 0, 0, 0, 1, 0, minutes=9),
)
BOS_Q1 = (
    _P("K.Porzingis", -1, 1, 2, 0, 1, 0, 0, 1, 2, 0, 0, 1, 0, 2, minutes=8),
    _P("D.White", -2, 1, 3, 1, 3, 0, 0, 0, 1, 2, 0, 1, 0, 0, minutes=9),
    _P("J.Tatum", -3, 3, 7, 1, 4, 2, 2, 0, 3, 2, 0, 0, 1, 1, minutes=10),
    _P("J.Brown", -4, 1, 4, 0, 1, 1, 2, 0, 2, 0, 1, 0, 2, 1, minutes=10),
    _P("P.Pritchard", -5, 0, 2, 0, 1, 0, 0, 0, 1, 1, 0, 0, 1, 1, minutes=9),
)
# The final, 98-106. Plus-minus picks T.Camara (+1) for POR, not the top scorer, S.Sharpe (26).
POR_FINAL = (
    _P("D.Avdija", -6, 8, 13, 2, 5, 4, 5, 2, 7, 7, 1, 0, 3, 3),
    _P("S.Sharpe", -12, 9, 24, 4, 11, 4, 4, 0, 3, 2, 1, 0, 4, 2),
    _P("J.Holiday", -10, 6, 12, 3, 7, 0, 0, 0, 3, 6, 1, 0, 2, 2),
    _P("J.Grant", -9, 5, 11, 2, 6, 2, 2, 0, 4, 1, 0, 1, 1, 3),
    _P("D.Clingan", -2, 5, 7, 0, 0, 0, 2, 4, 8, 1, 0, 3, 1, 4),
    _P("T.Camara", 1, 4, 8, 3, 6, 0, 0, 1, 4, 2, 2, 1, 1, 3),
)
MIN_FINAL = (
    _P("A.Edwards", 11, 11, 20, 4, 9, 5, 6, 1, 6, 5, 2, 0, 3, 2),
    _P("R.Gobert", 14, 6, 7, 0, 0, 2, 3, 5, 10, 1, 1, 4, 1, 3),
    _P("J.Randle", 6, 6, 14, 1, 4, 5, 6, 1, 6, 5, 0, 0, 3, 3),
    _P("N.Reid", 4, 6, 11, 3, 6, 0, 0, 1, 4, 1, 1, 1, 1, 2),
    _P("J.McDaniels", 9, 5, 9, 2, 4, 0, 0, 1, 3, 2, 2, 1, 0, 3),
    _P("M.Conley", 8, 5, 9, 4, 7, 2, 2, 0, 2, 6, 1, 0, 1, 1),
)
# DET at GSW, 117-119 in double overtime.
DET_FINAL = (
    _P("C.Cunningham", -3, 12, 28, 3, 9, 7, 8, 1, 7, 11, 1, 0, 5, 3),
    _P("J.Duren", 2, 8, 10, 0, 0, 4, 6, 6, 11, 2, 1, 3, 2, 4),
    _P("A.Thompson", -1, 5, 9, 0, 1, 2, 4, 2, 5, 3, 3, 1, 1, 4),
    _P("T.Harris", -4, 6, 13, 2, 5, 2, 2, 1, 5, 2, 0, 0, 1, 2),
    _P("J.Ivey", -5, 7, 15, 2, 6, 2, 3, 0, 3, 3, 1, 0, 3, 3),
    _P("D.Robinson", 1, 6, 11, 5, 9, 0, 0, 0, 2, 1, 0, 0, 0, 2),
)
GSW_FINAL = (
    _P("S.Curry", 5, 13, 27, 7, 15, 5, 5, 0, 5, 6, 2, 0, 4, 2),
    _P("J.Butler", 7, 7, 13, 0, 1, 9, 11, 2, 6, 7, 3, 0, 2, 3),
    _P("D.Green", 4, 4, 8, 1, 4, 0, 0, 1, 8, 9, 2, 1, 3, 5),
    _P("B.Podziemski", -2, 5, 11, 2, 5, 2, 2, 1, 5, 3, 1, 0, 1, 2),
    _P("J.Kuminga", -1, 7, 14, 1, 3, 2, 4, 2, 4, 1, 0, 1, 2, 3),
    _P("M.Moody", 3, 6, 10, 4, 7, 2, 2, 0, 3, 1, 1, 0, 0, 2),
)
# POR at MIN in overtime, a foul-heavy game: the box score's second line at its widest, two-digit free throws made
# and tried on both sides (35-44 and 30-39), POR's 25 fouls and MIN's 35.
POR_OT = (
    _P("S.Sharpe", -3, 9, 21, 3, 9, 12, 14, 2, 4, 3, 2, 0, 3, 5),
    _P("D.Avdija", 2, 7, 15, 2, 5, 9, 11, 1, 6, 6, 1, 0, 2, 4),
    _P("D.Clingan", 4, 5, 8, 0, 0, 6, 8, 4, 9, 1, 0, 3, 1, 5),
    _P("J.Grant", -1, 4, 11, 2, 6, 4, 5, 0, 3, 1, 2, 0, 1, 4),
    _P("T.Camara", 1, 3, 7, 2, 4, 2, 3, 1, 4, 2, 1, 1, 1, 3),
    _P("J.Holiday", -3, 2, 9, 1, 4, 2, 3, 2, 2, 5, 1, 1, 2, 4),
)
MIN_OT = (
    _P("A.Edwards", 3, 8, 22, 4, 10, 10, 13, 3, 5, 4, 2, 1, 3, 5),
    _P("J.Randle", -1, 6, 15, 1, 4, 7, 9, 2, 6, 5, 2, 1, 2, 5),
    _P("R.Gobert", 5, 5, 7, 0, 0, 5, 6, 2, 9, 1, 1, 0, 1, 5),
    _P("J.McDaniels", 2, 4, 9, 1, 3, 4, 5, 2, 3, 2, 1, 0, 1, 5),
    _P("N.Reid", -2, 4, 9, 2, 5, 2, 3, 1, 2, 1, 1, 1, 1, 4),
    _P("M.Conley", 4, 3, 8, 3, 6, 2, 2, 1, 2, 6, 1, 0, 0, 4),
    _P("D.DiVincenzo", -1, 2, 6, 2, 5, 0, 1, 1, 2, 1, 1, 1, 1, 4),
    _P("J.Clark", 0, 0, 2, 0, 1, 0, 0, 1, 1, 0, 1, 0, 0, 3),
)


@dataclass(frozen=True)
class Specimen:
    """One card of the locked design: its file key, the card, the render clock, and the moments it's drawn at.

    ``moments`` are seconds since the card went up, one per frame: a lone frame is named ``key``, more ``key-a``,
    ``key-b`` and on. ``earlier`` are cards that went up before this one on the same turn, each with the second it
    went up; this card went up at ``up_at``. ``period_style`` is the board's. With a ``tick``, the card is also drawn
    every ``tick`` seconds on the way to each moment, as a board draws it, so a line that goes up partway into the
    card's time (a half's player) scrolls from when it went up.
    """

    key: str
    card: ScoreboardCard[Any]
    now: datetime
    profiles: frozenset[PanelProfile] = frozenset(ALL_PROFILES)
    moments: tuple[float, ...] = (1.0, 10.0)
    earlier: tuple[tuple[ScoreboardCard[Any], float], ...] = ()
    up_at: float = 0.0
    period_style: PeriodStyle = PeriodStyle.ORDINAL
    tick: float | None = None

    def frames(self) -> tuple[tuple[str, float], ...]:
        """Each frame's name and moment."""
        if len(self.moments) == 1:
            return ((self.key, self.moments[0]),)
        return tuple((f"{self.key}-{suffix}", moment) for suffix, moment in zip(ascii_lowercase, self.moments))


_NO_SINGLE = frozenset({QUAD, STACK})
_ONE = (1.0,)
_SECOND = (10.0,)  # a caption's second half alone, its players' lines
_COUNTS = (4.0,)  # the lanes' first turn to their counts

# A play held a whole turn turns to its players' lines for its second half, each as the read that told the play had
# it: a basket's scorer over its assister, or the headline over the one player's line.
_EDWARDS = _P("A.Edwards", 12, 9, 16, 4, 9, 6, 6, 0, 4, 3, 1, 0, 2, 1)
_REID = _P("N.Reid", 5, 4, 8, 2, 4, 1, 2, 1, 3, 6, 0, 1, 1, 1)
_REID_STEAL = _P("N.Reid", 5, 4, 8, 2, 4, 1, 2, 1, 3, 3, 2, 1, 1, 1)  # his second steal counted
_CLINGAN = _P("D.Clingan", -6, 3, 5, 0, 0, 0, 2, 3, 6, 1, 0, 2, 1, 4)  # his fourth foul counted
_CLINGAN_TO = _P("D.Clingan", -6, 3, 5, 0, 0, 0, 2, 3, 6, 1, 0, 2, 3, 3)  # his third turnover counted
_CLINGAN_OUT = _P("D.Clingan", -9, 3, 5, 0, 0, 0, 2, 3, 6, 1, 0, 2, 1, 6)  # his sixth foul: out of the game
_EDWARDS_AT_THE_LINE = _P("A.Edwards", 15, 8, 15, 4, 9, 6, 7, 0, 4, 3, 1, 0, 2, 1)  # his first free throw in
_EDWARDS_AND_ONE = _P("A.Edwards", 15, 9, 16, 4, 9, 7, 7, 0, 4, 3, 1, 0, 2, 1)  # the basket and its free throw
# Even players, whose plus-minus reads ±0: in a caption's second half, beside a signed one, and in the player lines.
_GRANT_EVEN = _P("J.Grant", 0, 2, 7, 1, 3, 2, 2, 0, 2, 1, 0, 0, 2, 3)  # 7 PTS, his third foul and second turnover
_CONLEY_DOWN = _P("M.Conley", -1, 2, 4, 2, 3, 0, 0, 0, 1, 6, 1, 0, 0, 1)
# Players just checked in, nothing recorded yet: one with his minutes known and a plus, one without and level.
_FRESH_IN = _P("J.Sochan", 3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, minutes=2)
_FRESH_UNKNOWN = _P("N.Reid", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
_POR_FINAL_EVEN = (*POR_FINAL[:5], _P("T.Camara", 0, 4, 8, 3, 6, 0, 0, 1, 4, 2, 2, 1, 1, 3))  # POR's best, level
# A player's stats most impactful to his plus-minus first: a plus whose steals lead his points, and a minus whose
# turnovers and fouls lead the points he scored.
_GRANT_STEALS = _P("J.Grant", 8, 4, 10, 1, 4, 0, 0, 0, 3, 2, 4, 0, 1, 2, minutes=31)  # 4 STL, then 9 PTS 4/10
_RANDLE_TURNOVERS = _P("J.Randle", -7, 6, 11, 1, 3, 3, 4, 1, 4, 4, 0, 0, 5, 3, minutes=29)  # 5 TO, 3 PF, 16 PTS
_STATS_HOME = side(70, 5, True, (26, 33, 11))


def _with_players(key: str, event: BasketballCaption, *players: PlayerLine, **changes: Any) -> Specimen:
    """A play held a whole turn, its words in the first half and its players' lines in the second."""
    payload = live(
        side(58, 4, False, (26, 25, 7)),
        _STATS_HOME,
        3,
        3610,
        home_win=86.0,
        records=(_POR, _MIN),
        bottom=caption(event, *players),
        fouls=(5, 3),
    )
    return Specimen(key, game_card(payload), _utc("2026-11-17T02:42:30Z"), profiles=_NO_SINGLE, **changes)


# POR at MIN at Q3 7:18: POR's count drops 5 to 4 with the clock stopped, the quarter's first timeout. Its first
# turn is the caption; the stat panels take the rest of the break.
_TO_AWAY = side(58, 4, False, (26, 25, 7))
_TO_HOME = side(68, 4, False, (26, 33, 9))
_TO_NOW = _utc("2026-11-17T02:35:30Z")


_HALF_NOW = _utc("2026-11-17T02:14:21Z")


def _halftime(bottom: BottomPanel = LineScorePanel()) -> ScoreboardCard[BasketballGameCardPayload]:
    payload = live(
        side(51, 5, False, (26, 25)),
        side(59, 4, True, (26, 33)),
        2,
        None,
        home_win=74.0,
        records=_POR_MIN,
        phase=BasketballPhase.HALFTIME,
        break_ends_at=_utc("2026-11-17T02:11:56Z") + timedelta(minutes=15),
        bottom=bottom,
    )
    return game_card(payload)


def _timeout(bottom: BottomPanel) -> ScoreboardCard[BasketballGameCardPayload]:
    payload = live(_TO_AWAY, _TO_HOME, 3, 4380, home_win=83.0, records=_POR_MIN, bottom=bottom, timeout=A, fouls=(2, 3))
    return game_card(payload)


# The play queue: the first read has both teams scoring; a second lands during the first play's 6 s with a foul and
# the free throws it gave. Plays within a read go away, then home.
_QUEUE_PLAYS: tuple[BasketballCaption, ...] = (
    FieldGoalMade(side=A, shooter="J.Grant", value=ShotValue.THREE, assister="J.Holiday"),
    FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO, assister="N.Reid"),
    PersonalFoul(side=A, player="D.Clingan", count=4),
    FreeThrows(side=H, shooter="A.Edwards", made=2, attempted=2, game_made=6, game_attempted=6),
)
_QUEUE_READS = (
    (side(68, 3, False, (26, 25, 17)), side(79, 4, True, (26, 33, 20)), 1300),
    (side(68, 3, False, (26, 25, 17)), side(81, 4, True, (26, 33, 22)), 1250),
)


def _queue_card(i: int) -> ScoreboardCard[BasketballGameCardPayload]:
    """Play ``i``: the first beside the first read's score, the rest beside the second's."""
    first = i == 1
    away, home, clock = _QUEUE_READS[0 if first else 1]
    bottom = caption(_QUEUE_PLAYS[i - 1])
    win = 88.0 if first else 89.0
    return game_card(live(away, home, 3, clock, home_win=win, records=_POR_MIN, bottom=bottom, fouls=(3, 2)))


def _queue(i: int) -> Specimen:
    """Play ``i`` a second after it went up, ``6 (i - 1)`` seconds into the turn: the turn's halves alternate."""
    up = 6.0 * (i - 1)
    earlier = tuple((_queue_card(j), 6.0 * (j - 1)) for j in range(1, i))
    return Specimen(
        f"live-queue-{i}",
        _queue_card(i),
        _utc("2026-11-17T02:52:08Z") + timedelta(seconds=up),
        moments=(up + 1.0,),
        earlier=earlier,
        up_at=up,
    )


_LATE_PERIODS = ((26, 25, 22, 25), (26, 33, 28, 11))  # POR at MIN, tied after four
_FINAL = live(
    side(98, 2, True, (26, 25, 22, 25)),
    side(106, 1, True, (26, 33, 28, 19)),
    4,
    None,
    home_win=None,
    records=(WinLossRecord(wins=6, losses=9), WinLossRecord(wins=10, losses=5)),
    phase=BasketballPhase.FINAL,
)
_FINAL_OT = live(
    side(117, None, False, (29, 24, 29, 22, 7, 6)),
    side(119, None, False, (25, 28, 25, 26, 7, 8)),
    6,
    None,
    home_win=None,
    records=(WinLossRecord(wins=10, losses=5), WinLossRecord(wins=9, losses=7)),
    phase=BasketballPhase.FINAL,
)


def _with_best(
    payload: BasketballGameCardPayload, away: Sequence[PlayerLine], home: Sequence[PlayerLine]
) -> BasketballGameCardPayload:
    return BasketballGameCardPayload(state=payload.state, records=payload.records, best=BestPlayers.of(away, home))


# The lanes' counts: a team whose fouls have the other side in the bonus, two-digit counts against 1xx scores (the
# widest a count reads), and counts not known (no players' lines).
_COUNTS_BONUS = live(
    side(88, 3, False, (24, 22, 25, 17)),
    side(92, 2, True, (22, 26, 24, 20)),
    4,
    3720,
    home_win=64.0,
    records=_POR_MIN,
    fouls=(6, 4),
)
_COUNTS_TEN_PLUS = live(
    side(108, 0, True, (28, 24, 26, 30)),
    side(111, 1, True, (25, 27, 24, 35)),
    4,
    314,
    home_win=83.0,
    records=(_DEN_LATE, _LAL_LATE),
    fouls=(10, 11),
)
_COUNTS_UNKNOWN = live(
    side(40, 6, False, (26, 14)), side(44, 5, False, (26, 18)), 2, 3000, home_win=60.0, records=_POR_MIN
)
_LINE_SCORE = live(
    side(58, 4, False, (26, 25, 7)),
    side(68, 5, False, (26, 33, 9)),
    3,
    3670,
    home_win=84.0,
    records=_POR_MIN,
    fouls=(2, 3),
)
_END_Q1 = live(
    side(20, 6, True, (20,)),
    side(17, 6, False, (17,)),
    1,
    None,
    home_win=41.0,
    records=(_ORL, _BOS),
    phase=BasketballPhase.END_OF_PERIOD,
    fouls=(3, 5),
)

# Both scores past 100, DEN at LAL late in a season: the lanes, a caption's two halves, a run, a period's end, the
# overtime and the final, so every board is seen with 1xx scores. DEN's ten fouls put LAL in the bonus.
_DEN_3 = side(108, 2, False, (28, 24, 30, 26))
_LAL_3 = side(112, 1, True, (25, 27, 31, 29))
_REAVES = _P("A.Reaves", 9, 8, 15, 3, 7, 5, 6, 0, 4, 5, 1, 0, 2, 2)  # 24 PTS 8/15 FG
_JAMES = _P("L.James", 11, 10, 18, 2, 5, 6, 8, 1, 7, 11, 2, 1, 3, 1)  # 28 PTS 11 AST


def _three_digit(bottom: BottomPanel = LineScorePanel(), **changes: Any) -> BasketballGameCardPayload:
    fields: dict[str, Any] = {"home_win": 71.0, "records": (_DEN_LATE, _LAL_LATE), "bottom": bottom, "fouls": (10, 4)}
    fields.update(changes)
    return live(_DEN_3, _LAL_3, 4, 2520, **fields)


_THREE_DIGIT_END = live(
    side(112, 2, False, (28, 24, 30, 30)),
    side(112, 1, True, (25, 27, 31, 29)),
    4,
    None,
    home_win=50.0,
    records=(_DEN_LATE, _LAL_LATE),
    phase=BasketballPhase.END_OF_PERIOD,
    fouls=(10, 4),
)
_THREE_DIGIT_OT = live(
    side(121, 1, False, (28, 24, 30, 30, 9)),
    side(119, 0, True, (25, 27, 31, 29, 7)),
    5,
    620,
    home_win=58.0,
    records=(_DEN_LATE, _LAL_LATE),
    fouls=(4, 2),
)
_THREE_DIGIT_FINAL = live(
    side(118, None, False, (28, 24, 30, 36)),
    side(114, None, False, (25, 27, 31, 31)),
    4,
    None,
    home_win=None,
    records=(WinLossRecord(wins=42, losses=30), WinLossRecord(wins=44, losses=28)),
    phase=BasketballPhase.FINAL,
)
_DEN_FINAL = (
    _P("J.Murray", 6, 12, 21, 4, 9, 6, 6, 0, 3, 7, 1, 0, 2, 2),
    _P("N.Jokic", 9, 13, 20, 1, 3, 4, 5, 4, 12, 14, 2, 1, 4, 3),
)
_LAL_FINAL = (_JAMES, _REAVES)


def _three(key: str, payload: BasketballGameCardPayload, **changes: Any) -> Specimen:
    return Specimen(key, game_card(payload, away="DEN", home="LAL"), _utc("2026-03-20T04:20:00Z"), **changes)


# Names too long for the stack's line beside their plus-minus, which scroll left of it while it holds at the right
# edge: MIL at HOU's player lines in Q3, and MIL at OKC's final. Each is drawn as a board draws it, every half second,
# so a half's player scrolls from when he went up.
_LONG_TICK = 0.5
_ANTETOKOUNMPO = _P("G.Antetokounmpo", 4, 11, 19, 1, 3, 8, 11, 3, 9, 6, 1, 1, 3, 3, minutes=29)  # 31 PTS 11/19 FG
_FINNEY_SMITH = _P("D.Finney-Smith", 0, 3, 7, 3, 6, 0, 0, 0, 4, 1, 1, 0, 0, 2, minutes=24)  # 9 PTS 3/7 FG
_LONG_LINES = live(
    side(71, 4, False, (24, 28, 19)),
    side(76, 3, True, (27, 26, 23)),
    3,
    2950,
    home_win=62.0,
    records=(WinLossRecord(wins=9, losses=7), WinLossRecord(wins=11, losses=5)),
    bottom=PlayerLinesPanel(rank=0, players=BySide(_ANTETOKOUNMPO, _FINNEY_SMITH)),
    fouls=(3, 4),
)
_LONG_FINAL = _with_best(
    live(
        side(109, None, False, (27, 29, 26, 27)),
        side(118, None, False, (31, 28, 30, 29)),
        4,
        None,
        home_win=None,
        records=(WinLossRecord(wins=9, losses=8), WinLossRecord(wins=15, losses=2)),
        phase=BasketballPhase.FINAL,
    ),
    (_P("G.Antetokounmpo", -3, 13, 22, 1, 4, 7, 12, 4, 10, 8, 1, 2, 4, 3),),  # 34 PTS 14 REB 8 AST
    (_P("S.Gilgeous-Alexander", 12, 12, 21, 2, 5, 9, 10, 0, 5, 7, 2, 1, 2, 2),),  # 35 PTS 7 AST 5 REB
)

_ORL_BOS_RANKS = BySide[StandingRanks | None](
    StandingRanks(conference=6, division=2), StandingRanks(conference=9, division=3)
)
_ORL_BOS = BySide[WinLossRecord | None](_ORL, _BOS)
_PREGAME_TIP = _utc("2026-11-17T01:00:00Z")
_BEFORE_TIP = timedelta(hours=1, minutes=23)


def _quad_pregame(key: str, now: datetime, *, away: str = "POR", home: str = "MIN", **changes: Any) -> Specimen:
    """A quad-only pregame: POR at MIN at 6:00 PM with odds, records and standings, but for ``changes``."""
    values: dict[str, Any] = {
        "phase": BasketballPhase.SCHEDULED,
        "tip": _PREGAME_TIP,
        "records": BySide(_POR, _MIN),
        "ranks": BySide[StandingRanks | None](
            StandingRanks(conference=11, division=4), StandingRanks(conference=5, division=2)
        ),
        "line": FavoriteLine(favorite=H, moneyline=-265, spread=-6.5),
    }
    payload = BasketballPregameCardPayload(**{**values, **changes})
    return Specimen(key, pregame_card(payload, away=away, home=home), now, profiles=frozenset({QUAD}), moments=_ONE)


# The quad's pregame at its edges: the tip inside a minute; on another day; no odds; the longest line against the
# widest time, a noon tip; the widest records a season reaches; and the longest standings, beside three-digit records.
_NOON_TIP = _utc("2026-11-17T19:00:00Z")
_QUAD_PREGAMES = (
    _quad_pregame("pregame-soon", _PREGAME_TIP - timedelta(seconds=30)),
    _quad_pregame("pregame-another-day", _PREGAME_TIP - _BEFORE_TIP, tip=_utc("2026-11-21T01:00:00Z")),
    _quad_pregame("pregame-no-odds", _PREGAME_TIP - _BEFORE_TIP, line=None),
    _quad_pregame(
        "pregame-long-odds",
        _NOON_TIP - _BEFORE_TIP,
        tip=_NOON_TIP,
        line=FavoriteLine(favorite=H, moneyline=-650, spread=-12.5),
    ),
    _quad_pregame(
        "pregame-wide-records",
        _PREGAME_TIP - _BEFORE_TIP,
        away="DEN",
        home="LAL",
        records=BySide(_DEN_LATE, _LAL_LATE),
        ranks=BySide[StandingRanks | None](
            StandingRanks(conference=6, division=3), StandingRanks(conference=4, division=2)
        ),
        line=FavoriteLine(favorite=H, moneyline=-150, spread=-3.5),
    ),
    _quad_pregame(
        "pregame-long-standings",
        _PREGAME_TIP - _BEFORE_TIP,
        away="SAC",
        home="WAS",
        records=BySide(WinLossRecord(wins=3, losses=12), WinLossRecord(wins=2, losses=13)),
        ranks=BySide[StandingRanks | None](
            StandingRanks(conference=15, division=5), StandingRanks(conference=15, division=5)
        ),
        line=FavoriteLine(favorite=A, moneyline=-120, spread=-1.5),
    ),
)

SPECIMENS: tuple[Specimen, ...] = (
    Specimen(
        "pregame",
        pregame_card(
            BasketballPregameCardPayload(
                phase=BasketballPhase.SCHEDULED,
                tip=_PREGAME_TIP,
                records=BySide(_POR, _MIN),
                ranks=BySide[StandingRanks | None](
                    StandingRanks(conference=11, division=4), StandingRanks(conference=5, division=2)
                ),
                line=FavoriteLine(favorite=H, moneyline=-265, spread=-6.5),
            )
        ),
        _PREGAME_TIP - timedelta(hours=1, minutes=23),
        moments=_ONE,
    ),
    Specimen(  # a Pacific club at a Central one: the one-word divisions cut short with a period, as the Atlantic is
        "pregame-divisions",
        pregame_card(
            BasketballPregameCardPayload(
                phase=BasketballPhase.SCHEDULED,
                tip=_PREGAME_TIP,
                records=BySide(WinLossRecord(wins=9, losses=6), WinLossRecord(wins=7, losses=8)),
                ranks=BySide[StandingRanks | None](
                    StandingRanks(conference=5, division=2), StandingRanks(conference=9, division=3)
                ),
                line=FavoriteLine(favorite=A, moneyline=-140, spread=-2.5),
            ),
            away="LAL",
            home="CHI",
        ),
        _PREGAME_TIP - timedelta(hours=1, minutes=23),
        moments=_ONE,
    ),
    Specimen(
        "pregame-postponed-new-tip",
        pregame_card(
            BasketballPregameCardPayload(
                phase=BasketballPhase.POSTPONED,
                tip=_utc("2026-11-17T19:00:00Z"),
                records=_ORL_BOS,
                ranks=_ORL_BOS_RANKS,
            ),
            away="ORL",
            home="BOS",
        ),
        _utc("2026-11-16T23:37:00Z"),
        moments=_ONE,
    ),
    Specimen(
        "postponed-tbd",
        pregame_card(
            BasketballPregameCardPayload(
                phase=BasketballPhase.POSTPONED, tip=None, records=_ORL_BOS, ranks=_ORL_BOS_RANKS
            ),
            away="ORL",
            home="BOS",
        ),
        _utc("2026-11-16T23:37:00Z"),
        moments=_ONE,
    ),
    *_QUAD_PREGAMES,
    Specimen("live-line-score", game_card(_LINE_SCORE), T),
    # MIN's score just rose, its play not yet captioned: green from the rise, over the line score, on every board; and
    # over a panel left blank, a play that went stale against it cleared.
    Specimen("live-just-scored", game_card(replace(_LINE_SCORE, just_scored=BySide(False, True))), T, moments=_ONE),
    Specimen(
        "live-stale-cleared",
        game_card(replace(_LINE_SCORE, bottom=BlankPanel(), just_scored=BySide(False, True))),
        T,
        profiles=_NO_SINGLE,
        moments=_ONE,
    ),
    # The detail scrolls on the stack, so its second half is drawn where the line is back at its head: 31 s in,
    # the second half of the card's third turn.
    Specimen(
        "live-caption",
        game_card(
            live(
                side(54, 5, False, (26, 25, 3)),
                side(62, 4, False, (26, 33, 3)),
                3,
                5820,
                home_win=79.0,
                records=_POR_MIN,
                bottom=caption(FieldGoalMade(side=A, shooter="S.Sharpe", value=ShotValue.THREE, assister="D.Avdija")),
                fouls=(1, 1),
            )
        ),
        _utc("2026-11-17T02:30:29Z"),
        moments=(1.0, 31.0),
    ),
    *(_queue(i) for i in range(1, 5)),
    Specimen("live-timeout", _timeout(caption(TimeoutTaken(side=A, left=4))), _TO_NOW),
    Specimen("live-box-score", _timeout(TeamBoxPanel.of(POR_Q3, MIN_Q3)), _TO_NOW, profiles=_NO_SINGLE),
    # The box score's second line, its next turn: the fouls, free throws, offensive rebounds, steals and blocks.
    Specimen(
        "live-box-score-2", _timeout(TeamBoxPanel.of(POR_Q3, MIN_Q3, BoxLine.SECOND)), _TO_NOW, profiles=_NO_SINGLE
    ),
    # Its widest: two-digit free throws made and tried on both sides, under three-digit scores in overtime.
    Specimen(
        "overtime-box-score-2",
        game_card(
            live(
                side(105, 2, False, (*_LATE_PERIODS[0], 7)),
                side(107, 1, True, (*_LATE_PERIODS[1], 9)),
                5,
                1360,
                home_win=71.0,
                records=_POR_MIN,
                bottom=TeamBoxPanel.of(POR_OT, MIN_OT, BoxLine.SECOND),
                fouls=(4, 2),
            )
        ),
        _utc("2026-11-17T03:52:00Z"),
        profiles=_NO_SINGLE,
        moments=_ONE,
    ),
    # The player lines scroll: their first half at the head, their second 11.5 s in, where a long line holds at its
    # tail and a shorter one has already started over from its head.
    Specimen(
        "live-player-lines",
        _timeout(PlayerLinesPanel.ranked(0, POR_Q3, MIN_Q3)),
        _TO_NOW,
        profiles=_NO_SINGLE,
        moments=(1.0, 11.5),
    ),
    Specimen(
        "live-player-lines-next",
        _timeout(PlayerLinesPanel.ranked(1, POR_Q3, MIN_Q3)),
        _TO_NOW,
        profiles=_NO_SINGLE,
        moments=(1.0, 11.5),
    ),
    # Holiday, POR's largest plus-minus, has fouled out and his foul-out has had its turn: the live duel's first
    # showing goes to Sharpe, next in line.
    Specimen(
        "live-player-lines-fouled-out",
        _timeout(PlayerLinesPanel.ranked(0, POR_Q3[:5], MIN_Q3)),
        _TO_NOW,
        profiles=_NO_SINGLE,
        moments=(1.0, 11.5),
    ),
    Specimen(
        "live-player-lines-impact",
        _timeout(PlayerLinesPanel(rank=2, players=BySide(_GRANT_STEALS, _RANDLE_TURNOVERS))),
        _TO_NOW,
        profiles=_NO_SINGLE,
        moments=(1.0, 11.5),
    ),
    Specimen(
        "live-even-player-lines",
        _timeout(PlayerLinesPanel(rank=3, players=BySide(_GRANT_EVEN, _CONLEY_DOWN))),
        _TO_NOW,
        profiles=_NO_SINGLE,
    ),
    Specimen(
        "live-fresh-player-lines",
        _timeout(PlayerLinesPanel(rank=4, players=BySide(_FRESH_IN, _FRESH_UNKNOWN))),
        _TO_NOW,
        profiles=_NO_SINGLE,
    ),
    # The stack's long names, each half's at its head, partway and at its tail (or as far as its half takes it).
    Specimen(
        "live-long-names",
        game_card(_LONG_LINES, away="MIL", home="HOU"),
        _utc("2026-11-30T02:31:00Z"),
        profiles=frozenset({STACK}),
        moments=(1.0, 3.0, 5.0, 7.0, 9.25, 11.0),
        tick=_LONG_TICK,
    ),
    Specimen(
        "live-challenge",
        game_card(
            live(
                side(58, 4, False, (26, 25, 7)),
                side(73, 5, False, (26, 33, 14)),
                3,
                3060,
                home_win=88.0,
                records=_POR_MIN,
                bottom=caption(
                    ChallengeWon(side=A, change=PlayerCallChange(change=CallChange.FOUL_TO_BLOCK, player="T.Camara"))
                ),
                fouls=(3, 3),
            )
        ),
        _utc("2026-11-17T02:44:30Z"),
        profiles=_NO_SINGLE,
    ),
    Specimen(
        "live-reversal",
        game_card(
            live(
                side(47, 5, False, (26, 21)),
                side(50, 4, False, (26, 24)),
                2,
                2200,
                home_win=61.0,
                records=_POR_MIN,
                bottom=caption(CallReversed(change=PlayerCallChange(change=CallChange.FOUL_OFF, player="J.Randle"))),
                fouls=(2, 2),
            )
        ),
        _utc("2026-11-17T02:05:40Z"),
        profiles=_NO_SINGLE,
    ),
    # A free throw as it lands: its made tone turns the single's home score green. The next, missed, is the widest
    # free-throw headline the quad draws.
    Specimen(
        "live-free-throw",
        game_card(
            live(
                side(58, 4, False, (26, 25, 7)),
                side(69, 5, True, (26, 33, 10)),
                3,
                3610,
                home_win=85.0,
                records=_POR_MIN,
                bottom=caption(
                    FreeThrow(side=H, shooter="A.Edwards", place=1, made=True, game_made=6, game_attempted=7)
                ),
                fouls=(5, 3),
            )
        ),
        _utc("2026-11-17T02:41:10Z"),
    ),
    Specimen(
        "live-free-throw-queued",
        game_card(
            live(
                side(58, 4, False, (26, 25, 7)),
                side(69, 5, True, (26, 33, 10)),
                3,
                3610,
                home_win=85.0,
                records=_POR_MIN,
                bottom=caption(
                    FreeThrow(side=H, shooter="A.Edwards", place=2, made=False, game_made=6, game_attempted=8)
                ),
                fouls=(5, 3),
            )
        ),
        _utc("2026-11-17T02:41:31Z"),
        profiles=_NO_SINGLE,
    ),
    # A technical, seen through its free throw: the side charged in the headline, the shooter under it. Its alert
    # tone leaves the single's scores as they are.
    Specimen(
        "live-technical",
        game_card(
            live(
                side(58, 4, False, (26, 25, 7)),
                side(70, 5, True, (26, 33, 11)),
                3,
                3610,
                home_win=86.0,
                records=_POR_MIN,
                bottom=caption(TechnicalFoul(side=A, shooter="A.Edwards", made=True, game_made=7, game_attempted=8)),
                fouls=(5, 3),
            )
        ),
        _utc("2026-11-17T02:42:02Z"),
    ),
    _with_players(
        "live-assisted-stats",
        FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO, assister="N.Reid"),
        _EDWARDS,
        _REID,
    ),
    _with_players("live-foul-stats", PersonalFoul(side=A, player="D.Clingan", count=4), _CLINGAN),
    # A sixth foul: the player fouls out, a whole turn, his line with its six fouls for the second half. The single
    # has no panel, so it shows the live card as ever, POR's fouls in its lane's counts.
    Specimen(
        "live-foul-out",
        game_card(
            live(
                side(58, 4, False, (26, 25, 7)),
                _STATS_HOME,
                3,
                3610,
                home_win=86.0,
                records=_POR_MIN,
                bottom=caption(FoulOut(side=A, player="D.Clingan"), _CLINGAN_OUT),
                fouls=(5, 3),
            )
        ),
        _utc("2026-11-17T02:42:30Z"),
    ),
    _with_players(
        "live-free-throw-stats",
        FreeThrow(side=H, shooter="A.Edwards", place=1, made=True, game_made=6, game_attempted=7),
        _EDWARDS_AT_THE_LINE,
    ),
    _with_players("live-steal-stats", Turnover(side=H, player="D.Clingan", stealer="N.Reid"), _REID_STEAL, _CLINGAN_TO),
    _with_players("live-turnover-stats", Turnover(side=A, player="D.Clingan"), _CLINGAN_TO),
    # An and-one: the basket with the foul it drew, its headline's GOOD given over to + FOUL; the scorer, green,
    # over the fouler, red, for the second half.
    _with_players(
        "live-and-one",
        FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO, assister="N.Reid", fouler="D.Clingan"),
        _EDWARDS,
        _CLINGAN,
    ),
    _with_players(
        "live-and-one-stats",
        FreeThrows(side=H, shooter="A.Edwards", made=1, attempted=1, game_made=7, game_attempted=7),
        _EDWARDS_AND_ONE,
    ),
    _with_players(
        "live-even-foul-stats", PersonalFoul(side=A, player="J.Grant", count=3), _GRANT_EVEN, moments=_SECOND
    ),
    _with_players(
        "live-even-steal-stats",
        Turnover(side=H, player="J.Grant", stealer="N.Reid"),
        _REID_STEAL,
        _GRANT_EVEN,
        moments=_SECOND,
    ),
    Specimen(
        "live-run",
        game_card(
            live(
                side(45, 5, False, (26, 19)),
                side(48, 4, False, (26, 22)),
                2,
                2930,
                home_win=58.0,
                records=_POR_MIN,
                run=ScoringRun(team=H, scored=7, allowed=0, span_seconds=88),
                fouls=(2, 3),
            )
        ),
        _utc("2026-11-17T02:01:04Z"),
        profiles=_NO_SINGLE,
    ),
    Specimen(
        "live-bonus",
        game_card(
            live(
                side(49, 5, False, (26, 23)),
                side(52, 4, True, (26, 26)),
                2,
                1400,
                home_win=63.0,
                records=_POR_MIN,
                fouls=(5, 3),
            )
        ),
        _utc("2026-11-17T02:08:09Z"),
    ),
    Specimen(
        "live-late-close",
        game_card(
            live(
                side(98, 1, True, _LATE_PERIODS[0]),
                side(98, 2, True, _LATE_PERIODS[1]),
                4,
                482,
                home_win=56.0,
                records=_POR_MIN,
                fouls=(6, 5),
            )
        ),
        _utc("2026-11-17T03:40:00Z"),
    ),
    Specimen(
        "late-season-two-digits",
        game_card(
            live(
                side(74, 3, False, (28, 24, 22)),
                side(71, 4, True, (25, 27, 19)),
                3,
                2520,
                home_win=48.0,
                records=(_DEN_LATE, _LAL_LATE),
                fouls=(5, 2),
            ),
            away="DEN",
            home="LAL",
        ),
        _utc("2026-03-20T03:31:00Z"),
    ),
    Specimen(
        "late-season-three-digits",
        game_card(
            live(
                side(104, 1, True, (28, 24, 26, 26)),
                side(101, 2, True, (25, 27, 24, 25)),
                4,
                620,
                home_win=39.0,
                records=(_DEN_LATE, _LAL_LATE),
                fouls=(6, 5),
            ),
            away="DEN",
            home="LAL",
        ),
        _utc("2026-03-20T04:12:00Z"),
    ),
    Specimen("end-q1", game_card(_END_Q1, away="ORL", home="BOS"), _utc("2026-11-17T00:36:46Z")),
    # Every break rotates as the half does: a quarter's end, its box score and its players.
    Specimen(
        "end-q1-box-score",
        game_card(replace(_END_Q1, bottom=TeamBoxPanel.of(ORL_Q1, BOS_Q1)), away="ORL", home="BOS"),
        _utc("2026-11-17T00:36:46Z"),
        profiles=_NO_SINGLE,
        moments=_ONE,
    ),
    Specimen(
        "end-q1-player-lines",
        game_card(replace(_END_Q1, bottom=PlayerLinesPanel.ranked(0, ORL_Q1, BOS_Q1)), away="ORL", home="BOS"),
        _utc("2026-11-17T00:36:46Z"),
        profiles=_NO_SINGLE,
        moments=(1.0, 11.5),
    ),
    Specimen(
        "overtime",
        game_card(
            live(
                side(105, 2, False, (*_LATE_PERIODS[0], 7)),
                side(107, 1, True, (*_LATE_PERIODS[1], 9)),
                5,
                1360,
                home_win=71.0,
                records=_POR_MIN,
                fouls=(4, 2),
            )
        ),
        _utc("2026-11-17T03:52:00Z"),
    ),
    Specimen(
        "double-overtime",
        game_card(
            live(
                side(113, 1, True, (29, 24, 29, 22, 7, 2)),
                side(115, 0, True, (25, 28, 25, 26, 7, 4)),
                6,
                650,
                home_win=66.0,
                records=(_DET, _GSW),
                fouls=(4, 5),
            ),
            away="DET",
            home="GSW",
        ),
        _utc("2026-11-17T04:30:00Z"),
    ),
    Specimen("halftime", _halftime(), _HALF_NOW, moments=_ONE),
    # The rotation runs on through the break: the box scores, then the players, each a whole turn.
    Specimen("halftime-box-score", _halftime(TeamBoxPanel.of(POR_HALF, MIN_HALF)), _HALF_NOW, profiles=_NO_SINGLE),
    Specimen(
        "halftime-player-lines",
        _halftime(PlayerLinesPanel.ranked(0, POR_HALF, MIN_HALF)),
        _HALF_NOW,
        profiles=_NO_SINGLE,
        moments=(1.0, 11.5),
    ),
    # The stack's final shows the winner's best player, then the loser's; the others name the teams all turn.
    Specimen(
        "final",
        game_card(_with_best(_FINAL, POR_FINAL, MIN_FINAL)),
        _utc("2026-11-17T03:56:15Z"),
        profiles=frozenset({STACK}),
    ),
    Specimen(
        "final",
        game_card(_with_best(_FINAL, POR_FINAL, MIN_FINAL)),
        _utc("2026-11-17T03:56:15Z"),
        profiles=frozenset({QUAD, SINGLE}),
        moments=_ONE,
    ),
    # A final rotates as any break does, after its line score (the stack's best players): its box score, its players.
    Specimen(
        "final-box-score",
        game_card(replace(_with_best(_FINAL, POR_FINAL, MIN_FINAL), bottom=TeamBoxPanel.of(POR_FINAL, MIN_FINAL))),
        _utc("2026-11-17T03:56:15Z"),
        profiles=_NO_SINGLE,
        moments=_ONE,
    ),
    Specimen(
        "final-box-score-2",
        game_card(
            replace(
                _with_best(_FINAL, POR_FINAL, MIN_FINAL), bottom=TeamBoxPanel.of(POR_FINAL, MIN_FINAL, BoxLine.SECOND)
            )
        ),
        _utc("2026-11-17T03:56:15Z"),
        profiles=_NO_SINGLE,
        moments=_ONE,
    ),
    Specimen(
        "final-player-lines",
        game_card(
            replace(_with_best(_FINAL, POR_FINAL, MIN_FINAL), bottom=PlayerLinesPanel.ranked(0, POR_FINAL, MIN_FINAL))
        ),
        _utc("2026-11-17T03:56:15Z"),
        profiles=_NO_SINGLE,
        moments=(1.0, 11.5),
    ),
    Specimen(
        "final-overtime",
        game_card(_with_best(_FINAL_OT, DET_FINAL, GSW_FINAL), away="DET", home="GSW"),
        _utc("2026-11-17T04:40:00Z"),
        profiles=frozenset({STACK}),
    ),
    Specimen(
        "final-overtime",
        game_card(_with_best(_FINAL_OT, DET_FINAL, GSW_FINAL), away="DET", home="GSW"),
        _utc("2026-11-17T04:40:00Z"),
        profiles=frozenset({QUAD, SINGLE}),
        moments=_ONE,
    ),
    Specimen(  # the loser's best player level: the stack's second half
        "final-even",
        game_card(_with_best(_FINAL, _POR_FINAL_EVEN, MIN_FINAL)),
        _utc("2026-11-17T03:56:15Z"),
        profiles=frozenset({STACK}),
        moments=_SECOND,
    ),
    Specimen(
        "final-long-names",
        game_card(_LONG_FINAL, away="MIL", home="OKC"),
        _utc("2026-11-30T04:52:00Z"),
        profiles=frozenset({STACK}),
        moments=(1.0, 3.5, 5.5, 7.0, 9.5, 11.0),
        tick=_LONG_TICK,
    ),
    _three("three-digit-live", _three_digit()),
    _three(
        "three-digit-caption",
        _three_digit(
            caption(
                FieldGoalMade(side=H, shooter="A.Reaves", value=ShotValue.THREE, assister="L.James"), _REAVES, _JAMES
            )
        ),
    ),
    _three(
        "three-digit-run",
        _three_digit(run=ScoringRun(team=H, scored=10, allowed=0, span_seconds=161)),
        profiles=_NO_SINGLE,
    ),
    _three("three-digit-end-4th", _THREE_DIGIT_END),
    _three("three-digit-overtime", _THREE_DIGIT_OT),
    _three(
        "three-digit-final",
        _with_best(_THREE_DIGIT_FINAL, _DEN_FINAL, _LAL_FINAL),
        profiles=frozenset({STACK}),
    ),
    _three(
        "three-digit-final",
        _with_best(_THREE_DIGIT_FINAL, _DEN_FINAL, _LAL_FINAL),
        profiles=frozenset({QUAD, SINGLE}),
        moments=_ONE,
    ),
    Specimen("counts-bonus", game_card(_COUNTS_BONUS), _utc("2026-11-17T03:31:00Z"), moments=_COUNTS),
    Specimen(
        "counts-ten-plus",
        game_card(_COUNTS_TEN_PLUS, away="DEN", home="LAL"),
        _utc("2026-03-20T04:20:00Z"),
        moments=_COUNTS,
    ),
    Specimen("counts-unknown", game_card(_COUNTS_UNKNOWN), _utc("2026-11-17T02:04:00Z"), moments=_COUNTS),
    # The period as four quarter pips, the board's other style, with a break's words as they were.
    Specimen("pips-live", game_card(_LINE_SCORE), T, moments=_ONE, period_style=PeriodStyle.PIPS),
    Specimen(
        "pips-end-q1",
        game_card(_END_Q1, away="ORL", home="BOS"),
        _utc("2026-11-17T00:36:46Z"),
        moments=_ONE,
        period_style=PeriodStyle.PIPS,
    ),
)
