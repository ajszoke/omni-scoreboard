"""What the board showed of NBA, recorded: each NBA card's view in words, a line a change at the display's word, its
going down to another card, a frame or an interruption, and nothing of another league's card."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from omni.app.display import RecordingDisplaySink
from omni.app.nba_recording import (
    BOARD_RECORDINGS,
    SHOWN_FILE,
    NbaPanelRecorder,
    NbaShown,
    PanelKind,
    ShownCard,
    ShownChange,
    ShownPanel,
    clock_text,
    line_text,
)
from omni.app.poller import Poller
from omni.app.quota import BalldontliePlan, QuotaLedger, account_limits
from omni.app.runner import NbaSource, board_plan, build_planned_loop, planned_nba_source, warm_up
from omni.cards.base import CardId, CardKind, ScoreboardCard
from omni.cards.basketball import (
    BasketballPregameCardPayload,
    BestPlayers,
    BlankPanel,
    BottomPanel,
    BoxLine,
    LineScorePanel,
    PlayerLinesPanel,
    TeamBoxPanel,
)
from omni.core.clock import ClockReading, FakeClock, MonotonicTime
from omni.core.enum import HomeAway, League, PanelProfile
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.basketball import BasketballGameState, BasketballPhase, BySide, GameClock, ScoringRun
from omni.domain.football import PlayTone
from omni.events.basketball import FieldGoalMade, ShotValue, TechnicalFoul, TimeoutTaken
from omni.providers.balldontlie_recording import NightFolders
from omni.renderers.live_basketball import _GREEN as GREEN
from omni.renderers.live_basketball import _WHITE as WHITE
from omni.renderers.live_basketball import greened_sides
from omni.tower.board import BoardFrame, FrameKind
from omni.tower.interruption import Interruption, InterruptionPolicy, InterruptionReason
from tests.basketball_fixtures import caption, game_card, live, nba_game, player, pregame_card, side
from tests.football_fixtures import nfl_game
from tests.test_app_nba_pipeline import S, _Board, _numerals, _state, _under_way
from tests.test_planned_nba import WEDNESDAY, _Bdl, _et, _line, _live, _tip

A, H = HomeAway.AWAY, HomeAway.HOME
T0 = datetime(2026, 12, 16, 2, 30, tzinfo=timezone.utc)  # 21:30 Eastern on the 15th
NIGHT = date(2026, 12, 15)
GRANT = player("J.Grant", 8, 4, 10, 1, 4, 0, 0, 0, 3, 2, 4, 0, 1, 2, minutes=31)
HOLIDAY = player("J.Holiday", -3, 2, 6, 1, 3, 2, 2, 1, 2, 5, 0, 0, 2, 1)
EDWARDS = player("A.Edwards", 12, 9, 16, 4, 9, 6, 6, 0, 4, 3, 1, 0, 2, 1, minutes=33)


def _reading(seconds: float) -> ClockReading:
    return ClockReading(T0 + timedelta(seconds=seconds), MonotonicTime(9000.0 + seconds))


def _in_play(**changes: Any) -> Any:
    """POR at MIN in the third, 6:07 left, POR's timeout on, MIN in the bonus."""
    changes.setdefault("timeout", A)
    return live(
        side(71, 3, False, (25, 24, 22)),
        side(68, 2, True, (20, 26, 22)),
        3,
        3670,
        home_win=55.0,
        fouls=(4, 2),
        **changes,
    )


def _folders(tmp_path: Path, clock: FakeClock | None = None) -> tuple[NightFolders, list[str]]:
    said: list[str] = []
    return NightFolders(tmp_path, clock or FakeClock(T0), log=said.append), said


def _shown(tmp_path: Path, day: date = NIGHT) -> list[dict[str, Any]]:
    path = tmp_path / day.isoformat() / SHOWN_FILE
    return [json.loads(line) for line in path.read_text().splitlines()]


# --- what a card shows ------------------------------------------------------------------------------------------


def test_a_live_card_in_words_its_clock_score_counts_and_a_scoring_caption_greening_its_side() -> None:
    three = FieldGoalMade(side=A, shooter="J.Grant", value=ShotValue.THREE, assister="J.Holiday")
    payload = _in_play(
        bottom=caption(three, GRANT, HOLIDAY), run=ScoringRun(team=A, scored=9, allowed=2, span_seconds=88), timeout=A
    )
    shown = ShownCard.of(game_card(payload), nba_game(), stale=True)
    assert shown.record() == {
        "kind": "live_game",
        "phase": "live",
        "stale": True,
        "clock": "Q3 6:07",
        "score": [71, 68],
        "green": [True, False],
        "timeouts": [3, 2],
        "fouls": [4, 2],
        "bonus": [False, True],
        "timeout": "away",
        "panel": {
            "kind": "caption",
            "tone": "score",
            "headline": "POR: 3-POINT FG GOOD",
            "detail": "J.Grant (J.Holiday asst.)",
            "lines": [line_text(GRANT), line_text(HOLIDAY)],
        },
        "run": "POR 9-2 LAST 1:28",
    }
    assert line_text(GRANT) == "J.Grant +8 31 MIN 9 PTS 4/10 FG 1/4 3PT 0/0 FT 3 REB 2 AST 4 STL 0 BLK 1 TO 2 PF"
    assert line_text(HOLIDAY).startswith("J.Holiday -3 7 PTS 2/6 FG")  # its minutes not known


def test_a_caption_that_scores_nothing_greens_no_side_and_a_technical_greens_the_shooters() -> None:
    timeout = ShownCard.of(game_card(_in_play(bottom=caption(TimeoutTaken(side=H, left=4)))), nba_game(), stale=False)
    assert timeout.green == BySide(False, False) and timeout.panel == ShownPanel(
        kind=PanelKind.CAPTION, tone=PlayTone.ALERT, headline="MIN: TIMEOUT", detail="4 LEFT"
    )
    assert timeout.panel.record() == {
        "kind": "caption",
        "tone": "alert",
        "headline": "MIN: TIMEOUT",
        "detail": "4 LEFT",
    }
    technical = TechnicalFoul(side=A, shooter="A.Edwards", made=True, game_made=7, game_attempted=8)
    assert ShownCard.of(game_card(_in_play(bottom=caption(technical))), nba_game(), stale=False).green == BySide(
        False, True
    )
    missed = replace(technical, made=False)
    assert ShownCard.of(game_card(_in_play(bottom=caption(missed))), nba_game(), stale=False).green == BySide(
        False, False
    )


def test_a_side_that_just_scored_is_recorded_green_whatever_the_panel_both_sides_when_both_are_drawn_so() -> None:
    def green(scored: BySide[bool], bottom: BottomPanel = LineScorePanel()) -> list[bool]:
        payload = replace(_in_play(bottom=bottom), just_scored=scored)
        record = ShownCard.of(game_card(payload), nba_game(), stale=False).record()
        drawn = greened_sides(payload)  # the renderer's own rule
        green: list[bool] = record["green"]
        assert green == [drawn.away, drawn.home]
        return green

    three = FieldGoalMade(side=A, shooter="J.Grant", value=ShotValue.THREE)
    assert green(BySide(False, True)) == [False, True]  # held green over the line score, before its caption
    assert green(BySide(True, False), BlankPanel()) == [True, False]  # over the blank that cleared a stale play
    assert green(BySide(True, True)) == [True, True]  # one read raised both
    assert green(BySide(False, True), caption(three)) == [True, True]  # one held, the other by its caption up


def test_each_stat_panel_in_words_each_line_led_by_its_clubs_code() -> None:
    def panel(bottom: Any) -> dict[str, Any]:
        shown = ShownCard.of(game_card(_in_play(bottom=bottom)), nba_game(), stale=False)
        assert shown.panel is not None and shown.green == BySide(False, False)
        return shown.panel.record()

    assert panel(LineScorePanel()) == {"kind": "line score", "lines": ["POR 25 24 22", "MIN 20 26 22"]}
    assert panel(TeamBoxPanel.of([GRANT, HOLIDAY], [EDWARDS])) == {
        "kind": "team box",
        "box_line": "first",
        "lines": ["POR 38% FG 2/7 3PT 6 REB 7 AST 3 TO", "MIN 56% FG 4/9 3PT 4 REB 3 AST 2 TO"],
    }
    assert panel(TeamBoxPanel.of([GRANT, HOLIDAY], [EDWARDS], BoxLine.SECOND)) == {  # in the board's column order
        "kind": "team box",
        "box_line": "second",
        "lines": ["POR 3 PF 2/2 FT 1 OREB 4 STL 0 BLK", "MIN 1 PF 6/6 FT 0 OREB 1 STL 0 BLK"],
    }
    duel = PlayerLinesPanel(rank=2, players=BySide(GRANT, None))
    assert panel(duel) == {"kind": "players", "rank": 3, "lines": [f"POR {line_text(GRANT)}", "MIN -"]}
    assert panel(BlankPanel()) == {"kind": "blank"}  # a stale play cleared: nothing drawn


@pytest.mark.parametrize(
    ("phase", "period", "clock", "text"),
    [
        (BasketballPhase.LIVE, 4, GameClock.of(0, 48, 2), "Q4 :48.2"),
        (BasketballPhase.LIVE, 5, None, "OT --:--"),
        (BasketballPhase.END_OF_PERIOD, 1, None, "END Q1"),
        (BasketballPhase.HALFTIME, 2, None, "HALF"),
        (BasketballPhase.FINAL, 4, None, "FINAL"),
        (BasketballPhase.FINAL, 6, None, "FINAL 2OT"),
    ],
)
def test_the_clock_as_the_board_names_it(
    phase: BasketballPhase, period: int, clock: GameClock | None, text: str
) -> None:
    state = BasketballGameState(
        phase=phase, period=period, away=side(101, 1, False, ()), home=side(99, 0, False, ()), clock=clock
    )
    assert clock_text(state) == text


def test_a_final_names_each_sides_best_and_halftime_its_end() -> None:
    final = live(
        side(101, 0, False, (25, 24, 22, 30)),
        side(99, 1, False, (20, 26, 22, 31)),
        4,
        None,
        home_win=None,
        phase=BasketballPhase.FINAL,
    )
    final = replace(final, best=BestPlayers(players=BySide(GRANT, None)))
    shown = ShownCard.of(game_card(final), nba_game(), stale=False)
    assert shown.kind is CardKind.FINAL and shown.clock == "FINAL"
    assert shown.record()["best"] == [f"POR {line_text(GRANT)}", "MIN -"]
    ends = T0 + timedelta(minutes=12)
    half = live(side(50, 3, False, (25, 25)), side(48, 2, False, (24, 24)), 2, None, home_win=None)
    half = replace(half, state=replace(half.state, phase=BasketballPhase.HALFTIME), break_ends_at=ends)
    record = ShownCard.of(game_card(half), nba_game(), stale=False).record()
    assert record["clock"] == "HALF" and record["break_ends"] == "2026-12-16T02:42:00.000Z"
    assert "fouls" in record and record["fouls"] == [None, None]


def test_a_pregame_card_shows_its_phase_and_tip_and_never_the_sportsbooks_line() -> None:
    tip = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)
    scheduled = pregame_card(BasketballPregameCardPayload(phase=BasketballPhase.SCHEDULED, tip=tip))
    shown = ShownCard.of(scheduled, nba_game(), stale=False)
    assert shown.record() == {"kind": "pregame", "phase": "scheduled", "tip": "2026-12-16T03:00:00.000Z"}
    postponed = pregame_card(BasketballPregameCardPayload(phase=BasketballPhase.POSTPONED, tip=None))
    assert ShownCard.of(postponed, nba_game(), stale=False).record() == {"kind": "pregame", "phase": "postponed"}


def test_a_line_says_what_it_shows_up_or_changed_and_nothing_going_down() -> None:
    names: dict[str, Any] = {
        "game": LeagueScopedId(League.NBA, nba_game().id.source, "21718185"),
        "card": CardId("nba:balldontlie:21718185:live"),
        "matchup": BySide("POR", "MIN"),
    }
    shown = ShownCard.of(game_card(_in_play()), nba_game(), stale=False)
    with pytest.raises(ValueError, match="says what it shows"):
        NbaShown(change=ShownChange.DOWN, at=_reading(0), shown=shown, **names)
    with pytest.raises(ValueError, match="says what it shows"):
        NbaShown(change=ShownChange.UP, at=_reading(0), **names)
    with pytest.raises(ValueError, match="only a card going down"):
        NbaShown(change=ShownChange.CHANGED, at=_reading(0), shown=shown, replaced_by=FrameKind.IDLE, **names)
    line = NbaShown(change=ShownChange.DOWN, at=_reading(1.25), interruption=InterruptionReason.OUTPUT_LOSS, **names)
    assert line.record() == {
        "change": "down",
        "at": "2026-12-16T02:30:01.250Z",
        "monotonic": 9001.25,
        "game": "21718185",
        "card": "nba:balldontlie:21718185:live",
        "matchup": "POR@MIN",
        "interruption": "output loss",
    }


# --- the recorder ---------------------------------------------------------------------------------------------------


def _filed(card: Any, day: date = NIGHT) -> Any:
    return replace(card, contest=replace(card.contest, provider_date=day))


def test_a_line_a_change_up_changed_and_down_each_at_the_displays_word(tmp_path: Path) -> None:
    folders, said = _folders(tmp_path)
    recorder = NbaPanelRecorder(folders)
    card = _filed(game_card(_in_play()))
    recorder.shown(card, _reading(0), stale=False)
    recorder.shown(card, _reading(0.1), stale=False)  # the same frame's card: nothing new
    recorder.shown(replace(card, timing=card.timing), _reading(0.2), stale=False)  # staged afresh, the same view
    recorder.shown(replace(card, payload=_in_play(bottom=LineScorePanel(), timeout=None)), _reading(6), stale=False)
    recorder.shown(replace(card, payload=_in_play(bottom=LineScorePanel(), timeout=None)), _reading(7), stale=True)
    recorder.shown(BoardFrame(kind=FrameKind.HELD, reason="held"), _reading(12), stale=False)
    recorder.shown(BoardFrame(kind=FrameKind.IDLE, reason="idle"), _reading(13), stale=False)  # nothing up
    lines = _shown(tmp_path)
    assert [(line["change"], line["monotonic"], line.get("timeout"), line.get("stale")) for line in lines] == [
        ("up", 9000.0, "away", None),
        ("changed", 9006.0, None, None),
        ("changed", 9007.0, None, True),
        ("down", 9012.0, None, None),
    ]
    assert lines[-1] == {
        "change": "down",
        "at": "2026-12-16T02:30:12.000Z",
        "monotonic": 9012.0,
        "game": "POR-MIN",
        "card": "nba:balldontlie:POR-MIN:live",
        "matchup": "POR@MIN",
        "replaced_by": "held",
    }
    assert said == []


def test_another_leagues_card_takes_an_nba_card_down_and_is_never_written(tmp_path: Path) -> None:
    folders, _ = _folders(tmp_path)
    recorder = NbaPanelRecorder(folders)
    nba = _filed(game_card(_in_play()))
    other = replace(nba, contest=nfl_game(), id=CardId("nfl-g1:live"))
    odd = replace(nba, payload="not a basketball payload", id=CardId("nba:odd"))
    recorder.shown(nba, _reading(0), stale=False)
    recorder.shown(other, _reading(12), stale=False)
    recorder.shown(nba, _reading(24), stale=False)
    recorder.shown(odd, _reading(36), stale=False)
    lines = _shown(tmp_path)
    assert [(line["change"], line["monotonic"]) for line in lines] == [
        ("up", 9000.0),
        ("down", 9012.0),
        ("up", 9024.0),
        ("down", 9036.0),
    ]
    assert "nfl" not in json.dumps(lines) and "replaced_by" not in lines[1]


def test_one_nba_card_after_another_takes_the_first_down_and_puts_the_second_up(tmp_path: Path) -> None:
    folders, _ = _folders(tmp_path)
    recorder = NbaPanelRecorder(folders)
    first = _filed(game_card(_in_play()))
    second = _filed(game_card(_in_play(), away="DEN", home="POR"), date(2026, 12, 14))
    recorder.shown(first, _reading(0), stale=False)
    recorder.shown(second, _reading(12), stale=False)
    assert [(line["change"], line["matchup"]) for line in _shown(tmp_path)] == [("up", "POR@MIN"), ("down", "POR@MIN")]
    assert [(line["change"], line["matchup"]) for line in _shown(tmp_path, date(2026, 12, 14))] == [("up", "DEN@POR")]


def test_a_card_of_a_game_filed_under_no_date_goes_in_tonights_night(tmp_path: Path) -> None:
    folders, _ = _folders(tmp_path)
    NbaPanelRecorder(folders).shown(game_card(_in_play()), _reading(0), stale=False)
    assert [line["change"] for line in _shown(tmp_path, folders.today())] == ["up"]


def _interruption(before: float, reason: InterruptionReason = InterruptionReason.OUTPUT_LOSS) -> Interruption:
    return Interruption(serial=1, reason=reason, before=_reading(before), after=_reading(before + 30))


def test_an_interruption_takes_the_card_down_as_of_the_last_moment_it_was_known_shown(tmp_path: Path) -> None:
    folders, _ = _folders(tmp_path)
    recorder = NbaPanelRecorder(folders)
    card = _filed(game_card(_in_play()))
    recorder.interrupted(_interruption(0))  # nothing up: nothing to take down
    recorder.shown(card, _reading(0), stale=False)
    recorder.shown(replace(card, payload=_in_play(timeout=None)), _reading(5), stale=False)
    recorder.interrupted(_interruption(3, InterruptionReason.HOST_SUSPEND))  # before its last line: its last line
    recorder.shown(card, _reading(40), stale=False)
    recorder.interrupted(_interruption(45))
    lines = _shown(tmp_path)
    assert [(line["change"], line["monotonic"], line.get("interruption")) for line in lines] == [
        ("up", 9000.0, None),
        ("changed", 9005.0, None),
        ("down", 9005.0, "host suspend"),
        ("up", 9040.0, None),
        ("down", 9045.0, "output loss"),
    ]


class _Failing(NightFolders):
    def append(self, day: date, file: str, record: Any) -> None:
        raise RuntimeError("a bug in the record")


def test_a_recorder_that_fails_is_off_for_the_run_said_once_and_never_raises(tmp_path: Path) -> None:
    said: list[str] = []
    folders = _Failing(tmp_path, FakeClock(T0), log=said.append)
    recorder = NbaPanelRecorder(folders)
    card = _filed(game_card(_in_play()))
    recorder.shown(card, _reading(0), stale=False)
    recorder.shown(card, _reading(1), stale=True)
    recorder.interrupted(_interruption(2))
    assert said == ["nba recording: off for the rest of the run (RuntimeError: a bug in the record)"]


def test_an_interruption_the_recorder_cant_read_turns_it_off_for_the_run(tmp_path: Path) -> None:
    folders, said = _folders(tmp_path)
    recorder = NbaPanelRecorder(folders)
    recorder.shown(_filed(game_card(_in_play())), _reading(0), stale=False)

    class _Explodes:
        @property
        def before(self) -> ClockReading:
            raise RuntimeError("an interruption that can't be read")

    recorder.interrupted(_Explodes())  # type: ignore[arg-type]
    assert said == ["nba recording: off for the rest of the run (RuntimeError: an interruption that can't be read)"]
    recorder.interrupted(_interruption(5))
    assert [line["change"] for line in _shown(tmp_path)] == ["up"]


def test_the_boards_recording_sits_beside_the_recorders_nights() -> None:
    assert BOARD_RECORDINGS.parts[-5:] == ("build", "recordings", "balldontlie", "nba", "board")


# --- on the board ---------------------------------------------------------------------------------------------------


def test_the_board_tells_its_recorder_each_frame_the_display_took_and_each_interruption(tmp_path: Path) -> None:
    clock = FakeClock(_et(WEDNESDAY, 19, 30), suspend_inclusive=MonotonicTime(0.0))
    bdl = _Bdl(clock, days={WEDNESDAY.isoformat(): [_live(1, "UTA", "LAL", _tip(WEDNESDAY, 19))]})
    bdl.stats[1] = [_line(10, 100, 1, 2)]
    ledger = QuotaLedger(account_limits(balldontlie=BalldontliePlan.ALL_STAR))
    plan = board_plan(ledger=ledger, mlb=None, nfl=False, nba=BalldontliePlan.ALL_STAR)
    planned = planned_nba_source(plan, clock, bdl, ledger=ledger, tier=BalldontliePlan.ALL_STAR, log=lambda _: None)
    folders = NightFolders(tmp_path, clock, log=pytest.fail)
    loop = build_planned_loop(
        None,
        RecordingDisplaySink(PanelProfile.QUAD_128X64),
        nba=NbaSource.of(planned),
        nba_delay=DurationSeconds(10),
        interruptions=InterruptionPolicy(),
        watchers=(NbaPanelRecorder(folders),),
    )
    poller = Poller(plan, clock)
    warm_up(loop, poller, clock)
    clock.advance(timedelta(seconds=11))
    poller.run_due()
    loop.refresh(clock.read())
    up = clock.read()
    loop.paint(up)
    clock.suspend(timedelta(minutes=30))
    clock.advance(timedelta(seconds=1))
    loop.refresh(clock.read())
    loop.paint(clock.read())
    lines = _shown(tmp_path, WEDNESDAY)
    assert [(line["change"], line["matchup"], line.get("interruption")) for line in lines[:2]] == [
        ("up", "UTA@LAL", None),
        ("down", "UTA@LAL", "host suspend"),
    ]
    assert lines[0]["monotonic"] == round(up.monotonic.seconds, 3) and lines[0]["kind"] == "live_game"


def test_a_point_held_back_behind_its_caption_is_recorded_as_the_score_the_card_shows_not_the_slates(
    tmp_path: Path,
) -> None:
    """An and-one read score first, through the live pipeline: the read that brings its free throw tells the and-one,
    so the slate's 13 has cleared the delay (at 71 s) before the and-one's caption goes up; but the free throw's point
    waits behind that caption, so the card shows 12 beside its basket and 13 beside its free throw. The record says
    what each profile drew, not what the slate said."""
    board = _Board()
    folders = NightFolders(tmp_path, board.clock, log=pytest.fail)
    recorder = NbaPanelRecorder(folders)
    drawn: dict[float, ScoreboardCard[Any]] = {}

    def frames(seconds: int) -> None:
        """The card on the board for ``seconds``: a refresh and a frame the display took each second, told to the
        recorder as the loop tells it, before the pipeline hears of it."""
        for _ in range(seconds):
            board.refresh(S)
            card = board.card()
            assert card is not None
            at = board.clock.read()
            recorder.shown(card, at, stale=False)
            board.show()
            drawn[at.monotonic.seconds] = card

    _under_way(board)  # the card up at 31 s
    up = board.card()
    assert up is not None
    recorder.shown(up, board.clock.read(), stale=False)
    board.slate(_state(scores=(12, 8)))  # 31 s: the slate's score first
    frames(5)
    fouler = player("H.Home", 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    shooter = player("A.Shooter", 0, 1, 2, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0)
    board.players((1, A, shooter), (2, H, fouler))  # 36 s: the basket and the foul it drew
    board.slate(_state(scores=(12, 8)))
    frames(5)
    board.players((1, A, player("A.Shooter", 0, 1, 2, 0, 0, 1, 1, 0, 1, 0, 0, 0, 0, 0)))  # 41 s: its free throw
    board.slate(_state(scores=(13, 8)))  # clear of the delay at 71 s
    frames(48)
    lines = _shown(tmp_path, folders.today())
    assert [
        (line["monotonic"], line["score"], line["green"], line["panel"]["kind"], line["panel"].get("headline"))
        for line in lines
        if line["monotonic"] >= 61
    ] == [
        (61.0, [12, 8], [True, False], "team box", None),  # the 12 clears the delay: green before its play is told
        (66.0, [12, 8], [True, False], "team box", None),  # the box's second line as read at 36 s: the drawn foul
        (67.0, [12, 8], [True, False], "players", None),
        (73.0, [12, 8], [True, False], "caption", "UTA: 2PT FG + FOUL"),  # no line at 71 s: the 13 wasn't shown
        (79.0, [13, 8], [True, False], "caption", "UTA: FT 1 GOOD"),  # its point beside its own caption
        (85.0, [13, 8], [False, False], "line score", None),
    ]
    assert lines[-5]["panel"]["lines"][1].startswith("LAL 1 PF")
    held = drawn[71.0].payload  # the slate's 13 just clear of the delay: the card up keeps its point back
    assert isinstance(held.bottom, PlayerLinesPanel)
    assert held.state.away.score == 12 and held.state.away.periods == (12,)
    assert lines[-1]["panel"]["lines"] == [
        "UTA 13",
        "LAL 8",
    ]  # the record's line score, its point back after its caption
    for line in lines[-3:-1]:  # beside the and-one, then its free throw
        away, home = line["score"]
        colors = {str(away): GREEN if line["green"][0] else WHITE, str(home): GREEN if line["green"][1] else WHITE}
        for profile in PanelProfile:
            assert _numerals(drawn[line["monotonic"]], profile) == colors
