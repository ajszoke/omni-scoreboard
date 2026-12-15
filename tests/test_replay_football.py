"""Football replay: the trace format, the replay feed, and the board's decisions on PIT@CIN."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from omni.app.football_feed import FeedResult
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import GameStatus, HomeAway, League, PanelProfile
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.contest import TeamGame
from omni.domain.football import (
    FootballGameState,
    FootballInterval,
    PlaySummary,
    PlayTone,
    SetPiece,
    TeamChallenges,
    TeamTimeouts,
)
from omni.domain.football_box import FootballBox, MatchupLine, PlayerGameLine, PlayMatchup, PlayRole
from omni.events.football import FootballEvent, FootballEventKind
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflmeta import FeedNote, FeedNoteKind, NflLiveSnapshot, NflPhase
from omni.replay.football import (
    REPLAY_SOURCE,
    EntryLabels,
    FootballTrace,
    ReplayFeed,
    _Cards,
    answer_record,
    football_versions,
    header_record,
    load_trace,
    replay_board,
)

FIXTURES = Path(__file__).parent / "fixtures" / "replay"
PIT_CIN = FIXTURES / "football-2026-11-15-pit-cin.trace.jsonl"
START = datetime(2026, 11, 16, 1, 0, tzinfo=timezone.utc)
S = timedelta(seconds=1)
TEAMS = NflTeamRegistry.default(source=REPLAY_SOURCE)
GAME = TeamGame(
    id=LeagueScopedId(League.NFL, REPLAY_SOURCE, "test"),
    league=League.NFL,
    status=GameStatus.PREGAME,
    scheduled_start=START + timedelta(minutes=10),
    away=TEAMS.resolve("PIT"),
    home=TEAMS.resolve("CIN"),
)


def _play(key: str, *, players: bool = True, kind: FootballEventKind = FootballEventKind.PLAY) -> FootballEvent:
    return FootballEvent(
        key=key,
        kind=kind,
        summary=PlaySummary(tone=PlayTone.STANDARD, headline=f"PLAY {key}", detail=f"detail {key}"),
        players_line=f"players {key}" if players else None,
    )


def _answer(
    at: timedelta,
    state: FootballGameState | None,
    *events: FootballEvent,
    phase: NflPhase = NflPhase.IN,
    **fields: object,
) -> FeedResult:
    received = START + at
    snapshot = NflLiveSnapshot(
        game=GAME,
        phase=phase,
        state=state,
        events=events,
        caught_up=bool(fields.pop("caught_up", True)),
        break_ends_at=fields.pop("break_ends_at", None),  # type: ignore[arg-type]
        observed_at=fields.pop("observed_at", None),  # type: ignore[arg-type]
        poll_every=DurationSeconds(10),
        settled=bool(fields.pop("settled", False)),
        notes=fields.pop("notes", ()),  # type: ignore[arg-type]
    )
    return FeedResult(asked_at=received, received_at=received, next_ask=received + 10 * S, snapshot=snapshot, **fields)  # type: ignore[arg-type]


def _state(**fields: object) -> FootballGameState:
    base: dict[str, object] = {"period": 1, "clock_seconds": 900, "away_score": 0, "home_score": 0}
    return FootballGameState(**{**base, **fields})  # type: ignore[arg-type]


def _trace(*answers: FeedResult) -> list[str]:
    header = header_record(GAME, name="test", start=START)
    return [json.dumps(header)] + [json.dumps(answer_record(answer, START)) for answer in answers]


def test_the_board_decides_pit_cin_as_it_did() -> None:
    """The board's decisions on the minimized PIT@CIN trace, against the baseline taken before any change."""
    decisions = replay_board(load_trace(PIT_CIN.read_text().splitlines()))
    expected = (FIXTURES / "football-2026-11-15-pit-cin.decisions.txt").read_text().splitlines()
    assert decisions == expected


def test_a_football_replay_opens_with_what_made_its_decisions() -> None:
    """The NFL runner's own policy, the replay's settings and the rule table; not the code's commit."""
    decisions = replay_board(load_trace(PIT_CIN.read_text().splitlines()))
    assert decisions[0] == football_versions(PanelProfile.QUAD_128X64).header()
    assert decisions[0] == (
        "versions: policy omni-nfl-solo/1 | config omni-config/1 76a93823d4d8 | rules omni-rules/2026.1"
        " | models none"
    )
    assert football_versions(PanelProfile.QUAD_128X64).config.canonical() == (
        "delay=0s;meter=off;meter_lag=15s;profile=quad_128x64;scroll_speed=slow"
    )
    delayed = football_versions(PanelProfile.QUAD_128X64, delay=timedelta(seconds=30))
    assert delayed.config.digest != football_versions(PanelProfile.QUAD_128X64).config.digest


def test_a_board_stepped_only_when_something_is_due_decides_as_one_stepped_every_frame() -> None:
    """Its deadlines miss nothing. On PIT@CIN through the first quarter's close-out, stepping at each
    arrival and each deadline gives what stepping every 10 ms gives, to within that frame."""
    trace = load_trace(PIT_CIN.read_text().splitlines())
    cut = trace.start + timedelta(seconds=2900)
    part = dataclasses.replace(trace, answers=tuple(a for a in trace.answers if a.received_at <= cut))
    framed_header, *framed = replay_board(part, fps=100, tail=timedelta(seconds=60))
    stepped_header, *stepped = replay_board(part, fps=None, tail=timedelta(seconds=60))
    assert stepped_header == framed_header  # the frame rate isn't a setting that changes a decision
    assert [line[9:] for line in stepped] == [line[9:] for line in framed]
    assert all(abs(_centiseconds(a) - _centiseconds(b)) <= 1 for a, b in zip(stepped, framed, strict=True))
    assert any(line.endswith("end_of_quarter") for line in stepped)


def _centiseconds(line: str) -> int:
    return round(float(line[:9]) * 100)


def test_a_trace_reads_back_every_answer_as_written() -> None:
    full = _state(
        period=2,
        clock_seconds=431,
        away_score=7,
        home_score=3,
        possession=HomeAway.HOME,
        down=3,
        distance=8,
        yards_to_goal=41,
        timeouts=TeamTimeouts(away=2, home=3),
        challenges=TeamChallenges(away=2, home=1),
    )
    kickoff = _state(period=3, away_score=7, home_score=3, possession=HomeAway.AWAY, set_piece=SetPiece.KICKOFF)
    half = _state(
        period=2,
        clock_seconds=0,
        away_score=7,
        home_score=3,
        interval=FootballInterval.HALFTIME,
        receiving=HomeAway.HOME,
    )
    stoppage = FootballEvent(
        key="t",
        kind=FootballEventKind.OFFICIAL_TIMEOUT,
        summary=PlaySummary(tone=PlayTone.ALERT, headline="OFFICIAL TIMEOUT"),
    )
    late = START + 70 * S
    dated = dataclasses.replace(
        _play("1"), written_at=START + 7.5 * S, scored_or_turned_over=True, scored=True, changes_hands=True
    )
    answers = [
        _answer(0 * S, None, phase=NflPhase.PRE, caught_up=False),
        _answer(10 * S, full, dated, stoppage, observed_at=START + 2 * S),
        FeedResult(
            asked_at=START + 20 * S, received_at=START + 21 * S, next_ask=START + 50 * S, snapshot=None, error="down"
        ),
        _answer(
            30 * S, half, break_ends_at=START + 900 * S, holding=True, notes=(FeedNote(FeedNoteKind.LATE_PLAY, "x"),)
        ),
        _answer(40 * S, half, held=True, holding=True),
        _answer(late - START, kickoff, phase=NflPhase.POST, settled=True),
    ]
    trace = load_trace(_trace(*answers))
    assert trace.start == START and trace.game.away.abbreviation == "PIT" and trace.game.home.abbreviation == "CIN"
    assert trace.game.scheduled_start == GAME.scheduled_start
    for read, written in zip(trace.answers, answers, strict=True):
        assert (read.asked_at, read.received_at, read.next_ask) == (
            written.asked_at,
            written.received_at,
            written.next_ask,
        )
        assert (read.error, read.held, read.holding) == (written.error, written.held, written.holding)
        if written.snapshot is None:
            assert read.snapshot is None
            continue
        assert read.snapshot is not None
        assert read.snapshot.state == written.snapshot.state
        assert read.snapshot.events == written.snapshot.events
        assert read.snapshot.notes == written.snapshot.notes
        assert read.snapshot.phase is written.snapshot.phase
        assert (
            read.snapshot.game.status
            is {"pre": GameStatus.PREGAME, "in": GameStatus.LIVE, "post": GameStatus.FINAL}[
                written.snapshot.phase.value
            ]
        )
        for name in ("caught_up", "settled", "break_ends_at", "observed_at", "poll_every"):
            assert getattr(read.snapshot, name) == getattr(written.snapshot, name)


def test_only_a_football_trace_with_offsets_on_its_instants_loads() -> None:
    with pytest.raises(ValueError, match="not a football trace"):
        load_trace([])
    with pytest.raises(ValueError, match="not a football trace"):
        load_trace([json.dumps({"football_trace": 99})])
    header = header_record(GAME, name="test", start=START) | {"start": "2026-11-16T01:00:00"}
    with pytest.raises(ValueError, match="carry their offset"):
        load_trace([json.dumps(header)])


def test_a_trace_naming_an_official_timeout_by_its_former_name_reads_it_as_one() -> None:
    stoppage = FootballEvent(
        key="t",
        kind=FootballEventKind.OFFICIAL_TIMEOUT,
        summary=PlaySummary(tone=PlayTone.STANDARD, headline="OFFICIAL TIMEOUT"),
    )
    header, line = _trace(_answer(10 * S, _state(), stoppage))
    older = json.loads(line)
    assert older["snapshot"]["events"][0]["kind"] == "official_timeout"  # written under its own name
    older["snapshot"]["events"][0]["kind"] = "tv_timeout"  # as an older trace names it
    (read,) = load_trace([header, json.dumps(older)]).answers
    assert read.snapshot is not None and read.snapshot.events == (stoppage,)


def test_a_trace_giving_halftimes_receiver_the_ball_reads_it_as_the_receiver() -> None:
    half = _state(period=2, clock_seconds=0, interval=FootballInterval.HALFTIME, receiving=HomeAway.AWAY)
    header, line = _trace(_answer(10 * S, half))
    older = json.loads(line)
    assert older["snapshot"]["state"]["receiving"] == "away"  # written as the receiver
    older["snapshot"]["state"]["possession"] = older["snapshot"]["state"].pop("receiving")  # as an older trace has it
    (read,) = load_trace([header, json.dumps(older)]).answers
    assert read.snapshot is not None and read.snapshot.state == half


def _reading(at: timedelta) -> ClockReading:
    """The replay clock's reading ``at`` into the trace: its monotonic clock counts from the start."""
    return ClockReading(START + at, MonotonicTime(at.total_seconds()))


def test_the_replay_feed_hands_over_answers_as_they_arrive() -> None:
    answers = [_answer(10 * S, _state()), _answer(20 * S, _state()), _answer(20 * S, _state(clock_seconds=880))]
    feed = ReplayFeed(answers)
    assert feed.collect(_reading(9 * S)) == []
    assert [answer.snapshot for answer in feed.collect(_reading(10 * S))] == [answers[0].snapshot]
    later = feed.collect(_reading(25 * S))
    assert [answer.snapshot for answer in later] == [answers[1].snapshot, answers[2].snapshot]
    assert [answer.received_monotonic for answer in later] == [MonotonicTime(20.0)] * 2  # when each arrived
    assert feed.collect(_reading(60 * S)) == []


def _worded(key: str, kind: FootballEventKind = FootballEventKind.PLAY, *, players: bool = True) -> FootballEvent:
    """An entry worded as the feed words one, with a phrase no decision may quote."""
    return FootballEvent(
        key=key,
        kind=kind,
        summary=PlaySummary(tone=PlayTone.STANDARD, headline="RUSH +4", detail=f"J.Doe ZEBRA CROSSING {key}"),
        players_line=f"J.Doe ZEBRA 4 yds {key}" if players else None,
    )


def test_a_replay_lists_each_change_of_strip_and_field_and_each_drop_naming_entries_by_kind_and_order() -> None:
    snap = _state(possession=HomeAway.AWAY, down=1, distance=10, yards_to_goal=75)
    try_after = _state(away_score=6)
    timeout = _worded("t", FootballEventKind.OFFICIAL_TIMEOUT, players=False)
    lines = replay_board(
        load_trace(
            _trace(
                _answer(0 * S, _state(interval=FootballInterval.END_OF_QUARTER), _worded("a")),  # starts in a break
                _answer(10 * S, _state(possession=HomeAway.AWAY, set_piece=SetPiece.KICKOFF, yards_to_goal=65)),
                _answer(20 * S, snap, _worded("1", players=False)),
                _answer(40 * S, try_after, _worded("2")),
                _answer(80 * S, try_after, timeout),
            )
        ),
        tail=40 * S,
    )
    assert lines[1:] == [
        "     0.00  drop   PLAY 1 | detail 1 (unseen: during a break)",
        "     0.00  field  Q1 0-0 end_of_quarter",
        "     0.00  strip  -",
        "    10.00  field  Q1 0-0 kickoff away",
        "    20.00  field  Q1 0-0 away 1&10 @75",
        "    20.00  strip  PLAY 2 | detail 2",
        "    40.00  field  Q1 6-0 -",
        "    40.00  strip  PLAY 3 | detail 3",
        "    60.00  strip  PLAY 3 | players 3",
        "    80.00  strip  OFFICIAL TIMEOUT 4 | detail 4",
    ]
    assert not any("ZEBRA" in line or "RUSH" in line for line in lines)  # never the feed's words


def test_entry_labels_number_each_entry_once_by_its_first_appearance() -> None:
    labels = EntryLabels()
    first, again = labels.event(_worded("x")), labels.event(_worded("x", players=False))
    assert (first.summary.headline, first.summary.detail, first.players_line) == ("PLAY 1", "detail 1", "players 1")
    assert (again.summary.headline, again.players_line, first.key) == ("PLAY 1", None, "x")  # the key is kept
    bare = FootballEvent(
        key="s", kind=FootballEventKind.SCORE, summary=PlaySummary(tone=PlayTone.SCORE, headline="PIT +3")
    )
    assert labels.event(bare).summary == PlaySummary(tone=PlayTone.SCORE, headline="SCORE 2")
    failed = FeedResult(asked_at=START, received_at=START, next_ask=START, snapshot=None, error="down")
    assert labels.answer(failed) is failed


def test_entry_labels_drop_the_game_s_numbers_and_a_play_s_players() -> None:
    passer = PlayerGameLine(name="J.Doe", side=HomeAway.AWAY, completions=3, attempts=5, passing_yards=40)
    matchup = PlayMatchup(
        first=MatchupLine(won=True, role=PlayRole.PASSER, line=passer),
        second=MatchupLine(won=True, role=PlayRole.RECEIVER, line=dataclasses.replace(passer, name="R.Roe")),
    )
    worded = _worded("x")
    played = dataclasses.replace(worded, summary=dataclasses.replace(worded.summary, matchup=matchup))
    answer = _answer(S, _state(), played)
    assert answer.snapshot is not None
    boxed = dataclasses.replace(
        answer, snapshot=dataclasses.replace(answer.snapshot, box=FootballBox(recent=(passer,)))
    )
    labeled = EntryLabels().answer(boxed).snapshot
    assert labeled is not None and labeled.box is None and labeled.events[0].summary.matchup is None


def test_a_replay_of_no_answers_decides_nothing() -> None:
    empty = FootballTrace(start=START, game=GAME, answers=())
    header = football_versions(PanelProfile.QUAD_128X64).header()
    assert replay_board(empty, tail=S) == [header] and replay_board(empty, fps=None) == [header]


def test_the_stand_in_renderer_draws_for_its_profile() -> None:
    assert _Cards(PanelProfile.SINGLE_64X32).supported_profiles == frozenset({PanelProfile.SINGLE_64X32})
