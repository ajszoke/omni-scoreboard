"""NBA's reads into TV-safe cards: the pregame card with its records and ranks, the live card from the newest state to
clear the delay with its panel's captions staged and confirmed, the slate alone without the players' lines, staleness
and a catch-up, the final with its best players and the night's result in its records, and what the policy reads."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from omni.app.nba_feeds import NbaReading, SeasonResults
from omni.app.nba_fouls_store import FoulKeeper
from omni.app.nba_pipeline import LiveBasketballPipeline, NbaCardPolicy
from omni.app.pipeline import MeterReading, PipelineResult
from omni.cards.base import CardKind, ScoreboardCard
from omni.cards.basketball import (
    BasketballGameCardPayload,
    BasketballPregameCardPayload,
    BottomPanel,
    BoxLine,
    CaptionPanel,
    LineScorePanel,
    PlayerLinesPanel,
    TeamBoxPanel,
)
from omni.core.clock import ClockReading, FakeClock, MonotonicTime
from omni.core.colors import RGBColor
from omni.core.enum import DisplayPriority, GameStatus, HomeAway, League, PanelProfile, SeasonStage
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinLossRecord, WinProbability
from omni.domain.basketball import (
    BySide,
    FavoriteLine,
    BasketballGameState,
    BasketballPhase,
    BasketballSide,
    GameClock,
    PlayerLine,
    ScoringRun,
    StandingRanks,
)
from omni.domain.basketball_reads import LinesRead, PlayerKey, RosterLine, SlateRead
from omni.domain.breaks import BreakKind
from omni.domain.contest import TeamGame
from omni.events.basketball import FieldGoalMade, FoulOut, FreeThrow, ShotValue, TimeoutTaken, scoring_side
from omni.panels.geometry import geometry_for
from omni.policy.leverage import ModelStatus
from omni.preferences.favorites import Favorites
from omni.providers.balldontlie import BALLDONTLIE_SOURCE, CupStage, FeedStatus, Pregame, SlateGame
from omni.providers.nba_standings import GameResult
from omni.providers.nba_teams import NbaTeamRegistry
from omni.queue.delay_policy import DelayPolicy
from omni.queue.scheduler import InterleavedCardQueue
from omni.renderers.canvas import RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.live_basketball import _GREEN as GREEN
from omni.renderers.live_basketball import _WHITE as WHITE
from omni.renderers.live_basketball import LiveBasketballRenderer
from omni.tower.interruption import Interruption, InterruptionReason
from tests.basketball_fixtures import player

S = timedelta(seconds=1)
A, H = HomeAway.AWAY, HomeAway.HOME
T0 = datetime(2026, 11, 19, 3, 0, tzinfo=timezone.utc)
REGISTRY = NbaTeamRegistry.default()
LAG = DurationSeconds(30)
LIVE, FINAL = BasketballPhase.LIVE, BasketballPhase.FINAL


def _game(game_id: int = 1, away: str = "UTA", home: str = "LAL", **changes: Any) -> TeamGame:
    fields: dict[str, Any] = {
        "id": LeagueScopedId(League.NBA, BALLDONTLIE_SOURCE, str(game_id)),
        "league": League.NBA,
        "status": GameStatus.LIVE,
        "scheduled_start": T0,
        "away": REGISTRY.resolve(away),
        "home": REGISTRY.resolve(home),
        "stage": SeasonStage.REGULAR,
    }
    fields.update(changes)
    return TeamGame(**fields)


def _state(
    phase: BasketballPhase = LIVE,
    period: int = 1,
    clock: int | None = 6000,
    scores: tuple[int, int] = (10, 8),
    timeouts: tuple[int, int] = (7, 7),
) -> BasketballGameState:
    periods = (scores[0],) if period == 1 else (scores[0] - 4 * (period - 1),) + (1,) * (period - 1)
    home_periods = (scores[1],) if period == 1 else (scores[1] - 4 * (period - 1),) + (1,) * (period - 1)
    return BasketballGameState(
        phase=phase,
        period=period,
        away=BasketballSide(score=scores[0], periods=periods, timeouts=timeouts[0]),
        home=BasketballSide(score=scores[1], periods=home_periods, timeouts=timeouts[1]),
        clock=GameClock(clock) if clock is not None else None,
    )


def _line(name: str, fgm: int, plus_minus: int = 0, fouls: int = 0) -> PlayerLine:
    return player(name, plus_minus, fgm, fgm + 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, fouls)


@dataclass(slots=True)
class _Feeds:
    """NBA's feeds as a fake: each game's slate row, its reads waiting, its newest, the season, and the lines' state."""

    clock: FakeClock
    lines: bool = True
    rows: dict[LeagueScopedId, SlateGame] = field(default_factory=dict)
    waiting: dict[LeagueScopedId, list[NbaReading]] = field(default_factory=dict)
    newest: dict[LeagueScopedId, NbaReading] = field(default_factory=dict)
    results: SeasonResults | None = None
    odds: FavoriteLine | None = None
    market: list[MeterReading] = field(default_factory=list)  # the market's readings, as they arrived
    again: list[LeagueScopedId] = field(default_factory=list)  # each game the pipeline asked to be read again

    def take(self, game: TeamGame) -> list[NbaReading]:
        return self.waiting.pop(game.id, [])

    def read_again(self, games: Collection[LeagueScopedId]) -> None:
        self.again.extend(games)

    def latest(self, game: TeamGame) -> NbaReading | None:
        return self.newest.get(game.id)

    def slate_game(self, game: TeamGame) -> SlateGame | None:
        return self.rows.get(game.id)

    def season(self) -> SeasonResults | None:
        return self.results

    def line(self, game: TeamGame) -> FavoriteLine | None:
        return self.odds

    def win_probability(self, game: TeamGame, as_of: ClockReading) -> MeterReading | None:
        arrived = [reading for reading in self.market if reading.received.monotonic <= as_of.monotonic]
        return arrived[-1] if arrived else None


class _Board:
    """The pipeline over the fake feeds, a queue and a fake clock; reads pushed as they'd arrive."""

    def __init__(
        self,
        *,
        lines: bool = True,
        favorites: Favorites = Favorites(),
        lag: DurationSeconds = LAG,
        fouls: FoulKeeper | None = None,
        start: datetime = T0,
    ) -> None:
        self.clock = FakeClock(start)
        self.feeds = _Feeds(self.clock, lines=lines)
        self.queue = InterleavedCardQueue()
        self.pipeline = LiveBasketballPipeline(
            feeds=self.feeds,
            delay_policy=DelayPolicy(broadcast_lag=lag),
            queue=self.queue,
            favorites=favorites,
            fouls=fouls,
        )
        self.lines: dict[PlayerKey, RosterLine] = {}
        self.current_for = timedelta(minutes=10)  # how long each read counts as current
        self.changes: list[tuple[float, str]] = []  # each change of the panel on the board, as `run` saw it

    def slate(self, state: BasketballGameState, game: TeamGame | None = None, **changes: Any) -> SlateRead:
        game = game if game is not None else _game()
        read = SlateRead(at=self.clock.monotonic(), state=state)
        status = FeedStatus.FINAL if state.phase is FINAL else FeedStatus.IN_PROGRESS
        fields: dict[str, Any] = {"game": game, "status": status, "phase": state.phase, "read": read}
        fields.update(changes)
        self.feeds.rows[game.id] = SlateGame(**fields)
        self._push(game, read)
        return read

    def players(
        self,
        *lines: tuple[int, HomeAway, PlayerLine],
        game: TeamGame | None = None,
        period: int = 1,
        clock: int = 5900,
    ) -> None:
        game = game if game is not None else _game()
        for key, side, line in lines:
            self.lines[PlayerKey(key)] = RosterLine(key=PlayerKey(key), side=side, line=line)
        read = LinesRead(
            at=self.clock.monotonic(), period=period, clock=GameClock(clock), lines=tuple(self.lines.values())
        )
        self._push(game, read)

    def _push(self, game: TeamGame, read: SlateRead | LinesRead) -> None:
        reading = NbaReading(read, self.clock.read(), self.current_for)
        self.feeds.waiting.setdefault(game.id, []).append(reading)
        self.feeds.newest[game.id] = reading

    def refresh(self, by: timedelta = timedelta(0), *games: TeamGame) -> PipelineResult:
        self.clock.advance(by)
        return self.pipeline.refresh(games or (_game(),), at=self.clock.read())

    def card(self, kind: str = "live", game: TeamGame | None = None) -> ScoreboardCard[Any] | None:
        game = game if game is not None else _game()
        return self.queue.card(f"{game.id}:{kind}")

    def show(self, occurrence: int = 1, kind: str = "live", game: TeamGame | None = None) -> None:
        card = self.card(kind, game)
        assert card is not None
        self.pipeline.presented(card, self.clock.read(), occurrence=occurrence)

    def bottom(self) -> Any:
        return self.bottom_of("live")

    def bottom_of(self, kind: str) -> Any:
        card = self.card(kind)
        assert card is not None
        return card.payload.bottom

    def run(self, seconds: int, *, occurrence: int = 1) -> list[tuple[float, str]]:
        """The card on the board for ``seconds``: a refresh and a confirmed frame each second; every change of its panel
        so far, as when (seconds since T0) and the panel's kind."""
        for _ in range(seconds):
            self.refresh(S)
            self.show(occurrence)
            word = _kind(self.bottom())
            if not self.changes or self.changes[-1][1] != word:
                self.changes.append(((self.clock.now() - T0).total_seconds(), word))
        return self.changes


def _kind(bottom: BottomPanel) -> str:
    """A bottom panel's kind, the box score's second line told apart from its first."""
    if isinstance(bottom, TeamBoxPanel) and bottom.line is BoxLine.SECOND:
        return "TeamBoxPanel 2"
    return type(bottom).__name__


def _season(*results: GameResult, at: ClockReading) -> SeasonResults:
    return SeasonResults(results=results, arrived=at)


def _result(game_id: int, away: str, home: str, winner: HomeAway) -> GameResult:
    return GameResult(
        game=LeagueScopedId(League.NBA, BALLDONTLIE_SOURCE, str(game_id)),
        away=REGISTRY.resolve(away),
        home=REGISTRY.resolve(home),
        winner=winner,
    )


# --- upcoming ----------------------------------------------------------------------------------------------------


def test_an_upcoming_game_has_a_pregame_card_with_its_records_and_ranks_once_the_season_is_read() -> None:
    board = _Board(favorites=Favorites({League.NBA: ["LAL"]}))
    game = _game(status=GameStatus.SCHEDULED)
    board.feeds.rows[game.id] = SlateGame(
        game=game,
        status=FeedStatus.SCHEDULED,
        phase=BasketballPhase.SCHEDULED,
        pregame=Pregame(phase=BasketballPhase.SCHEDULED, tip=T0),
    )
    result = board.refresh(timedelta(0), game)
    card = board.card("pregame", game)
    assert (
        card is not None
        and card.kind is CardKind.PREGAME
        and [each.raw for each in result.pregames] == ["nba:balldontlie:1:pregame"]
    )
    payload: BasketballPregameCardPayload = card.payload
    assert payload.tip == T0 and payload.records.away is None and payload.ranks.home is None
    assert card.priority.band is DisplayPriority.FAVORITE and card.priority.reasons == ("favorite #1 LAL",)
    assert board.refresh(S, game).pregames == ()  # nothing changed
    board.feeds.results = _season(_result(9, "UTA", "LAL", A), at=board.clock.read())
    board.refresh(S, game)
    payload = board.card("pregame", game).payload  # type: ignore[union-attr]
    assert payload.records.away == WinLossRecord(wins=1, losses=0)
    assert payload.ranks.home == StandingRanks(conference=15, division=5)
    board.feeds.results = _season(at=ClockReading(T0, MonotonicTime(0.0)))  # an older read changes nothing
    board.refresh(S, game)
    assert board.card("pregame", game).payload.records.away == WinLossRecord(wins=1, losses=0)  # type: ignore[union-attr]


def test_a_postponed_game_reads_ppd_and_a_game_not_yet_read_or_called_off_has_no_card() -> None:
    board = _Board()
    postponed, unread, off = _game(1, status=GameStatus.POSTPONED), _game(2, "BOS", "NYK"), _game(3, "DEN", "PHX")
    board.feeds.rows[postponed.id] = SlateGame(
        game=postponed,
        status=FeedStatus.POSTPONED,
        phase=BasketballPhase.POSTPONED,
        pregame=Pregame(phase=BasketballPhase.POSTPONED, tip=None),
    )
    board.feeds.rows[off.id] = SlateGame(game=off, status=FeedStatus.CANCELED, phase=None)
    board.refresh(timedelta(0), postponed, unread, off)
    card = board.card("pregame", postponed)
    assert card is not None and card.payload.phase is BasketballPhase.POSTPONED and card.payload.tip is None
    assert (
        board.card("pregame", unread) is None and board.card("pregame", off) is None and board.card("live", off) is None
    )


def test_the_pregame_card_goes_when_the_game_is_under_way_and_the_live_card_follows_the_delay() -> None:
    board = _Board()
    game = _game(status=GameStatus.SCHEDULED)
    board.feeds.rows[game.id] = SlateGame(
        game=game,
        status=FeedStatus.SCHEDULED,
        phase=BasketballPhase.SCHEDULED,
        pregame=Pregame(phase=BasketballPhase.SCHEDULED, tip=T0),
    )
    board.refresh(timedelta(0), game)
    live = _game()
    board.slate(_state())
    held = board.refresh(S, live)
    assert board.card("pregame") is None and board.card() is None
    assert [str(each) for each in held.held] == ["nba:balldontlie:1"] and held.releases[0][1] == MonotonicTime(30.0)
    assert board.pipeline.next_deadline(board.clock.read()) == MonotonicTime(30.0)
    shown = board.refresh(30 * S, live)
    card = board.card()
    assert (
        card is not None
        and card.kind is CardKind.LIVE_GAME
        and [each.raw for each in shown.ingested] == ["nba:balldontlie:1:live"]
    )
    assert isinstance(card.payload.bottom, LineScorePanel) and card.payload.records.away is None
    assert card.priority.band is DisplayPriority.NORMAL


# --- live: the panel ----------------------------------------------------------------------------------------------


def _under_way(board: _Board) -> None:
    """A game under way, its first slate read and baseline lines through the delay, the card up on the board."""
    board.slate(_state())
    board.players((1, A, _line("A.Shooter", 0)), (2, H, _line("H.Home", 0)))
    board.refresh(31 * S)
    board.show()


def test_a_basket_from_the_lines_clears_the_delay_and_holds_the_panel_for_a_turn_once_a_frame_carries_it() -> None:
    board = _Board()
    _under_way(board)  # up at 31 s
    board.players((1, A, _line("A.Shooter", 1)))  # a basket, read at 31 s, waiting a read for its assist
    board.run(5)
    board.players()  # no assist: told by this read, at 36 s, which clears the delay at 66 s
    board.slate(_state(scores=(12, 8)))  # the slate beside it, read at 36 s too
    board.run(31)
    caption = board.bottom()
    assert board.run(19) == [
        (32, "LineScorePanel"),
        (43, "TeamBoxPanel"),
        (55, "TeamBoxPanel 2"),
        (67, "CaptionPanel"),  # seen waiting at 66 s, in the box's second line's second half: at the next
        (79, "PlayerLinesPanel"),
    ]
    assert isinstance(caption, CaptionPanel)
    assert caption.caption == FieldGoalMade(side=A, shooter="A.Shooter", value=ShotValue.TWO)
    assert caption.players == (_line("A.Shooter", 1),)  # as the read that told it had them, for its second half


def test_a_turnover_set_aside_for_the_basket_behind_it_is_said_so() -> None:
    board = _Board()
    _under_way(board)
    lost = player("A.Shooter", 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0)  # a turnover, first in the feed's rows
    board.players(
        (1, A, lost), (2, H, _line("H.Home", 1)), (3, H, player("H.Helper", 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0))
    )
    board.slate(_state(scores=(10, 10)))
    skipped = board.refresh(30 * S).skipped
    assert skipped == ("nba:balldontlie:1: caption 1 (Turnover) set aside for a play behind it",)
    assert isinstance(board.bottom(), CaptionPanel) and isinstance(board.bottom().caption, FieldGoalMade)


def test_on_the_slate_alone_the_panel_has_no_captions_and_shows_the_line_score() -> None:
    board = _Board(lines=False)
    _under_way(board)
    board.players((1, A, _line("A.Shooter", 1, fouls=1)))
    board.slate(_state(clock=5800))
    board.run(2)
    board.slate(_state(clock=5800, scores=(12, 8), timeouts=(6, 7)))  # a timeout, told from the slate alone
    assert board.run(90) == [(32, "LineScorePanel")]  # no caption, no stat panel
    assert _fouls(board) == BySide(None, None)  # nor a foul count


# --- live: a risen score's green, and the play it makes stale ----------------------------------------------------


_Watched = tuple[float, str, bool, int]  # when, the panel (a caption by its play's kind), the side's green and score


def _watch(
    board: _Board, seconds: int, captions: list[Any] | None = None, side: HomeAway = A, cards: list[Any] | None = None
) -> list[_Watched]:
    """The card on the board for ``seconds``, a refresh and a confirmed frame each second: each change of its panel
    (a caption by its play's kind), or of ``side``'s green, as the renderer draws it (`just_scored`, or a scoring
    caption up for the side), or of its score. Each caption that goes up is added to ``captions``, and each frame's
    card to ``cards``. No score the card shows ever goes down."""
    changes: list[_Watched] = []
    for _ in range(seconds):
        board.refresh(S)
        board.show()
        card = board.card()
        assert card is not None
        payload: BasketballGameCardPayload = card.payload
        bottom = payload.bottom
        word = type(bottom.caption).__name__ if isinstance(bottom, CaptionPanel) else _kind(bottom)
        green = payload.just_scored[side] or (isinstance(bottom, CaptionPanel) and scoring_side(bottom.caption) is side)
        score = payload.state.side(side).score
        assert sum(payload.state.side(side).periods) == score  # the line score with the numeral
        if changes:
            assert score >= changes[-1][3]
        if not changes or changes[-1][1:] != (word, green, score):
            changes.append(((board.clock.now() - T0).total_seconds(), word, green, score))
        if captions is not None and isinstance(bottom, CaptionPanel) and bottom.caption not in captions:
            captions.append(bottom.caption)
        if cards is not None:
            cards.append(card)
    return changes


def _numerals(card: ScoreboardCard[Any], profile: PanelProfile) -> dict[str, RGBColor | None]:
    """The two scores as ``profile`` draws ``card``, each with its color."""
    payload: BasketballGameCardPayload = card.payload
    scores = {str(payload.state.away.score), str(payload.state.home.score)}
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    LiveBasketballRenderer().render(card, RenderContext(profile=profile, now=T0), canvas)
    return {op.text: op.color for op in canvas.texts() if op.text in scores}


def test_an_and_one_read_score_first_then_the_foul_and_basket_shows_one_caption_its_score_stepping_with_it() -> None:
    board = _Board()
    _under_way(board)  # up at 31 s
    board.slate(_state(scores=(12, 8)))  # 31 s: the slate's score first
    board.run(5)
    fouler = player("H.Home", 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    board.players((1, A, _line("A.Shooter", 1)), (2, H, fouler))  # 36 s: the basket and the foul it drew
    board.slate(_state(scores=(12, 8)))
    board.run(5)
    board.players((1, A, player("A.Shooter", 0, 1, 2, 0, 0, 1, 1, 0, 1, 0, 0, 0, 0, 0)))  # 41 s: its free throw
    board.slate(_state(scores=(13, 8)))
    captions: list[Any] = []
    cards: list[Any] = []
    assert _watch(board, 48, captions, cards=cards)[1:] == [
        (43, "TeamBoxPanel", False, 10),
        (55, "TeamBoxPanel 2", False, 10),
        (61, "TeamBoxPanel 2", True, 12),  # the score clears the delay: green at once, the play not yet told
        (67, "PlayerLinesPanel", True, 12),  # the basket and foul held for the shooter's next change: no foul caption
        (73, "FieldGoalMade", True, 12),  # 13 cleared at 71 s, its free throw's point kept back: 12 beside the and-one
        (79, "FreeThrow", True, 13),  # then 13 beside its free throw, a run of two
        (85, "LineScorePanel", False, 13),
    ]
    assert captions == [
        FieldGoalMade(side=A, shooter="A.Shooter", value=ShotValue.TWO, fouler="H.Home"),
        FreeThrow(side=A, shooter="A.Shooter", place=1, made=True, game_made=1, game_attempted=1),
    ]
    and_one, free_throw = cards[73 - 43 + 1], cards[79 - 43 + 1]  # the frames at 73 s and 79 s
    for profile in PanelProfile:
        assert _numerals(and_one, profile) == {"12": GREEN, "8": WHITE}
        assert _numerals(free_throw, profile) == {"13": GREEN, "8": WHITE}


def test_two_quick_baskets_step_the_score_a_stat_panel_and_the_run_waiting_with_it() -> None:
    def threes(made: int) -> PlayerLine:
        return player("H.Home", 0, made, made, made, made, 0, 0, 0, 0, 0, 0, 0, 0, 0)

    def assists(made: int) -> PlayerLine:
        return player("H.Helper", 0, 0, 0, 0, 0, 0, 0, 0, 0, made, 0, 0, 0, 0)

    board = _Board()
    board.slate(_scored(10, 8, 6000))
    board.players((1, A, _line("A.Away", 0)), (2, H, threes(0)), (3, H, assists(0)))
    board.refresh(31 * S)
    board.show()
    board.players((2, H, threes(1)), (3, H, assists(1)))  # 31 s: an assisted 3, told at once, with its slate
    board.slate(_scored(10, 11, 5850))
    board.run(5)
    board.players((2, H, threes(2)), (3, H, assists(2)))  # 36 s: another
    board.slate(_scored(10, 14, 5700))
    cards: list[Any] = []
    assert _watch(board, 50, side=H, cards=cards)[2:] == [
        (55, "TeamBoxPanel 2", False, 8),
        (61, "TeamBoxPanel 2", True, 8),  # 11 cleared with its caption waiting: 8, green, to the half's end
        (67, "FieldGoalMade", True, 11),
        (73, "FieldGoalMade", True, 14),  # a run of two, each stepping the score as it goes up
        (79, "PlayerLinesPanel", False, 14),
    ]
    held = cards[61 - 37 + 1].payload
    assert held.bottom.box.home.threes_made == 0 and held.run is None  # the lines before the plays held back
    assert cards[67 - 37 + 1].payload.run is None  # 14 cleared at 66 s: the 6-0 run waits with its points
    assert cards[73 - 37 + 1].payload.run == ScoringRun(team=H, scored=6, allowed=0, span_seconds=30)


def test_a_play_up_when_the_score_rises_comes_off_and_the_green_holds_through_the_basket_behind_it() -> None:
    board = _Board()
    _under_way(board)  # up at 31 s
    board.players((2, H, player("H.Home", 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)))  # 31 s: a foul, told at once
    board.slate(_state())
    board.run(9)
    board.slate(_state(scores=(12, 8)))  # 40 s: the score rises; its play isn't in the lines yet
    board.run(5)
    board.players((1, A, _line("A.Shooter", 1)))  # 45 s: the basket, waiting a read for its assist
    board.slate(_state(scores=(12, 8)))
    board.run(5)
    board.players()  # 50 s: none: told
    board.slate(_state(scores=(12, 8)))
    assert _watch(board, 50)[2:] == [
        (67, "PersonalFoul", False, 10),
        (70, "BlankPanel", True, 12),  # the rise: green, and the foul it makes stale off at once
        (73, "PlayerLinesPanel", True, 12),  # the half's end: nothing waiting yet
        (85, "FieldGoalMade", True, 12),  # shown before its caption came: it stays on
        (97, "LineScorePanel", False, 12),  # the basket came down: so does the green
    ]


def test_on_the_slate_alone_a_risen_score_holds_green_one_turn_and_the_board_wakes_to_end_it() -> None:
    board = _Board(lines=False)
    board.slate(_state())
    board.refresh(31 * S)
    board.show()
    board.slate(_state(scores=(12, 8)))  # 31 s
    board.refresh(30 * S)
    board.show()
    assert board.pipeline.next_deadline(board.clock.read()) == MonotonicTime(73.0)
    assert _watch(board, 13) == [(62, "LineScorePanel", True, 12), (73, "LineScorePanel", False, 12)]


# --- live: each team's fouls this period ------------------------------------------------------------------------


def _fouls(board: _Board) -> BySide[int | None]:
    card = board.card()
    assert card is not None
    fouls: BySide[int | None] = card.payload.fouls
    return fouls


def test_each_teams_fouls_this_period_reach_the_card_with_the_lines_that_told_them() -> None:
    board = _Board()
    board.slate(_state())
    board.players((1, A, _line("A.Shooter", 0, fouls=1)), (2, H, _line("H.Home", 0)))  # the baseline seeds the first
    board.refresh(31 * S)
    assert _fouls(board) == BySide(1, 0)
    board.players((2, H, _line("H.Home", 0, fouls=2)))
    board.refresh(S)
    assert _fouls(board) == BySide(1, 0)  # still inside the delay
    board.refresh(30 * S)
    assert _fouls(board) == BySide(1, 2)
    board.slate(_state(period=2, clock=7000))
    board.players((1, A, _line("A.Shooter", 0, fouls=2)), period=2)
    board.refresh(31 * S)
    assert _fouls(board) == BySide(1, 0)  # the second period counts afresh


def test_after_a_host_s_gap_no_count_shows_and_a_period_begun_before_the_new_baseline_stays_unknown() -> None:
    board = _Board()
    board.slate(_state())
    board.players((1, A, _line("A.Shooter", 0, fouls=1)), (2, H, _line("H.Home", 0)))
    board.refresh(31 * S)
    gap = Interruption(
        serial=1, reason=InterruptionReason.HOST_SUSPEND, before=board.clock.read(), after=board.clock.read()
    )
    board.pipeline.interrupted(gap)
    board.slate(_state(period=2, clock=5000))
    board.refresh(S)
    assert _fouls(board) == BySide(None, None)
    board.players((2, H, _line("H.Home", 0, fouls=3)), period=2)  # the new baseline, midway through the second
    board.refresh(31 * S)
    assert _fouls(board) == BySide(None, None)


def test_a_caption_no_frame_carried_in_time_is_dropped_and_said_so() -> None:
    board = _Board()
    _under_way(board)
    board.pipeline.presented(_other_card(), board.clock.read(), occurrence=2)  # another card is up
    board.players((1, A, _line("A.Shooter", 1)))
    board.refresh(S)
    board.players()  # the basket is told
    board.slate(_state(scores=(12, 8)))
    board.refresh(30 * S)
    skipped = board.refresh(60 * S).skipped
    assert skipped == ("nba:balldontlie:1: caption 1 (FieldGoalMade) unseen (too late to start)",)


def test_a_timeout_s_caption_holds_its_turn_and_the_stat_panels_rotate_while_it_lasts() -> None:
    board = _Board()
    _under_way(board)
    board.slate(_state(clock=5800))
    board.run(2)
    board.slate(_state(clock=5700))  # the clock ran
    board.run(2)
    board.slate(_state(clock=5700, timeouts=(7, 6)))  # stopped, and LAL's count dropped: read at 35 s
    board.run(32)
    timeout = board.bottom()
    assert board.run(58) == [
        (32, "LineScorePanel"),
        (43, "TeamBoxPanel"),
        (55, "TeamBoxPanel 2"),
        (67, "CaptionPanel"),  # seen waiting at 65 s: at the next half boundary
        (79, "PlayerLinesPanel"),
        (91, "TeamBoxPanel"),  # the timeout lasts: the stat panels rotate, no line score
        (103, "TeamBoxPanel 2"),
        (115, "PlayerLinesPanel"),
    ]
    assert isinstance(timeout, CaptionPanel) and timeout.caption == TimeoutTaken(side=H, left=6)
    assert board.card().payload.state.timeout is H  # type: ignore[union-attr]  # the single board's TO
    board.slate(_state(clock=5600, timeouts=(7, 6)))  # the clock runs again: the timeout is over
    board.run(31)
    assert board.pipeline._live[_game().id].open == set()
    assert board.card().payload.state.timeout is None  # type: ignore[union-attr]


def _star(fouls: int) -> PlayerLine:
    """UTA's player with the largest plus-minus, with ``fouls`` personal fouls."""
    return _line("A.Star", 3, plus_minus=-12, fouls=fouls)


def _panels(
    board: _Board, seconds: int, kind: str = "live", occurrence: int = 1, so_far: list[tuple[float, str]] | None = None
) -> list[tuple[float, str]]:
    """A card on the board for ``seconds``, a refresh and a confirmed frame each second: each change of its panel (after
    ``so_far``'s), as when (seconds since T0) and its words, a caption by its kind and the players it carries, the
    players' panel by the away player it shows, any other by `_kind`."""
    changes: list[tuple[float, str]] = so_far if so_far is not None else []
    for _ in range(seconds):
        board.refresh(S)
        board.show(occurrence, kind=kind)
        bottom = board.bottom_of(kind)
        if isinstance(bottom, CaptionPanel):
            word = " ".join((type(bottom.caption).__name__, *(line.name for line in bottom.players)))
        elif isinstance(bottom, PlayerLinesPanel):
            away = bottom.players.away
            word = f"players {bottom.rank} {away.name if away is not None else '-'}"
        else:
            word = _kind(bottom)
        if not changes or changes[-1][1] != word:
            changes.append(((board.clock.now() - T0).total_seconds(), word))
    return changes


def test_a_sixth_foul_shows_as_a_foul_out_for_a_whole_turn_and_its_player_leaves_the_live_duel() -> None:
    board = _Board()
    board.slate(_state())
    bench, home = _line("A.Bench", 1, plus_minus=4), _line("H.Home", 0, plus_minus=2)
    board.players((1, A, _star(5)), (2, A, bench), (3, H, home))
    board.refresh(31 * S)
    board.show()
    words = _panels(board, 12)
    board.players((1, A, _star(6)))  # read at 43 s: his sixth foul, which clears the delay at 73 s
    board.slate(_state())
    assert _panels(board, 92, so_far=words) == [
        (32, "LineScorePanel"),
        (43, "TeamBoxPanel"),
        (55, "TeamBoxPanel 2"),
        (67, "players 0 A.Star"),  # his sixth foul clears the delay at 73 s: the showing keeps him
        (79, "FoulOut A.Star"),  # a whole turn, his line with its six fouls for the second half
        (91, "LineScorePanel"),
        (103, "TeamBoxPanel"),
        (115, "TeamBoxPanel 2"),
        (127, "players 0 A.Bench"),  # the caption has had its turn: he's out, and the duel starts over
    ]
    assert board.pipeline._live[_game().id].panel.up() is None
    assert _fouls(board) == BySide(6, 0)  # the sixth counts toward the team's fouls as any foul does
    board.run(20)
    assert board.bottom() == TeamBoxPanel.of((_star(6), bench), (home,))  # the team's box still counts his line
    board.run(12)
    assert board.bottom() == TeamBoxPanel.of((_star(6), bench), (home,), BoxLine.SECOND)  # his six fouls among them
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 99)))
    board.refresh(S)
    board.refresh(30 * S)
    assert [word for _, word in _panels(board, 48, "final", 5)][-1] == "players 0 A.Star"  # the final's duel has him


def test_a_foul_out_held_with_an_and_one_keeps_its_player_in_the_duel_until_it_has_had_its_turn() -> None:
    """The lines that showed the sixth foul clear the delay before its caption: the deriver holds it with the basket
    until the shooter's free throw, read late here, and then it's inside the delay."""
    board = _Board()
    board.slate(_state())
    board.players((1, A, _star(5)), (2, A, _line("A.Bench", 1, plus_minus=1)), (3, H, _line("H.Shooter", 0)))
    board.refresh(31 * S)
    board.show()
    board.slate(_state(scores=(10, 10)))  # 31 s: the score first
    words = _panels(board, 17)
    board.players((1, A, _star(6)), (3, H, _line("H.Shooter", 1)))  # 48 s: the basket, and the sixth foul it drew
    board.slate(_state(scores=(10, 10)))
    _panels(board, 40, so_far=words)  # his line clears the delay at 78 s, its foul-out still held
    assert board.pipeline._live[_game().id].deriver.foul_outs_held == (FoulOut(side=A, player="A.Star"),)
    board.players((3, H, player("H.Shooter", 0, 1, 2, 0, 0, 1, 1, 0, 1, 0, 0, 0, 0, 0)))  # 88 s: the free throw
    board.slate(_state(scores=(10, 11)))
    _panels(board, 99, so_far=words)
    assert words == [
        (32, "LineScorePanel"),
        (43, "TeamBoxPanel"),
        (55, "TeamBoxPanel 2"),
        (67, "players 0 A.Star"),
        (79, "LineScorePanel"),
        (91, "TeamBoxPanel"),
        (103, "TeamBoxPanel 2"),
        (115, "players 1 A.Bench"),  # he's still in: the duel walks on to its next rank
        (121, "FieldGoalMade"),  # all three cleared at 118 s: told apart, the foul-out its own news
        (127, "FoulOut A.Star"),
        (139, "FreeThrow"),
        (145, "LineScorePanel"),
        (157, "TeamBoxPanel"),
        (169, "TeamBoxPanel 2"),
        (181, "players 0 A.Bench"),  # now he's out
    ]


def test_a_player_fouled_out_before_the_board_began_watching_never_shows_in_its_live_duel() -> None:
    board = _Board()
    board.slate(_state(period=3, clock=3000))
    bench, home = _line("A.Bench", 1, plus_minus=4), (_line("H.Home", 0, plus_minus=2), _line("H.Sub", 0, plus_minus=1))
    board.players((1, A, _star(6)), (2, A, bench), (3, H, home[0]), (4, H, home[1]), period=3, clock=3000)  # baseline
    board.refresh(31 * S)
    board.show()
    words = [word for _, word in _panels(board, 48 * 3)]
    assert [word for word in words if word.startswith("players")] == [
        "players 0 A.Bench",
        "players 1 -",
        "players 0 A.Bench",  # two ranks deep, as the home side's two are
    ]


@pytest.mark.parametrize(
    ("phase", "period"),
    [
        pytest.param(BasketballPhase.END_OF_PERIOD, 1, id="end of Q1"),
        pytest.param(BasketballPhase.HALFTIME, 2, id="halftime"),
        pytest.param(BasketballPhase.END_OF_PERIOD, 3, id="end of Q3"),
        pytest.param(BasketballPhase.END_OF_PERIOD, 4, id="end of regulation"),
        pytest.param(BasketballPhase.END_OF_PERIOD, 5, id="overtime intermission"),
    ],
)
def test_at_a_break_no_caption_shows_and_the_stat_panels_rotate_as_in_play(phase: BasketballPhase, period: int) -> None:
    board = _Board()
    _under_way(board)  # up at 31 s
    board.players((1, A, _line("A.Shooter", 1)))  # a basket, told at 36 s as in play, its caption cleared at 66 s
    board.run(5)
    board.players()
    board.slate(_state(phase, period=period, clock=None, scores=(50, 48)))  # the break, read at 36 s too
    assert board.run(80) == [
        (32, "LineScorePanel"),
        (43, "TeamBoxPanel"),
        (55, "TeamBoxPanel 2"),
        (67, "PlayerLinesPanel"),  # the break is on: the caption waits for play, and the rotation runs on
        (79, "LineScorePanel"),
        (91, "TeamBoxPanel"),
        (103, "TeamBoxPanel 2"),
        (115, "PlayerLinesPanel"),
    ]
    assert board.card().payload.state.phase is phase  # type: ignore[union-attr]


def _other_card() -> ScoreboardCard[Any]:
    """Another league's card, as a frame of it would be confirmed."""
    from tests.basketball_fixtures import game_card, live, side

    return game_card(
        live(side(50, 4, False, (25, 25)), side(48, 4, False, (24, 24)), 3, 3000, home_win=None), away="POR"
    )


# --- staleness and a catch-up ------------------------------------------------------------------------------------


def test_a_quiet_feed_s_card_is_drawn_stale_then_comes_down_and_a_catch_up_tells_nothing() -> None:
    board = _Board()
    board.current_for = 40 * S
    _under_way(board)
    result = board.refresh(10 * S)  # the newest read was current for 40 s
    assert [str(each) for each in result.stale] == ["nba:balldontlie:1"]
    assert result.warnings == ("nba:balldontlie:1: stale: its feed's newest read is out of date",)
    card = board.card()
    assert card is not None and card.stale_since is not None
    board.refresh(60 * S)
    board.players((1, A, _line("A.Shooter", 3)))  # a catch-up: two baskets while it was out
    caught = board.refresh(S)
    assert caught.skipped == ("nba:balldontlie:1: 3 from an outage's catch-up set aside",)
    board.refresh(60 * S)
    assert board.card() is None  # stale for two minutes: down
    board.slate(_state(clock=5000))
    board.refresh(S)
    board.refresh(30 * S)
    card = board.card()
    assert card is not None and card.stale_since is None  # a state read since cleared the delay


def test_a_game_with_no_read_at_all_is_stale_at_once() -> None:
    board = _Board()
    game = _game()
    board.feeds.rows[game.id] = SlateGame(
        game=game, status=FeedStatus.IN_PROGRESS, phase=LIVE, read=SlateRead(at=MonotonicTime(0.0), state=_state())
    )
    result = board.refresh(S)
    assert [str(each) for each in result.stale] == ["nba:balldontlie:1"] and result.skipped == (
        "nba:balldontlie:1: no read yet",
    )


# --- the final --------------------------------------------------------------------------------------------------


def test_a_final_reveals_after_the_delay_with_the_night_s_result_and_each_side_s_best_player() -> None:
    board = _Board()
    board.feeds.results = _season(_result(9, "UTA", "LAL", H), at=board.clock.read())
    _under_way(board)
    board.players((1, A, _line("A.Shooter", 5, plus_minus=8)), (3, A, _line("A.Bench", 1, plus_minus=-2)))
    final = _state(FINAL, period=4, clock=None, scores=(101, 99))
    board.slate(final)
    row = board.feeds.rows[_game().id]
    held = board.refresh(S)
    assert [str(each) for each in held.held] == ["nba:balldontlie:1"]
    revealed = board.refresh(30 * S)
    card = board.card("final")
    assert card is not None and [each.raw for each in revealed.finals] == ["nba:balldontlie:1:final"]
    assert board.card() is None and card.replaces is not None and card.replaces.raw == "nba:balldontlie:1:live"
    payload: BasketballGameCardPayload = card.payload
    assert payload.records.away == WinLossRecord(wins=1, losses=1)  # the night's win counted at the reveal
    assert payload.best is not None and payload.best.players.away is not None
    assert payload.best.players.away.name == "A.Shooter" and isinstance(payload.bottom, LineScorePanel)
    assert row.result is not None and revealed.ends[0][1].at == T0 + 31 * S
    board.players((4, H, _line("H.Star", 9, plus_minus=12)))  # the drain: later lines name the home side's best
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))  # and a corrected score
    board.refresh(S)
    corrected = board.refresh(30 * S)
    payload = board.card("final").payload  # type: ignore[union-attr]
    assert [each.raw for each in corrected.corrections] == ["nba:balldontlie:1:final"]
    best = payload.best.players.home if payload.best is not None else None
    assert payload.state.home.score == 100 and best is not None and best.name == "H.Star"
    assert board.refresh(S).corrections == ()
    board.queue.remove("nba:balldontlie:1:final")  # its window is over
    board.slate(_state(FINAL, period=4, clock=None, scores=(102, 100)))
    assert board.refresh(31 * S).corrections == ()


def _final_bottoms(board: _Board, occurrence: int | None, seconds: int) -> list[tuple[float, str]]:
    """Each second for ``seconds``: a refresh, then a confirmed frame of the final (in its turn ``occurrence``) or,
    with None, of another card; each change of the final's bottom panel, as when and the panel's kind. No turn of
    the panel is a correction."""
    changes: list[tuple[float, str]] = []
    for _ in range(seconds):
        assert board.refresh(S).corrections == ()
        if occurrence is None:
            board.pipeline.presented(_other_card(), board.clock.read(), occurrence=99)
        else:
            board.show(occurrence, kind="final")
        word = _kind(board.card("final").payload.bottom)  # type: ignore[union-attr]
        if not changes or changes[-1][1] != word:
            changes.append(((board.clock.now() - T0).total_seconds(), word))
    return changes


def test_a_final_s_panel_rotates_as_at_any_break_from_its_line_score_a_short_turn_showing_the_next() -> None:
    board = _Board()
    _under_way(board)
    board.players((1, A, _line("A.Shooter", 5, plus_minus=8)), (2, H, _line("H.Home", 0)))  # read at 31 s
    board.run(12)  # the live card's rotation moves on: the final's own starts afresh
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 99)))
    board.refresh(S)
    board.refresh(30 * S)  # revealed at 74 s
    assert board.card() is None and isinstance(board.bottom_of("final"), LineScorePanel)
    up = _final_bottoms(board, 5, 40)  # up for good, as the night's last card is
    assert up == [(75, "LineScorePanel"), (87, "TeamBoxPanel"), (99, "TeamBoxPanel 2"), (111, "PlayerLinesPanel")]
    assert _final_bottoms(board, None, 30) == [(115, "PlayerLinesPanel"), (123, "LineScorePanel")]  # its turn ran out
    assert _final_bottoms(board, 6, 8) == [(145, "LineScorePanel")]  # an 8 s repeat: the next panel, all of it
    assert board.pipeline.next_deadline(board.clock.read()) == MonotonicTime(157.0)  # the line score's turn ends
    assert _final_bottoms(board, None, 20) == [(153, "LineScorePanel"), (157, "TeamBoxPanel")]


def test_a_final_without_a_slate_row_or_lines_folds_nothing_and_names_no_best_players() -> None:
    board = _Board()
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 99)))
    board.refresh(S)
    board.feeds.rows.clear()
    board.refresh(30 * S, _game())
    assert board.card("final") is None  # a game the slate no longer lists isn't carded


def test_a_final_s_game_leaving_the_slate_takes_its_card_down() -> None:
    board = _Board()
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 99)))
    board.refresh(31 * S)
    assert board.card("final") is not None and board.card("final").payload.best is None  # type: ignore[union-attr]
    board.pipeline.refresh((), at=board.clock.read())
    assert board.card("final") is None


# --- what the policy reads, and a host's gap ---------------------------------------------------------------------


def test_the_policy_reads_each_live_game_s_proxy_leverage_freshness_records_and_cup_knockout() -> None:
    board = _Board()
    board.feeds.results = _season(_result(9, "UTA", "LAL", H), at=board.clock.read())
    board.slate(_state(), cup=CupStage.SEMIFINAL)
    result = board.refresh(31 * S)
    facts = result.policy.facts(_game().id)
    assert facts is not None and facts.fresh and facts.cup_knockout
    assert facts.leverage.status is ModelStatus.PROXY and facts.records is not None
    assert facts.records.away.wins == 0 and facts.records.home.wins == 1


def test_the_leverage_reads_breaks_and_a_period_not_yet_ticking() -> None:
    from omni.app.nba_pipeline import _leverage

    end = _leverage(_state(BasketballPhase.END_OF_PERIOD, period=1, clock=None))
    tip = _leverage(_state(clock=None))
    overtime = _leverage(_state(period=5, clock=None, scores=(110, 110)))
    final = _leverage(_state(FINAL, period=4, clock=None, scores=(100, 90)))
    assert end.status is tip.status is overtime.status is ModelStatus.PROXY
    assert final.status is ModelStatus.UNKNOWN


def test_a_host_s_gap_draws_the_card_stale_until_a_state_read_after_it_clears() -> None:
    board = _Board()
    _under_way(board)
    gap = Interruption(
        serial=1, reason=InterruptionReason.HOST_SUSPEND, before=board.clock.read(), after=board.clock.read()
    )
    board.pipeline.interrupted(gap)
    board.slate(_state(clock=5800))
    board.refresh(S)
    card = board.card()
    assert card is not None and card.stale_since is not None
    board.refresh(30 * S)
    card = board.card()
    assert card is not None and card.stale_since is None


def test_halftime_counts_down_fifteen_minutes_from_its_first_read_on_the_viewer_s_clock() -> None:
    board = _Board()
    board.slate(_state(BasketballPhase.HALFTIME, period=2, clock=None, scores=(50, 48)))
    board.refresh(31 * S)
    payload = board.card().payload  # type: ignore[union-attr]
    assert payload.break_ends_at == T0 + timedelta(minutes=15) + 30 * S
    board.slate(_state(period=3, clock=7000, scores=(50, 48)))
    board.refresh(31 * S)
    assert board.card().payload.break_ends_at is None  # type: ignore[union-attr]


def test_the_pipeline_wakes_for_whatever_changes_next_and_never_for_nothing() -> None:
    board = _Board()
    assert board.pipeline.next_deadline(board.clock.read()) is None
    _under_way(board)
    assert board.pipeline.next_deadline(board.clock.read()) is not None
    assert NbaCardPolicy().halftime == timedelta(minutes=15)


def test_a_season_stage_postseason_final_counts_nothing() -> None:
    board = _Board()
    board.feeds.results = _season(at=board.clock.read())
    game = _game(stage=SeasonStage.POSTSEASON)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 99)), game=game)
    board.refresh(31 * S, game)
    card = board.card("final", game)
    assert card is not None and card.payload.records.away == WinLossRecord(wins=0, losses=0)


def test_reads_around_a_final_hold_its_reveal_and_a_live_read_after_it_changes_nothing() -> None:
    board = _Board()
    _under_way(board)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 99)))
    board.slate(_state(period=4, clock=10, scores=(99, 99)))  # a live read behind the final's
    board.refresh(S)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 98)))  # a second final read, before the reveal
    assert [str(each) for each in board.refresh(S).held] == ["nba:balldontlie:1"]
    assert board.pipeline.next_deadline(board.clock.read()) is not None  # its reveal, its panel's next half
    board.refresh(29 * S)
    card = board.card("final")
    assert card is not None and card.payload.state.home.score == 98  # the newest final read to have cleared
    board.players((5, H, _line("H.Late", 2)))
    board.refresh(timedelta(0))
    assert board.pipeline.next_deadline(board.clock.read()) == board.clock.monotonic() + 30 * S  # those lines
    board.slate(_state(period=4, clock=5, scores=(99, 99)))  # the drain: a live read changes nothing
    board.refresh(31 * S)
    assert board.card("final").payload.state.home.score == 98  # type: ignore[union-attr]


def test_halftime_s_countdown_runs_from_its_first_read_however_many_follow() -> None:
    board = _Board()
    board.slate(_state(BasketballPhase.HALFTIME, period=2, clock=None, scores=(50, 48)))
    board.refresh(10 * S)
    board.slate(_state(BasketballPhase.HALFTIME, period=2, clock=None, scores=(50, 48)))
    board.refresh(21 * S)
    board.refresh(10 * S)
    assert board.card().payload.break_ends_at == T0 + timedelta(minutes=15) + 30 * S  # type: ignore[union-attr]


def test_a_stale_game_that_leaves_the_board_is_forgotten() -> None:
    board = _Board()
    board.current_for = 5 * S
    _under_way(board)
    assert board.refresh(S).stale
    board.feeds.rows.clear()
    result = board.pipeline.refresh((), at=board.clock.read())
    assert result.stale == () and [str(each) for each in result.removed] == ["nba:balldontlie:1"]


def test_the_policy_reads_a_timeout_s_break_once_its_read_clears_the_delay_and_a_catch_up_s_lends_nothing() -> None:
    board = _Board()
    _under_way(board)
    board.slate(_state(clock=5800))
    board.run(2)
    board.slate(_state(clock=5700))
    board.run(2)
    board.slate(_state(clock=5700, timeouts=(7, 6)))  # LAL's first timeout of the quarter, read at 35 s
    assert board.refresh(29 * S).policy.facts(_game().id).breaks == ()  # type: ignore[union-attr]
    facts = board.refresh(S).policy.facts(_game().id)
    assert facts is not None
    (timeout,) = facts.breaks
    assert timeout.kind is BreakKind.NBA_TV_TIMEOUT and timeout.released == MonotonicTime(65.0)
    caught = _Board()
    caught.current_for = 5 * S
    _under_way(caught)
    caught.refresh(10 * S)  # stale: what comes next is a catch-up
    caught.slate(_state(clock=5700, timeouts=(7, 6)))
    caught.refresh(31 * S)
    facts = caught.refresh(S).policy.facts(_game().id)
    assert facts is None or facts.breaks == ()


def test_a_catch_up_leaves_its_quarter_s_order_unknown_so_the_next_timeout_is_a_team_timeout() -> None:
    board = _Board()
    board.current_for = 5 * S
    _under_way(board)
    board.refresh(10 * S)  # stale: what comes next is a catch-up
    board.current_for = timedelta(minutes=10)
    board.slate(_state(clock=5700, timeouts=(7, 6)))  # LAL's timeout, read in the catch-up: the gap may hide others
    board.run(2)
    board.slate(_state(clock=5600, timeouts=(7, 6)))  # play on
    board.run(2)
    board.slate(_state(clock=5600, timeouts=(6, 6)))  # UTA's timeout: by the counts, the quarter's second
    board.refresh(31 * S)
    facts = board.refresh(S).policy.facts(_game().id)
    assert facts is not None
    (timeout,) = facts.breaks
    assert timeout.kind is BreakKind.NBA_TEAM_TIMEOUT  # not the TV timeout's 165 s: the quarter's order is unknown


def test_the_pregame_card_carries_the_favorite_s_line_when_the_sportsbook_has_one() -> None:
    board = _Board()
    board.feeds.odds = FavoriteLine(favorite=H, moneyline=-260, spread=-6.5)
    game = _game(status=GameStatus.SCHEDULED)
    board.feeds.rows[game.id] = SlateGame(
        game=game,
        status=FeedStatus.SCHEDULED,
        phase=BasketballPhase.SCHEDULED,
        pregame=Pregame(phase=BasketballPhase.SCHEDULED, tip=T0),
    )
    board.refresh(timedelta(0), game)
    card = board.card("pregame", game)
    assert card is not None and card.payload.line == board.feeds.odds


def test_the_meter_stands_beside_a_state_only_with_a_reading_no_newer_than_it_and_ages_out() -> None:
    board = _Board()
    early = MeterReading(WinProbability(home=60.0, away=40.0), board.clock.read())
    board.feeds.market.append(early)
    board.slate(_state())
    board.clock.advance(5 * S)
    board.feeds.market.append(MeterReading(WinProbability(home=70.0, away=30.0), board.clock.read()))  # after it
    board.refresh(26 * S)
    card = board.card()
    assert card is not None and card.payload.win_probability == early.value  # not the later one
    older = ClockReading(T0 - S, MonotonicTime(-1.0))
    board.feeds.market.append(MeterReading(WinProbability(home=55.0, away=45.0), older))  # handed on late
    board.refresh(S)
    assert board.card().payload.win_probability == early.value  # type: ignore[union-attr]  # an older one doesn't replace it
    board.refresh(4 * 60 * S)  # past the delay and three minutes since it arrived
    assert board.card().payload.win_probability is None  # type: ignore[union-attr]


# --- live: the observed run ---------------------------------------------------------------------------------------


def _scored(away: int, home: int, clock: int, period: int = 1) -> BasketballGameState:
    """A state in play whose points by period add up: every point in the period under way."""

    def side(score: int) -> BasketballSide:
        return BasketballSide(score=score, periods=(0,) * (period - 1) + (score,), timeouts=5)

    return BasketballGameState(phase=LIVE, period=period, away=side(away), home=side(home), clock=GameClock(clock))


def _home_run(
    board: _Board, *, away: int = 10, period: int = 1, clocks: tuple[int, int, int] = (6000, 5850, 5700)
) -> None:
    """Three slate reads 5 s apart, from 8 at home: LAL's 3, then 3 more, a 6-0 run once the last clears the delay."""
    for i, (home, clock) in enumerate(zip((8, 11, 14), clocks)):
        if i:
            board.refresh(5 * S)
        board.slate(_scored(away, home, clock, period))


def test_an_observed_run_rides_the_card_once_its_samples_clear_the_delay_and_goes_24_s_after_its_newest() -> None:
    board = _Board(lines=False)
    _home_run(board)  # the last read arrives at 10 s
    board.refresh(29 * S)
    payload = board.card().payload  # type: ignore[union-attr]
    assert payload.state.home.score == 11 and payload.run is None  # never ahead of the score beside it
    assert board.pipeline.next_deadline(board.clock.read()) == MonotonicTime(40.0)
    board.refresh(S)
    run = ScoringRun(team=H, scored=6, allowed=0, span_seconds=30)
    assert board.card().payload.run == run  # type: ignore[union-attr]
    assert board.pipeline.next_deadline(board.clock.read()) == MonotonicTime(52.0)  # the home score's green, a turn on
    board.refresh(12 * S)
    assert board.pipeline.next_deadline(board.clock.read()) == MonotonicTime(64.0)
    board.refresh(11 * S)
    assert board.card().payload.run == run  # type: ignore[union-attr]
    board.refresh(S)
    assert board.card().payload.run is None  # type: ignore[union-attr]


def test_an_answer_keeps_the_run_on_the_card_one_turn_as_the_interval_it_is() -> None:
    board = _Board(lines=False)
    _home_run(board)  # the last read arrives at 10 s
    board.refresh(5 * S)
    board.slate(_scored(12, 14, 5650))  # 15 s: the away side answers
    board.refresh(25 * S)
    assert board.card().payload.run == ScoringRun(team=H, scored=6, allowed=0, span_seconds=30)  # type: ignore[union-attr]
    board.refresh(5 * S)  # 45 s: the answer clears, beside the score it moves
    payload = board.card().payload  # type: ignore[union-attr]
    assert payload.state.away.score == 12
    assert payload.run == ScoringRun(team=H, scored=6, allowed=2, span_seconds=35)
    board.refresh(11 * S)
    assert board.card().payload.run is not None  # type: ignore[union-attr]
    board.refresh(S)  # one 12 s turn
    assert board.card().payload.run is None  # type: ignore[union-attr]


def test_a_host_s_gap_ends_the_run_on_the_card() -> None:
    board = _Board(lines=False)
    _home_run(board)
    board.refresh(30 * S)
    assert board.card().payload.run is not None  # type: ignore[union-attr]
    now = board.clock.read()
    board.pipeline.interrupted(Interruption(serial=1, reason=InterruptionReason.HOST_SUSPEND, before=now, after=now))
    board.refresh(S)
    assert board.card().payload.run is None  # type: ignore[union-attr]


@pytest.mark.parametrize("away, shown", [(18, True), (17, False)])  # four apart at the end, or three
def test_a_late_close_game_s_card_leaves_the_run_to_the_close_game_alert(away: int, shown: bool) -> None:
    board = _Board(lines=False)
    _home_run(board, away=away, period=4, clocks=(1300, 1150, 1000))  # it ends at Q4 1:40
    board.refresh(30 * S)
    run = board.card().payload.run  # type: ignore[union-attr]
    assert run == (ScoringRun(team=H, scored=6, allowed=0, span_seconds=30) if shown else None)
