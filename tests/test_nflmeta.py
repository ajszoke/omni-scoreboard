"""NFLMeta's live feed: reading a game, the halftime hold, following the play feed, and injuries."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from omni.core.clock import ClockReading, FakeClock, MonotonicTime
from omni.core.enum import GameStatus, HomeAway, SeasonStage
from omni.core.time import DurationSeconds
from omni.domain.basketball import BySide
from omni.domain.coverage import CoverageMap, FieldCoverage
from omni.domain.football import (
    FootballField,
    FootballGameState,
    FootballInterval,
    SetPiece,
    TeamChallenges,
    TeamTimeouts,
)
from omni.domain.football_box import FootballBox
from omni.events.football import FootballEventKind
from omni.models.states import HalfReceiver, ReceiverBasis
from omni.providers.base import ProviderError
from omni.policy.season_stage import in_preseason
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflmeta import (
    CORRECTION_WATCH,
    FINAL_DRAIN,
    HALFTIME_GRACE,
    HALFTIME_HOLD,
    MISMATCH_RETRY,
    NFLMETA_SOURCE,
    FeedNoteKind,
    InjuryStatus,
    NflMetaLiveProvider,
    NflPhase,
    PlayFeedPace,
    PlaySyncStatus,
    SCORE_BACKSTOP,
)

T0 = datetime(2026, 11, 16, 2, 0, tzinfo=timezone.utc)
GAME = 22920


def _at(moment: datetime) -> ClockReading:
    """The clock's two readings at ``moment``; the monotonic one counts from T0."""
    return ClockReading(utc=moment, monotonic=MonotonicTime((moment - T0).total_seconds()))


def _row(**changes: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "game_id": GAME,
        "kickoff_at": "2026-11-16T01:20:00.000Z",
        "away_team": {"abbr": "PIT", "score": 0},
        "home_team": {"abbr": "CIN", "score": 10},
        "phase": "in",
        "period": 2,
        "clock": "13:09",
        "status_detail": "13:09 - 2nd",
        "situation": {"possession_abbr": "CIN", "down": 2, "distance": 6, "text": "2nd & 6", "yardline_100": 75},
        "play_sync": {"status": "awaiting_play", "last_play_id": None},
        "observed_at": "2026-11-16T02:08:51.210Z",
    }
    row.update(changes)
    return row


def _synced(play_id: str, status: str = "matched", **changes: Any) -> dict[str, Any]:
    return _row(play_sync={"status": status, "last_play_id": play_id}, **changes)


def _scores(*rows: Any, poll: Any = 10) -> dict[str, Any]:
    return {"data": list(rows), "meta": {"recommended_poll_seconds": poll}}


def _change(play_id: Any, number: Any, description: str, revision: int = 1, **play: Any) -> dict[str, Any]:
    return {
        "source_play_id": play_id,
        "revision": revision,
        "play": {"play_number": number, "play_type": "rush", "quarter": 2, "description": description, **play},
    }


def _page(*changes: Any, more: bool = False, cursor: str | None = "c") -> dict[str, Any]:
    return {"data": list(changes), "meta": {"has_more": more, "next_cursor": cursor}}


class FakeFeed:
    """Answers each path from a queue of responses (the last repeats), recording every request."""

    def __init__(self) -> None:
        self.scores: list[Any] = []
        self.plays: list[Any] = [_page()]
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, path: str, query: Mapping[str, str | int]) -> Any:
        self.requests.append((path, dict(query)))
        queue = self.plays if "/play-changes" in path else self.scores
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def play_reads(self) -> int:
        return sum("/play-changes" in path for path, _ in self.requests)


def _provider(feed: FakeFeed, **kwargs: Any) -> NflMetaLiveProvider:
    return NflMetaLiveProvider(NflTeamRegistry.default(source=NFLMETA_SOURCE), fetch=feed, **kwargs)


def test_finds_a_game_by_either_spelling_of_its_clubs() -> None:
    feed = FakeFeed()
    feed.scores = [_scores({"game_id": 1, "away_team": {"abbr": "LA"}, "home_team": {}}, "junk", _row())]
    provider = _provider(feed)
    assert provider.find_game("pit", "CIN") == GAME
    assert provider.find_game("DAL", "NYG") is None


def test_reads_a_live_game_into_the_football_state() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row(), poll=7)]
    snapshot = _provider(feed).poll(GAME, _at(T0))
    assert snapshot.phase is NflPhase.IN
    assert snapshot.game.status is GameStatus.LIVE
    assert snapshot.game.away.abbreviation == "PIT"
    assert snapshot.poll_every == DurationSeconds(7)
    assert snapshot.observed_at == datetime(2026, 11, 16, 2, 8, 51, 210000, tzinfo=timezone.utc)
    state = snapshot.state
    assert state is not None
    assert (state.period, state.clock_seconds, state.away_score, state.home_score) == (2, 789, 0, 10)
    assert (state.possession, state.down, state.distance, state.yards_to_goal) == (HomeAway.HOME, 2, 6, 75)
    assert state.timeouts == TeamTimeouts(away=3, home=3)
    assert state.challenges == TeamChallenges(away=2, home=2)
    assert snapshot.events == ()


@pytest.mark.parametrize(
    ("situation", "expected"),
    [
        ({"possession_abbr": "PIT", "down": 1, "distance": 10, "yardline_100": 30}, (HomeAway.AWAY, 1, 10, 30)),
        (
            {"possession_abbr": "PIT", "down": None, "distance": None, "yardline_100": 65},
            (HomeAway.AWAY, None, None, 65),
        ),
        ({"possession_abbr": "PIT", "down": 2, "distance": 3, "yardline_100": 0}, (HomeAway.AWAY, 2, 3, None)),
        ({"possession_abbr": "PIT", "down": 1, "distance": 10, "yardline_100": None}, (HomeAway.AWAY, 1, 10, None)),
        ({"possession_abbr": "PIT", "down": 1, "distance": None, "yardline_100": 40}, (HomeAway.AWAY, None, None, 40)),
        ({"possession_abbr": "DAL", "down": 2, "distance": 3, "yardline_100": 40}, (None, None, None, None)),
        ({"possession_abbr": None, "down": 2, "distance": 3, "yardline_100": 40}, (None, None, None, None)),
        (None, (None, None, None, None)),
    ],
)
def test_keeps_only_a_situation_it_can_place(situation: Any, expected: tuple[Any, ...]) -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row(situation=situation))]
    state = _provider(feed).poll(GAME, _at(T0)).state
    assert state is not None
    assert (state.possession, state.down, state.distance, state.yards_to_goal) == expected


@pytest.mark.parametrize(
    ("detail", "interval"),
    [
        ("End of 1st", FootballInterval.END_OF_QUARTER),
        ("Halftime", FootballInterval.HALFTIME),
        ("End of 2nd Quarter", FootballInterval.HALFTIME),
        (None, None),
    ],
)
def test_reads_the_breaks_between_periods(detail: str | None, interval: FootballInterval | None) -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row(status_detail=detail, clock=None))]
    state = _provider(feed).poll(GAME, _at(T0)).state
    assert state is not None
    assert state.interval is interval
    assert state.clock_seconds == 0
    if interval is FootballInterval.HALFTIME:
        assert state.possession is None and state.timeouts is None  # no one has the ball; timeouts start over
        assert state.receiving is None  # no kickoff seen
    else:
        assert state.possession is HomeAway.HOME  # a quarter break keeps the next snap's team


def test_a_game_before_kickoff_has_no_state_and_after_has_a_final_one() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row(phase="pre", period=0)), _scores(_row(phase="post", status_detail="Final"), poll=0)]
    provider = _provider(feed)
    before = provider.poll(GAME, _at(T0))
    assert before.state is None
    assert before.game.status is GameStatus.PREGAME
    after = provider.poll(GAME, _at(T0))
    assert after.game.status is GameStatus.FINAL
    assert after.state is not None and after.state.possession is None
    assert after.state.interval is FootballInterval.FINAL
    assert after.state.timeouts is None and after.state.challenges is None
    assert after.poll_every == DurationSeconds(10)  # an unusable pace falls back to the recommended one


def test_halftime_holds_off_the_feed_for_the_hold_then_polls_again() -> None:
    feed = FakeFeed()
    halftime = _scores(_synced("p0", status_detail="Halftime", clock="0:00"))
    feed.scores = [_scores(_row()), halftime, halftime, _scores(_row(period=3, status_detail="15:00 - 3rd"))]
    feed.plays = [_page(_change("p0", 100, "A.Rodgers kneels to PIT 21 for -1 yards."))]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    assert not provider.holding(GAME, _at(T0))
    first = provider.poll(GAME, _at(T0 + timedelta(minutes=1)))
    assert first.state is not None and first.state.interval is FootballInterval.HALFTIME
    assert first.break_ends_at == T0 + timedelta(minutes=1) + HALFTIME_HOLD
    asked = len(feed.requests)
    for minute in (2, 9, 13):
        at = T0 + timedelta(minutes=minute)
        assert provider.holding(GAME, _at(at))
        held = provider.poll(GAME, _at(at))
        assert held.state == first.state and held.events == ()
    assert len(feed.requests) == asked  # not one request over the hold
    end = T0 + timedelta(minutes=1) + HALFTIME_HOLD
    assert not provider.holding(GAME, _at(end))
    provider.poll(GAME, _at(end))  # still halftime: polled, and the hold isn't restarted
    assert not provider.holding(GAME, _at(end + timedelta(seconds=10)))
    third = provider.poll(GAME, _at(end + timedelta(seconds=10)))
    assert third.state is not None and third.state.period == 3


def test_catches_up_on_the_game_then_reads_each_matched_play_once() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_synced("p1", "awaiting_play")),
        _scores(_synced("p2", "awaiting_play", clock="12:30")),
        _scores(_synced("p2", clock="12:30")),
        _scores(_synced("p2", clock="12:30")),
        _scores(_synced("p3", clock="12:00")),
        _scores(_synced("p3", clock="12:00")),
    ]
    feed.plays = [
        _page(_change("p0", 100, "C.Brown up the middle for 4 yards.", yards_gained=4), more=True, cursor="c1"),
        _page(
            _change("p1", 200, "Official Timeout at 08:56.", play_type="official_timeout"),
            {"play": "junk"},
            cursor=None,
        ),
        _page(
            _change("p2", 300, "S.Perine right guard for 2 yards.", yards_gained=2),
            _change("p2b", 310, "A.Rodgers pass incomplete short right.", play_type="pass_incompletion"),
            cursor="c2",
        ),
        _page(cursor="c3"),  # p3 is matched, but its row never comes
    ]
    provider = _provider(feed)
    caught_up = provider.poll(GAME, _at(T0))
    assert [event.kind for event in caught_up.events] == [FootballEventKind.OFFICIAL_TIMEOUT]  # the latest only
    assert provider.poll(GAME, _at(T0)).events == ()  # awaiting: the row isn't there yet
    events = provider.poll(GAME, _at(T0)).events
    assert [event.summary.headline for event in events] == ["2 YARD RUN", "INCOMPLETE"]  # every play, in order
    assert provider.poll(GAME, _at(T0)).events == ()  # already read for p2
    provider.poll(GAME, _at(T0))
    provider.poll(GAME, _at(T0 + MISMATCH_RETRY))  # p3 isn't in a complete read: read again, until the retry ends
    provider.poll(GAME, _at(T0 + MISMATCH_RETRY))
    reads = [query for path, query in feed.requests if "/play-changes" in path]
    assert reads == [
        {"limit": 100},
        {"limit": 100, "cursor": "c1"},
        {"limit": 100, "cursor": "c1"},
        {"limit": 100, "cursor": "c2"},
        {"limit": 100, "cursor": "c3"},
    ]


def test_watches_the_feed_for_a_correction_when_the_scoreboard_moves_on_its_own() -> None:
    feed = FakeFeed()
    intercepted = "A.Rodgers pass deep left INTERCEPTED by J.Battle at CIN 36."
    reversed_text = (
        intercepted + "The Replay Official reviewed the interception ruling, and the play was REVERSED."
        "A.Rodgers pass incomplete deep left to D.Washington."
    )
    feed.scores = [
        _scores(_synced("p1")),
        _scores(_synced("p1", clock="8:29")),  # moved back with no new play
        _scores(_synced("p1", clock="8:29")),
        _scores(_synced("p1", clock="8:29")),
    ]
    feed.plays = [
        _page(_change("p1", 100, intercepted, play_type="pass_interception_return", interception=True)),
        _page(),
        _page(_change("p1", 100, reversed_text, revision=2, play_type="pass_incompletion")),
        _page(),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    assert provider.poll(GAME, _at(T0 + timedelta(seconds=10))).events == ()  # watching; nothing yet
    review = provider.poll(GAME, _at(T0 + timedelta(seconds=20))).events
    assert [(event.kind, event.summary.headline) for event in review] == [
        (FootballEventKind.REVIEW, "REVIEW: REVERSED")
    ]
    reads = feed.play_reads()
    provider.poll(GAME, _at(T0 + timedelta(seconds=30)))  # the correction came: the watch is over
    assert feed.play_reads() == reads


def test_each_play_entry_carries_when_the_feed_wrote_its_one_change_and_a_correction_when_the_correction_was() -> None:
    feed = FakeFeed()
    touchdown = "C.Brown up the middle for 2 yards, TOUCHDOWN."
    hurt = {"player_name": "Dalton Risner", "team_abbr": "CIN", "state": "out"}

    def written(change: dict[str, Any], second: int) -> dict[str, Any]:
        return {**change, "changed_at": (T0 + timedelta(seconds=second)).isoformat()}

    feed.scores = [_scores(_row()), _scores(_synced("p2", injuries=[hurt])), _scores(_synced("p3", injuries=[hurt]))]
    feed.plays = [
        _page(),
        _page(
            written(_change("p1", 1, touchdown, play_type="rushing_touchdown", touchdown=True), -200),
            written(_change("p1", 1, touchdown + " Spot moved.", revision=2, touchdown=True), -150),
            written(_change("p2", 2, "S.Perine right guard for 2 yards.", yards_gained=2), 5),
            _change("p2b", 3, "A.Rodgers pass incomplete short right.", play_type="pass_incompletion"),  # undated
        ),
        _page(
            written(
                _change(
                    "p1", 1, touchdown + " E.McPherson extra point is GOOD.", revision=3, extra_point_result="good"
                ),
                14,
            ),
            written(_change("p3", 4, "C.Brown left end for 1 yard.", yards_gained=1), 15),
            written(_change("p3", 4, "C.Brown left end for 1 yard. Corrected.", revision=2, yards_gained=1), 18),
        ),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0 - timedelta(seconds=300)))  # caught up, with nothing yet
    plays = provider.poll(GAME, _at(T0 + timedelta(seconds=10))).events
    dates = [(event.play, event.written_at) for event in plays]
    assert dates == [
        (1, None),  # two changes in the read, at -200 and -150: which one the entry stands for can't be told
        (2, T0 + timedelta(seconds=5)),
        (3, None),  # the feed didn't say
        (None, None),  # an injury: no play row is behind it
    ]
    later = provider.poll(GAME, _at(T0 + timedelta(seconds=20))).events
    assert [(event.kind, event.play, event.written_at) for event in later] == [
        (FootballEventKind.CONVERSION, 1, T0 + timedelta(seconds=14)),  # the try, dated by its own change
        (FootballEventKind.PLAY, 4, None),  # written at 15, then corrected at 18, in the same read
    ]


def test_a_clubs_play_by_play_code_counts_as_its_abbreviation_and_reads_as_one() -> None:
    feed = FakeFeed()
    baltimore = {"abbr": "BAL", "score": 0}
    feed.scores = [_scores(_row(away_team=baltimore)), _scores(_synced("p4", away_team=baltimore))]
    feed.plays = [
        _page(),
        _page(
            _change("p1", 1, "Timeout #1 by BLT at 12:10.", play_type="timeout"),
            _change("p2", 2, "Timeout #2 by BLT at 06:02.", play_type="timeout"),
            _change("p3", 3, "Timeout #3 by BLT at 01:47.", play_type="timeout"),
            _change("p4", 4, "A.Back up the middle to BLT 12 for 3 yards (C.D).", yards_gained=3),
        ),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    snapshot = provider.poll(GAME, _at(T0 + timedelta(seconds=10)))
    assert snapshot.state is not None and snapshot.state.timeouts == TeamTimeouts(away=0, home=3)
    assert [(event.summary.headline, event.summary.detail) for event in snapshot.events] == [
        ("TIMEOUT BAL", "BAL #1 at 12:10"),
        ("TIMEOUT BAL", "BAL #2 at 6:02"),
        ("TIMEOUT BAL", "BAL #3 at 1:47"),
        ("3 YARD RUN", "A.Back up the middle to BAL 12 for 3 yards (C.D)."),
    ]


def test_a_watch_that_finds_nothing_ends_on_its_own() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1")), _scores(_synced("p1", clock="8:29"))]
    feed.plays = [_page(_change("p1", 100, "C.Brown up the middle for 4 yards.")), _page()]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    provider.poll(GAME, _at(T0 + timedelta(seconds=10)))
    reads = feed.play_reads()
    provider.poll(GAME, _at(T0 + timedelta(seconds=10) + CORRECTION_WATCH))
    assert feed.play_reads() == reads


def test_stops_paging_a_play_feed_that_never_ends() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p9"))]
    feed.plays = [_page(more=True, cursor=None)]
    _provider(feed).poll(GAME, _at(T0))
    assert feed.play_reads() == 30  # a first look reads the whole game so far, but not forever


def test_reads_a_play_row_into_the_typed_play() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1"))]
    feed.plays = [
        _page(
            _change(
                "p1",
                100,
                "E.McPherson 43 yard field goal is No Good.",
                play_type="field_goal_missed",
                field_goal_result="missed",
                extra_point_result=None,
                two_point_conv_result=7,
                posteam_abbr="CIN",
                yards_gained="lots",
            ),
            _change(5, "x", "not a play number"),
            _change(7, 50, "C.Brown up the middle for 4 yards."),  # a play, though its id isn't one we can keep
            {"source_play_id": "p2", "play": None},
        )
    ]
    events = _provider(feed).poll(GAME, _at(T0)).events
    assert [event.summary.headline for event in events] == ["FG NO GOOD"]


def test_an_injury_is_news_once_and_again_when_it_changes() -> None:
    feed = FakeFeed()
    risner = {"player_name": "Dalton Risner", "team_abbr": "CIN", "injury": "Knee", "state": "questionable_to_return"}
    old = {
        "player_name": "Old Hurt",
        "team_abbr": "PIT",
        "injury": None,
        "state": "out",
        "reported_at": "2026-11-16T01:30:00Z",
    }
    fresh = {**risner, "reported_at": "2026-11-16T01:55:00Z"}
    newcomer = {"player_name": "New Guy", "team_abbr": "WSH", "state": "carted_off"}
    feed.scores = [
        _scores(_row(injuries=[old, fresh, "junk", {"team_abbr": "PIT"}])),
        _scores(_row(injuries=[old, fresh])),
        _scores(_row(injuries=[old, {**fresh, "state": "out"}, newcomer])),
    ]
    provider = _provider(feed)
    first = provider.poll(GAME, _at(T0))
    assert [(event.kind, event.summary.headline, event.summary.detail) for event in first.events] == [
        (FootballEventKind.INJURY, "INJURY CIN", "Dalton Risner (Knee), questionable to return")
    ]  # recent enough to be news on a first look; the older one isn't
    assert provider.poll(GAME, _at(T0)).events == ()
    changed = provider.poll(GAME, _at(T0)).events
    assert [event.summary.detail for event in changed] == ["Dalton Risner (Knee), out", "New Guy, being evaluated"]
    assert changed[1].summary.headline == "INJURY WAS"


def test_a_player_who_returns_reads_as_off_the_injury_report() -> None:
    feed = FakeFeed()
    hurt = {"player_name": "Dalton Risner", "team_abbr": "CIN", "injury": "Knee", "reported_at": "2026-11-16T01:55:00Z"}
    states = ("questionable_to_return", "doubtful_to_return", "out", "returned", "carted_off")
    feed.scores = [_scores(_row(injuries=[{**hurt, "state": state}])) for state in states]
    provider = _provider(feed)
    headlines = [[event.summary.headline for event in provider.poll(GAME, _at(T0)).events] for _ in states]
    # the first report, then each change of status; only the return reads as off the report
    assert headlines == [["INJURY CIN"], ["INJURY CIN"], ["INJURY CIN"], ["INJURY OFF CIN"], ["INJURY CIN"]]
    assert InjuryStatus.RETURNED.headline == "INJURY OFF"
    assert {status.headline for status in InjuryStatus if status is not InjuryStatus.RETURNED} == {"INJURY"}


def test_unknown_feed_words_read_as_their_catch_alls() -> None:
    assert PlaySyncStatus("whatever") is PlaySyncStatus.UNKNOWN
    assert InjuryStatus("carted_off") is InjuryStatus.OTHER
    assert InjuryStatus.RETURNED.words == "returned"


@pytest.mark.parametrize(
    "answer",
    [
        RuntimeError("timed out"),
        {"data": []},
        _scores(_row(phase="halfway")),
        _scores(_row(kickoff_at="soon")),
        _scores(_row(kickoff_at="2026-11-16T01:20:00")),
        _scores(_row(kickoff_at=None)),
        _scores(_row(away_team={"abbr": "XYZ", "score": 0})),
    ],
)
def test_a_failed_or_unreadable_answer_is_a_provider_error(answer: Any) -> None:
    feed = FakeFeed()
    feed.scores = [answer]
    with pytest.raises(ProviderError):
        _provider(feed).poll(GAME, _at(T0))


def test_the_halftime_hold_waits_for_the_halfs_last_play() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_synced("p1")),
        _scores(_synced("p2", "awaiting_play", status_detail="Halftime", clock="0:00")),
        _scores(_synced("p2", "awaiting_play", status_detail="Halftime", clock="0:00")),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    first = provider.poll(GAME, _at(T0 + timedelta(seconds=10)))
    assert not first.caught_up and not provider.holding(GAME, _at(T0 + timedelta(seconds=10)))
    provider.poll(GAME, _at(T0 + timedelta(seconds=10) + HALFTIME_GRACE))  # the play never came: hold anyway
    assert provider.holding(GAME, _at(T0 + timedelta(seconds=11) + HALFTIME_GRACE))


def test_halftime_names_the_second_halfs_receiver_and_gives_no_one_the_ball() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1", status_detail="Halftime", clock="0:00"))]
    opening = "C.Boswell kicks 60 yards from PIT 35 to CIN 5. D.Meyers to CIN 24 for 19 yards (L.Nichols)."
    feed.plays = [_page(_change("p1", 1, opening, play_type="kickoff", quarter=1, posteam_abbr="CIN"))]
    snapshot = _provider(feed).poll(GAME, _at(T0))
    assert snapshot.caught_up
    assert snapshot.state is not None
    assert (snapshot.state.receiving, snapshot.state.possession, snapshot.state.timeouts) == (HomeAway.AWAY, None, None)
    assert snapshot.state.challenges == TeamChallenges(away=2, home=2)


def test_regulations_end_leaves_the_ball_to_overtimes_toss() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row(status_detail="End of 4th Quarter", period=4, clock="0:00"))]
    state = _provider(feed).poll(GAME, _at(T0)).state
    assert state is not None
    assert (state.interval, state.possession, state.down, state.timeouts) == (
        FootballInterval.END_OF_QUARTER,
        None,
        None,
        None,
    )


def test_a_kickoff_after_a_score_says_so_with_the_kicker_and_the_spot() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1", situation=None, period=2))]
    touchdown = "J.Burrow pass short left to C.Brown for 2 yards, TOUCHDOWN. E.McPherson extra point is GOOD."
    feed.plays = [
        _page(
            _change(
                "p1",
                1,
                touchdown,
                play_type="passing_touchdown",
                touchdown=True,
                extra_point_result="good",
                posteam_abbr="CIN",
            )
        )
    ]
    state = _provider(feed).poll(GAME, _at(T0)).state
    assert state is not None
    assert (state.set_piece, state.possession, state.yards_to_goal) == (SetPiece.KICKOFF, HomeAway.HOME, 65)
    assert state.ball_on is not None and (state.ball_on.side, state.ball_on.yard_line) == (HomeAway.HOME, 35)


def test_only_a_matched_play_that_has_landed_counts_as_caught_up() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_synced("p1", status="unknown")),
        _scores(_synced("p1", status="stale")),
        _scores(_synced("p9", "awaiting_play")),
        _scores(_synced("p1")),
    ]
    feed.plays = [_page(_change("p1", 100, "C.Brown up the middle for 4 yards."))]
    provider = _provider(feed)
    assert [provider.poll(GAME, _at(T0)).caught_up for _ in range(4)] == [False, False, False, True]
    assert PlaySyncStatus("stale") is PlaySyncStatus.STALE


def _half_ended(written: datetime) -> FakeFeed:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p0", status="unknown", status_detail="Halftime", clock="0:00"))]
    kneel = _change("p0", 100, "A.Rodgers kneels to PIT 21 for -1 yards.")
    feed.plays = [_page({**kneel, "changed_at": written.isoformat()}, {**kneel, "changed_at": "later"})]
    return feed


def test_a_board_starting_mid_break_counts_it_from_when_the_half_ended() -> None:
    written = T0 - timedelta(minutes=4)
    provider = _provider(_half_ended(written))
    snapshot = provider.poll(GAME, _at(T0))
    assert snapshot.break_ends_at == written + HALFTIME_HOLD  # not a whole new hold from the restart
    assert provider.holding(GAME, _at(T0 + timedelta(minutes=8)))
    assert not provider.holding(GAME, _at(written + HALFTIME_HOLD))
    long_over = _provider(_half_ended(T0 - HALFTIME_HOLD - timedelta(minutes=1)))
    long_over.poll(GAME, _at(T0))
    assert not long_over.holding(GAME, _at(T0 + timedelta(seconds=1)))  # the break is as good as over: poll on


def test_a_board_starting_mid_break_with_no_record_of_its_start_shows_no_countdown() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p0", status="unknown", status_detail="Halftime", clock="0:00"))]
    provider = _provider(feed)
    assert provider.poll(GAME, _at(T0)).break_ends_at is None
    assert provider.holding(GAME, _at(T0 + timedelta(minutes=1)))
    feed.scores = [_scores(_row())]
    assert _provider(feed).poll(GAME, _at(T0)).break_ends_at is None


def test_a_down_line_left_behind_by_a_score_is_dropped_until_the_feed_writes_a_new_one() -> None:
    feed = FakeFeed()
    goal = {"possession_abbr": "CIN", "down": 1, "distance": 4, "text": "1st & Goal at PIT 4", "yardline_100": 4}
    feed.scores = [
        _scores(_row(situation=goal)),
        _scores(_row(situation=goal, home_team={"abbr": "CIN", "score": 16})),  # the touchdown; the line stays
        _scores(_row(situation=goal, home_team={"abbr": "CIN", "score": 17})),
        _scores(
            _row(
                situation={**goal, "text": "1st & 10 at PIT 25", "down": 1, "distance": 10, "yardline_100": 75},
                home_team={"abbr": "CIN", "score": 17},
            )
        ),
    ]
    provider = _provider(feed)
    first = provider.poll(GAME, _at(T0)).state
    assert first is not None and first.down == 1
    for _ in range(2):
        stale = provider.poll(GAME, _at(T0)).state
        assert stale is not None and (stale.possession, stale.down, stale.yards_to_goal) == (None, None, None)
    fresh = provider.poll(GAME, _at(T0)).state
    assert fresh is not None and (fresh.down, fresh.distance) == (1, 10)


_TD = "J.Burrow pass short left to C.Brown for 2 yards, TOUCHDOWN."


def _scoring(play_id: str, number: int, **play: Any) -> dict[str, Any]:
    return _change(play_id, number, _TD, play_type="passing_touchdown", touchdown=True, posteam_abbr="CIN", **play)


def _home(points: int, play_id: str, status: str = "matched", **changes: Any) -> dict[str, Any]:
    return _synced(play_id, status, home_team={"abbr": "CIN", "score": points}, **changes)


def _headlines(snapshot: Any) -> list[str]:
    return [event.summary.headline for event in snapshot.events if event.kind is FootballEventKind.SCORE]


def test_a_score_the_feed_skips_is_shown_from_the_scoreboard_once_the_feed_moves_on() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_home(10, "p1")),  # 10 points no play explains: known before the board started
        _scores(_home(17, "p1")),  # a touchdown and its try, with no play behind them
        _scores(_home(17, "p2")),  # the feed moves on to a later play without them
    ]
    feed.plays = [
        _page(_change("p1", 100, "C.Brown up the middle for 4 yards.", yards_gained=4)),
        _page(),  # the correction watch finds nothing yet
        _page(_change("p2", 300, "Official Timeout at 04:12.", play_type="official_timeout")),
    ]
    provider = _provider(feed)
    assert _headlines(provider.poll(GAME, _at(T0))) == []
    assert _headlines(provider.poll(GAME, _at(T0 + timedelta(seconds=10)))) == []  # the play may yet come
    later = provider.poll(GAME, _at(T0 + timedelta(seconds=20)))
    assert _headlines(later) == ["CIN +7"]
    assert later.events[0].summary.detail == "Score update; play not reported"
    assert [event.kind for event in later.events][-1] is FootballEventKind.OFFICIAL_TIMEOUT  # the score comes first


def test_a_score_whose_play_arrives_is_not_shown_from_the_scoreboard() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_home(10, "p1")), _scores(_home(16, "p2", "awaiting_play")), _scores(_home(16, "p2"))]
    feed.plays = [_page(_change("p1", 100, "C.Brown up the middle for 4 yards.")), _page(_scoring("p2", 200))]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    provider.poll(GAME, _at(T0 + timedelta(seconds=10)))
    arrived = provider.poll(GAME, _at(T0 + timedelta(seconds=20)))
    assert _headlines(arrived) == [] and [event.summary.headline for event in arrived.events] == ["TOUCHDOWN CIN"]


def _score_after_backstop(points: int) -> list[str]:
    feed = FakeFeed()
    feed.scores = [_scores(_home(10, "p1")), _scores(_home(10 + points, "p1"))]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    assert _headlines(provider.poll(GAME, _at(T0 + timedelta(seconds=10)))) == []  # the gap opens
    shown = _headlines(provider.poll(GAME, _at(T0 + timedelta(seconds=10) + SCORE_BACKSTOP)))
    assert _headlines(provider.poll(GAME, _at(T0 + timedelta(minutes=30)))) == []  # and is shown once
    return shown


@pytest.mark.parametrize("points", [1, 2, 3, 4, 6, 7, 8])
def test_a_score_no_play_explains_says_only_who_scored_how_many(points: int) -> None:
    assert _score_after_backstop(points) == [f"CIN +{points}"]  # 6 could be a touchdown or two field goals


def test_a_try_owed_after_a_touchdown_is_left_to_its_own_row() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_home(16, "p1")), _scores(_home(17, "p1"))]
    feed.plays = [_page(_change("p0", 50, "D", yards_gained=4), _scoring("p1", 100))]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    provider.poll(GAME, _at(T0 + timedelta(seconds=10)))
    assert _headlines(provider.poll(GAME, _at(T0 + timedelta(minutes=30)))) == []


def test_plays_that_turn_up_after_their_score_was_shown_dont_open_a_new_gap() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_home(10, "p1")),
        _scores(_home(17, "p1")),
        _scores(_home(17, "p1")),
        _scores(_home(17, "p2")),
        _scores(_home(17, "p2")),
    ]
    feed.plays = [
        _page(_change("p1", 100, "D", yards_gained=4)),
        _page(),
        _page(_scoring("p2", 200, extra_point_result="good")),  # the skipped touchdown turns up, try and all
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    provider.poll(GAME, _at(T0 + timedelta(seconds=10)))
    assert _headlines(provider.poll(GAME, _at(T0 + timedelta(seconds=10) + SCORE_BACKSTOP))) == ["CIN +7"]
    late = provider.poll(GAME, _at(T0 + timedelta(minutes=5)))
    assert [event.summary.headline for event in late.events] == ["TOUCHDOWN CIN"]  # the real one, with its words
    assert _headlines(provider.poll(GAME, _at(T0 + timedelta(minutes=10)))) == []


def test_no_score_is_shown_until_the_plays_so_far_are_all_in() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_home(10, "p1")), _scores(_home(16, "p1"))]
    feed.plays = [_page(more=True, cursor="c")]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    assert _headlines(provider.poll(GAME, _at(T0 + timedelta(hours=1)))) == []


S10, S20, S30 = (timedelta(seconds=n) for n in (10, 20, 30))


def _reads(feed: FakeFeed) -> list[dict[str, Any]]:
    return [query for path, query in feed.requests if "/play-changes" in path]


def test_a_failed_play_read_is_retried_for_the_same_play() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p0")), _scores(_synced("p1"))]
    feed.plays = [
        _page(_change("p0", 100, "C.Brown up the middle for 4 yards."), cursor="c1"),
        RuntimeError("timed out"),
        _page(_change("p1", 200, "S.Perine right guard for 2 yards.", yards_gained=2), cursor="c2"),
        _page(cursor="c3"),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    failed = provider.poll(GAME, _at(T0 + S10))
    assert failed.state is not None and failed.events == () and not failed.caught_up  # the scoreboard still came
    assert [(note.kind, note.told, note.quoting) for note in failed.notes] == [
        (
            FeedNoteKind.PLAY_READ_FAILED,
            "play read failed",  # a failure's message may quote the feed: only a stamped log keeps it
            "NFLMeta fetch failed for /api/v1/games/22920/play-changes: timed out",
        )
    ]
    retried = provider.poll(GAME, _at(T0 + S20))
    assert [event.summary.headline for event in retried.events] == ["2 YARD RUN"] and retried.caught_up
    provider.poll(GAME, _at(T0 + S30))  # read through for p1 now: not again
    assert _reads(feed) == [{"limit": 100}, {"limit": 100, "cursor": "c1"}, {"limit": 100, "cursor": "c1"}]


def test_a_read_that_fails_partway_keeps_its_pages_and_reads_on_from_there() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p0")), _scores(_synced("p2"))]
    feed.plays = [
        _page(_change("p0", 100, "C.Brown up the middle for 4 yards."), cursor="c1"),
        _page(_change("p1", 200, "S.Perine right guard for 2 yards.", yards_gained=2), more=True, cursor="c2"),
        RuntimeError("connection reset"),
        _page(_change("p2", 300, "A.Rodgers pass incomplete short right.", play_type="pass_incompletion")),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    partway = provider.poll(GAME, _at(T0 + S10))
    assert [event.summary.headline for event in partway.events] == ["2 YARD RUN"]  # the page that came is kept
    assert not partway.caught_up  # but the rest of the feed isn't in
    rest = provider.poll(GAME, _at(T0 + S20))
    assert [event.summary.headline for event in rest.events] == ["INCOMPLETE"] and rest.caught_up
    assert _reads(feed)[1:] == [
        {"limit": 100, "cursor": "c1"},
        {"limit": 100, "cursor": "c2"},
        {"limit": 100, "cursor": "c2"},
    ]


def test_a_first_look_that_fails_partway_announces_nothing_until_the_game_is_all_in() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p2"))]
    feed.plays = [
        _page(_change("p0", 100, "C.Brown up the middle for 4 yards."), more=True, cursor="c1"),
        RuntimeError("connection reset"),
        _page(
            _change("p1", 200, "S.Perine right guard for 2 yards.", yards_gained=2),
            _change("p2", 300, "A.Rodgers pass incomplete short right.", play_type="pass_incompletion"),
        ),
    ]
    provider = _provider(feed)
    first = provider.poll(GAME, _at(T0))
    assert first.events == () and not first.caught_up
    second = provider.poll(GAME, _at(T0 + S10))
    assert [event.summary.headline for event in second.events] == ["INCOMPLETE"]  # the latest, not a replay


# Late in the 2nd, PIT throws incomplete from the 1:52 snap and the clock stops at 1:46. The scoreboard posts the play
# with the next snap's line, 3rd and 10, and the clock at the play's own snap, 1:52.
_INCOMPLETE = _change(
    "p40", 40, "(1:52) (Shotgun) A.Passer pass incomplete short left to B.Catcher.", play_type="pass_incompletion"
)


_ORDINALS = {1: "1st", 3: "3rd"}


def _late(clock: str, played: int | None, *, status: str = "matched", down: int = 3, period: int = 2) -> dict[str, Any]:
    """The scoreboard late in the half: its clock, the next snap's line, posted to play ``played``."""
    sync = {"status": status, "last_play_id": f"p{played}" if played else None, "last_play_number": played}
    words = f"{_ORDINALS[down]} & 10"
    line = {"possession_abbr": "PIT", "down": down, "distance": 10, "text": words, "yardline_100": 62}
    return _row(period=period, clock=clock, status_detail=f"{clock} - 2nd", situation=line, play_sync=sync)


def _shown_clock(*rows: Any, plays: list[Any]) -> list[tuple[int, int | None, int | None]]:
    """The clock and the line each poll shows, every poll reading the play feed."""
    feed = FakeFeed()
    feed.scores, feed.plays = [_scores(row) for row in rows], plays
    provider = _provider(feed, play_feed=PlayFeedPace.EVERY_POLL)
    shown = []
    for poll in range(len(rows)):
        state = provider.poll(GAME, _at(T0 + poll * S10)).state
        assert state is not None
        shown.append((state.clock_seconds, state.down, state.distance))
    return shown


def test_a_stopped_clock_play_s_end_shows_only_once_a_row_after_it_reads_the_clock() -> None:
    # The scoreboard's clock is its play's snap, a play behind its line. The feed names where the clock stopped only in
    # a row written after the play: until one is, the board can show nothing newer than the snap's 1:52.
    assert _shown_clock(_late("1:52", 40), plays=[_page(_INCOMPLETE)]) == [(112, 3, 10)]


_FALSE_START = "5 yards, enforced at CIN 38 - No Play."


@pytest.mark.parametrize(
    "stopped",
    [
        _change("p41", 41, "Timeout #2 by CIN at 01:46.", play_type="timeout"),
        _change("p41", 41, "(1:46) Timeout #2 by CIN at 01:46.", play_type="timeout"),
        _change("p41", 41, f"(1:46) PENALTY on PIT-C.Center, False Start, {_FALSE_START}", play_type="penalty"),
        _change("p41", 41, "(1:46) (Shotgun) A.Passer pass short right to B.Catcher to CIN 30 for 8 yards."),
    ],
    ids=["timeout", "tagged timeout", "pre-snap foul", "the next snap, ahead of the scoreboard"],
)
def test_a_row_after_the_scoreboard_s_play_that_reads_the_clock_shows_where_it_stopped(stopped: Any) -> None:
    # The stoppage, or the next snap, reads the clock the incompletion left: 1:46 beside the line the scoreboard posted.
    shown = _shown_clock(_late("1:52", 40), _late("1:52", 40), plays=[_page(_INCOMPLETE), _page(stopped)])
    assert shown == [(112, 3, 10), (106, 3, 10)]


def test_the_scoreboard_s_own_clock_shows_once_it_posts_a_play_after_the_row_that_read_it() -> None:
    timeout = _change("p41", 41, "Timeout #2 by CIN at 01:46.", play_type="timeout")
    snap = _change("p42", 42, "(1:46) (Shotgun) A.Passer pass short right to B.Catcher to CIN 26 for 12 yards.")
    called = _change("p43", 43, "Timeout #3 by CIN at 01:31.", play_type="timeout")  # the clock ran after the catch
    shown = _shown_clock(
        _late("1:52", 40),
        _late("1:46", None, status="awaiting_play", down=1),  # the catch posted at its snap's clock, its row not in
        _late("1:46", 42, down=1),
        _late("1:46", 42, down=1),
        plays=[_page(_INCOMPLETE, timeout), _page(), _page(snap), _page(called)],
    )
    assert shown == [(106, 3, 10), (106, 1, 10), (106, 1, 10), (91, 1, 10)]


@pytest.mark.parametrize(
    ("row", "after"),
    [
        (_late("1:52", 40, status="awaiting_play"), "a row after a play the scoreboard posts but the feed lacks"),
        (_late("1:52", 40, status="stale"), "a scoreboard that can't be treated as current"),
        (_late("1:52", 40, status="unknown"), "no reference to place it by"),
        (_late("1:52", None), "a match that names no play"),
        (_late("1:52", 41), "the posted play itself"),
        (_late("1:52", 40, period=3), "another period's row"),
    ],
)
def test_a_row_the_feed_can_t_place_after_the_scoreboard_s_play_leaves_its_clock(row: Any, after: str) -> None:
    timeout = _change("p41", 41, "Timeout #2 by CIN at 01:46.", play_type="timeout")
    assert _shown_clock(row, plays=[_page(_INCOMPLETE, timeout)])[0][0] == 112, after


def test_a_row_after_the_scoreboard_s_play_that_reads_no_clock_leaves_it() -> None:
    run = _change("p40", 40, "(2:04) C.Back up the middle to CIN 40 for 3 yards.", yards_gained=3)
    warning = _change("p41", 41, "Two-Minute Warning", play_type="two_minute_warning")
    assert _shown_clock(_late("2:04", 40), plays=[_page(run, warning)]) == [(124, 3, 10)]


def test_a_running_clock_reads_as_the_scoreboard_posts_it() -> None:
    run = _change("p40", 40, "(9:12) C.Back up the middle to CIN 40 for 3 yards.", yards_gained=3)
    after = _change("p41", 41, "(8:31) C.Back right end to CIN 33 for 7 yards.", yards_gained=7)
    shown = _shown_clock(
        _late("9:12", 40),
        _late("8:31", None, status="awaiting_play"),
        _late("8:31", 41),
        plays=[_page(run), _page(after)],
    )
    assert [clock for clock, _, _ in shown] == [552, 511, 511]


def test_timeouts_and_challenges_stay_unknown_until_the_play_feed_is_all_in() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1"))]
    feed.plays = [
        _page(_change("p0", 100, "C.Brown up the middle for 4 yards."), more=True, cursor="c1"),
        RuntimeError("connection reset"),
        _page(_change("p1", 200, "S.Perine right guard for 2 yards.", yards_gained=2)),
    ]
    provider = _provider(feed)
    first = provider.poll(GAME, _at(T0))
    assert first.state is not None and first.state.timeouts is None and first.state.challenges is None
    second = provider.poll(GAME, _at(T0 + S10))
    assert second.state is not None and second.state.timeouts is not None and second.state.challenges is not None


class _Gone(Exception):
    code = 410


def test_a_cursor_the_feed_refuses_starts_the_reading_over_without_replaying_the_game() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p0")), _scores(_synced("p1")), _scores(_synced("p2"))]
    run = _change("p0", 100, "C.Brown up the middle for 4 yards.")
    feed.plays = [
        _page(run, cursor="c1"),
        _Gone("cursor expired"),
        _page(
            run,
            _change("p1", 200, "S.Perine right guard for 2 yards.", yards_gained=2),
            _change("p2", 300, "A.Rodgers pass incomplete short right.", play_type="pass_incompletion"),
            cursor="c9",
        ),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    refused = provider.poll(GAME, _at(T0 + S10))
    assert refused.events == () and [(note.kind, note.told) for note in refused.notes] == [
        (FeedNoteKind.CURSOR_RESET, "cursor reset")
    ]
    assert refused.notes[0].quoted.startswith("cursor reset: NFLMeta fetch failed")
    again = provider.poll(GAME, _at(T0 + S20))
    assert [event.summary.headline for event in again.events] == ["INCOMPLETE"]  # the latest only
    assert _reads(feed) == [{"limit": 100}, {"limit": 100, "cursor": "c1"}, {"limit": 100}]


def _final_row(**changes: Any) -> dict[str, Any]:
    return _row(
        phase="post",
        status_detail="Final",
        period=4,
        clock="0:00",
        play_sync={"status": "unknown", "last_play_id": None},
        **changes,
    )


def test_the_final_drains_the_feed_for_its_last_plays_then_settles() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1", period=4, clock="0:20", status_detail="0:20 - 4th")), _scores(_final_row())]
    feed.plays = [
        _page(_change("p1", 100, "M.Rudolph pass short right to L.Nichols for 1 yard.", quarter=4), cursor="c1"),
        _page(_change("p2", 200, "M.Rudolph pass incomplete.", play_type="pass_incompletion", quarter=4)),
        _page(_change("p3", 300, "END GAME", play_type="end_of_game", quarter=4)),
        _page(),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    final = provider.poll(GAME, _at(T0 + S10))
    assert [event.summary.headline for event in final.events] == ["INCOMPLETE"]  # read though nothing named it
    assert not final.caught_up and not final.settled
    ended = provider.poll(GAME, _at(T0 + S20))
    assert ended.caught_up and not ended.settled  # the feed wrote the game's end; fixes may still come
    assert provider.poll(GAME, _at(T0 + S10 + FINAL_DRAIN)).settled
    reads = feed.play_reads()
    provider.poll(GAME, _at(T0 + S20 + FINAL_DRAIN))
    assert feed.play_reads() == reads  # the drain is over


def test_halftime_drains_the_feed_until_its_hold_begins() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1")), _scores(_synced("p1", status="unknown", status_detail="Halftime"))]
    feed.plays = [
        _page(_change("p1", 100, "C.Brown up the middle for 4 yards."), cursor="c1"),
        _page(_change("p2", 200, "A.Rodgers kneels to PIT 21 for -1 yards.")),
        _page(),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    half = provider.poll(GAME, _at(T0 + S10))
    assert [event.summary.headline for event in half.events] == ["KNEEL"] and not half.caught_up
    assert not provider.holding(GAME, _at(T0 + S20))
    held = provider.poll(GAME, _at(T0 + S10 + HALFTIME_GRACE))
    assert provider.holding(GAME, _at(T0 + S20 + HALFTIME_GRACE))
    assert held.break_ends_at == T0 + S10 + HALFTIME_HOLD  # from when the break began, not when the drain ended


def test_a_play_first_seen_after_a_later_one_is_counted_but_not_shown() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_home(24, "p1")),
        _scores(_home(31, "p3")),
        _scores(_home(31, "p4")),
        _scores(_home(31, "p5")),
    ]
    kickoff = "E.McPherson kicks 60 yards from CIN 35 to PIT 5. L.Nichols to PIT 30 for 25 yards (R.Yeast)."
    feed.plays = [
        _page(_change("p1", 100, "C.Brown up the middle for 4 yards.", yards_gained=4), cursor="c1"),
        _page(_change("p3", 300, kickoff, play_type="kickoff", posteam_abbr="PIT"), cursor="c2"),
        _page(
            _scoring("p2", 200),
            _change("p4", 400, "A.Rodgers pass incomplete short right.", play_type="pass_incompletion"),
            cursor="c3",
        ),
        _page(
            _scoring("p2", 200, revision=2, extra_point_result="good"),
            _change("p5", 500, "C.Brown up the middle for 3 yards.", yards_gained=3),
            cursor="c4",
        ),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    kicked = provider.poll(GAME, _at(T0 + S10))
    assert [event.summary.headline for event in kicked.events] == ["KICKOFF"]  # the score's play may yet come
    late = provider.poll(GAME, _at(T0 + S20))
    # The touchdown turns up behind the kickoff: its points are the scoreboard's to show, not its words.
    assert [event.summary.headline for event in late.events] == ["CIN +7", "INCOMPLETE"]
    # Its note names it by our own label; its words are quoted only for a stamped log.
    assert [(note.kind, note.told, (note.quoting or "").split(" | ")[0]) for note in late.notes] == [
        (FeedNoteKind.LATE_PLAY, "late play: major play #200", "TOUCHDOWN CIN")
    ]
    assert late.notes[0].quoted.startswith("late play: TOUCHDOWN CIN | ")
    fixed = provider.poll(GAME, _at(T0 + S30))
    assert [event.summary.headline for event in fixed.events] == ["3 YARD RUN"]  # no score again, and no try:
    assert [note.kind for note in fixed.notes] == [FeedNoteKind.LATE_PLAY]  # its try stays as unseen as it


def test_reading_the_play_feed_every_poll_finds_a_play_nothing_points_at() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1", "awaiting_play"))]
    feed.plays = [
        _page(cursor="c1"),
        _page(_change("p1", 100, "C.Brown up the middle for 4 yards.", yards_gained=4), cursor="c2"),
    ]
    eager = _provider(feed, play_feed=PlayFeedPace.EVERY_POLL)
    eager.poll(GAME, _at(T0))
    assert [event.summary.headline for event in eager.poll(GAME, _at(T0 + S10)).events] == ["4 YARD RUN"]
    assert PlayFeedPace("every-poll") is PlayFeedPace.EVERY_POLL


def _overtime(period: int, week: int, status_detail: str = "10:00 - OT", **changes: Any) -> Any:
    feed = FakeFeed()
    feed.scores = [_scores(_row(period=period, week=week, status_detail=status_detail, **changes))]
    return _provider(feed).poll(GAME, _at(T0)).state


def test_overtime_shows_no_challenges_and_postseason_overtime_no_timeouts_yet() -> None:
    regular = _overtime(5, week=11)
    assert regular is not None and regular.challenges is None  # every overtime review is the booth's
    assert regular.timeouts == TeamTimeouts(away=2, home=2)
    postseason = _overtime(5, week=19)
    assert postseason is not None and (postseason.timeouts, postseason.challenges) == (None, None)


def test_only_regulations_end_waits_on_a_toss_and_a_later_overtime_period_carries_on() -> None:
    carried = _overtime(5, week=20, status_detail="End of 1st Overtime")
    assert carried is not None and carried.interval is FootballInterval.END_OF_QUARTER
    assert carried.possession is HomeAway.HOME  # the drive goes on into the next period
    second = _overtime(6, week=20, status_detail="End of 2nd Overtime")
    assert second is not None and second.interval is FootballInterval.END_OF_QUARTER  # no halftime in overtime
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1", period=6, week=20, situation=None, status_detail="15:00 - 2nd OT"))]
    state = _provider(feed).poll(GAME, _at(T0)).state
    assert state is not None and state.set_piece is None  # no kickoff opens it


_TIED = {"away_team": {"abbr": "PIT", "score": 10}}


@pytest.mark.parametrize(
    ("detail", "row_period"),
    [
        ("End of 4th Quarter", 4),
        ("End of 4th Quarter", 5),  # the row's period already overtime's
        ("End of 4th", 5),
        ("End of Regulation", 4),
        ("End of Regulation", 5),
    ],
)
def test_regulations_end_is_regulations_whatever_period_the_row_has_moved_on_to(detail: str, row_period: int) -> None:
    state = _polled(_row(status_detail=detail, period=row_period, clock="0:00", **_TIED))
    assert state is not None
    assert (state.period, state.interval, state.overtime_next) == (4, FootballInterval.END_OF_QUARTER, True)
    assert (state.possession, state.down, state.receiving) == (None, None, None)  # overtime's toss decides
    assert _covered(state, FootballField.PERIOD, FootballField.RECEIVING) == (
        FieldCoverage.REPORTED,
        FieldCoverage.UNAVAILABLE,
    )


@pytest.mark.parametrize(
    ("detail", "row_period", "period"),
    [
        ("End of 1st Overtime", 5, 5),
        ("End of OT", 5, 5),
        ("End of Overtime", 5, 5),
        ("End of 1st OT", 6, 5),  # the row's period already the next overtime's
        ("End of 2nd Overtime", 6, 6),
        ("End of 2nd OT", 6, 6),
        ("End of 2OT", 6, 6),
        ("End of 2nd", 6, 6),  # a bare ordinal the row's period places in overtime
        ("End of 1st", 5, 5),
    ],
)
def test_an_overtime_periods_end_is_that_overtimes(detail: str, row_period: int, period: int) -> None:
    state = _overtime(row_period, week=20, status_detail=detail, clock="0:00", **_TIED)
    assert state is not None
    assert (state.period, state.interval, state.overtime_next) == (period, FootballInterval.END_OF_QUARTER, False)
    assert state.possession is HomeAway.HOME  # the drive goes on into the next period


@pytest.mark.parametrize(
    ("detail", "row_period", "interval"),
    [
        ("End of Quarter", 3, FootballInterval.END_OF_QUARTER),  # doesn't say which
        ("End of 5th", 7, FootballInterval.END_OF_QUARTER),  # no quarter and not the row's overtime
        ("End of 9th Quarter", 3, FootballInterval.END_OF_QUARTER),
        ("End of the 4th", 5, FootballInterval.END_OF_QUARTER),
        ("End of 2nd Half", 6, FootballInterval.END_OF_QUARTER),  # no halftime in overtime
        ("End of 2nd Half", 2, FootballInterval.HALFTIME),
        ("Halftime", 2, FootballInterval.HALFTIME),
    ],
)
def test_words_that_name_no_period_keep_the_rows(detail: str, row_period: int, interval: FootballInterval) -> None:
    state = _polled(_row(status_detail=detail, period=row_period, clock="0:00"))
    assert state is not None and (state.period, state.interval) == (row_period, interval)


def test_a_decided_regulations_end_reads_as_the_4th_quarters_without_waiting_on_a_toss() -> None:
    state = _polled(_row(status_detail="End of 4th Quarter", period=5, clock="0:00"))  # PIT 0, CIN 10
    assert state is not None
    assert (state.period, state.interval, state.overtime_next) == (4, FootballInterval.END_OF_QUARTER, False)
    assert (state.possession, state.down, state.receiving) == (None, None, None)


def _final_drain(feed: FakeFeed) -> NflMetaLiveProvider:
    """A game that goes final at +10 s, its play feed read through, then drained at 10 s polls to +120 s."""
    feed.scores = [_scores(_synced("p1", period=4, clock="0:03", status_detail="0:03 - 4th")), _scores(_final_row())]
    feed.plays = [_page(_change("p1", 100, "M.Rudolph pass incomplete.", quarter=4), cursor="c1"), _page(cursor="c1")]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    for second in range(10, 130, 10):
        assert not provider.poll(GAME, _at(T0 + timedelta(seconds=second))).settled
    return provider


def test_the_final_drain_ends_with_a_read_on_its_boundary_that_finds_a_late_decisive_row() -> None:
    feed = FakeFeed()
    provider = _final_drain(feed)
    walk_off = _change(
        "p2",
        200,
        "C.Boswell 45 yard field goal is GOOD, Center-C.Kuntz.",
        play_type="field_goal_good",
        field_goal_result="made",
        posteam_abbr="PIT",
        quarter=4,
    )
    end = _change("p3", 300, "END GAME", play_type="end_of_game", quarter=4)
    feed.plays = [_page(walk_off, end, cursor="c2")]  # its row lands at +129 s, the drain's 119th second
    last = provider.poll(GAME, _at(T0 + timedelta(seconds=10) + FINAL_DRAIN))  # on the drain's boundary
    assert [event.summary.headline for event in last.events] == ["FIELD GOAL GOOD"]
    assert last.settled and last.caught_up and last.notes == ()
    reads = feed.play_reads()
    assert provider.poll(GAME, _at(T0 + timedelta(seconds=140))).settled and feed.play_reads() == reads  # parked


def test_a_final_draining_says_how_long_is_left_and_a_last_read_without_the_games_end_notes_the_gap() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1", period=4, clock="0:03", status_detail="0:03 - 4th")), _scores(_final_row())]
    feed.plays = [_page(_change("p1", 100, "M.Rudolph pass incomplete.", quarter=4), cursor="c1"), _page(cursor="c1")]
    provider = _provider(feed)
    assert provider.poll(GAME, _at(T0)).drain_left is None  # still live
    assert provider.poll(GAME, _at(T0 + S10)).drain_left == FINAL_DRAIN  # final: the drain starts
    assert provider.poll(GAME, _at(T0 + S30)).drain_left == FINAL_DRAIN - S20
    last = provider.poll(GAME, _at(T0 + S10 + FINAL_DRAIN))  # its pages complete, and empty
    assert last.settled and last.drain_left is None and not last.caught_up
    assert [(note.kind, note.detail) for note in last.notes] == [
        (FeedNoteKind.FINAL_INCOMPLETE, "no end of game in the feed")
    ]


def test_the_halftime_hold_and_the_final_drain_run_their_length_whatever_the_wall_clock_does() -> None:
    feed = FakeFeed()
    halftime = _scores(_synced("p0", status_detail="Halftime", clock="0:00"))
    feed.scores = [_scores(_row()), halftime, _scores(_final_row())]
    feed.plays = [_page(_change("p0", 100, "A.Rodgers kneels to PIT 21 for -1 yards."))]
    provider = _provider(feed)
    clock = FakeClock(T0)
    provider.poll(GAME, clock.read())
    clock.advance(S10)
    assert provider.poll(GAME, clock.read()).break_ends_at == T0 + S10 + HALFTIME_HOLD  # dated on the wall clock
    clock.jump(-timedelta(minutes=10))  # the wall clock is set back ten minutes
    second = timedelta(seconds=1)
    clock.advance(HALFTIME_HOLD - second)
    assert provider.holding(GAME, clock.read())
    clock.advance(second)
    assert not provider.holding(GAME, clock.read())  # thirteen minutes after the break began, not 23
    provider.poll(GAME, clock.read())  # the final
    clock.jump(timedelta(hours=1))  # and now ahead an hour
    clock.advance(FINAL_DRAIN - second)
    assert not provider.poll(GAME, clock.read()).settled  # still draining
    clock.advance(second)
    assert provider.poll(GAME, clock.read()).settled  # two minutes after the final, by the monotonic clock


@pytest.mark.parametrize("answer", [RuntimeError("timed out"), _page(more=True, cursor="c9")])
def test_a_final_whose_last_read_doesnt_finish_notes_the_gap_then_settles(answer: Any) -> None:
    feed = FakeFeed()
    provider = _final_drain(feed)
    feed.plays = [answer]
    last = provider.poll(GAME, _at(T0 + timedelta(seconds=10) + FINAL_DRAIN))
    assert last.settled and [note.kind for note in last.notes][-1] is FeedNoteKind.FINAL_INCOMPLETE
    reads = feed.play_reads()
    provider.poll(GAME, _at(T0 + timedelta(seconds=140)))
    assert feed.play_reads() == reads  # parked all the same


def test_a_matched_play_a_complete_read_lacks_is_read_for_again_for_a_while() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1"))]
    run = _change("p1", 200, "S.Perine right guard for 2 yards.", yards_gained=2)
    feed.plays = [_page(_change("p0", 100, "C.Brown up the middle for 4 yards."), cursor="c1"), _page(), _page(run)]
    provider = _provider(feed)
    first = provider.poll(GAME, _at(T0))  # the scoreboard names p1; the feed, read to its end, doesn't have it
    assert [note.kind for note in first.notes] == [FeedNoteKind.PLAY_MISSING] and not first.caught_up
    assert provider.poll(GAME, _at(T0 + S10)).notes == ()  # read again: still not there
    found = provider.poll(GAME, _at(T0 + S20))  # read again: there it is
    assert [event.summary.headline for event in found.events] == ["2 YARD RUN"] and found.caught_up
    provider.poll(GAME, _at(T0 + S30))
    assert feed.play_reads() == 3  # read through for p1 now: not again

    feed = FakeFeed()
    feed.scores = [_scores(_synced("p9"))]
    provider = _provider(feed)
    for second in range(0, 30, 10):
        provider.poll(GAME, _at(T0 + timedelta(seconds=second)))
    gave_up = provider.poll(GAME, _at(T0 + MISMATCH_RETRY))
    assert [note.detail for note in gave_up.notes] == ["still not in the feed: waiting for the next play"]
    provider.poll(GAME, _at(T0 + MISMATCH_RETRY + S10))
    assert feed.play_reads() == 4  # three polls more for it, and then no more


def test_a_board_starting_mid_break_whose_first_read_fails_drains_before_its_hold() -> None:
    written = T0 - timedelta(minutes=4)
    feed = _half_ended(written)
    feed.plays = [RuntimeError("timed out"), *feed.plays]
    provider = _provider(feed)
    first = provider.poll(GAME, _at(T0))
    assert not provider.holding(GAME, _at(T0 + S10)) and first.break_ends_at is None  # a short drain first
    second = provider.poll(GAME, _at(T0 + S10))  # read through now
    assert provider.holding(GAME, _at(T0 + S20))
    assert second.break_ends_at == written + HALFTIME_HOLD  # the break began when the half ended
    stuck = _half_ended(written)
    stuck.plays = [RuntimeError("timed out")]
    failing = _provider(stuck)
    failing.poll(GAME, _at(T0))
    failing.poll(GAME, _at(T0 + S10))
    assert not failing.holding(GAME, _at(T0 + S20))
    late = failing.poll(GAME, _at(T0 + HALFTIME_GRACE))  # the grace is up: hold, with no countdown to show
    assert failing.holding(GAME, _at(T0 + HALFTIME_GRACE + S10)) and late.break_ends_at is None


# --- what each field of the state rests on -------------------------------------------------------------

_SNAP = (FootballField.POSSESSION, FootballField.DOWN_DISTANCE, FootballField.SPOT)
_COUNTS = (FootballField.TIMEOUTS, FootballField.CHALLENGES)


def _covered(state: FootballGameState | None, *fields: FootballField) -> tuple[FieldCoverage, ...]:
    assert state is not None
    return tuple(state.coverage[field] for field in fields)


def _polled(*rows: dict[str, Any], plays: list[Any] | None = None) -> FootballGameState | None:
    """The state the last of ``rows`` reads as, one poll a row, over the play feed ``plays``."""
    feed = FakeFeed()
    feed.scores = [_scores(row) for row in rows]
    if plays is not None:
        feed.plays = plays
    provider = _provider(feed)
    for _ in rows[:-1]:
        provider.poll(GAME, _at(T0))
    return provider.poll(GAME, _at(T0)).state


def test_a_live_row_is_reported_and_the_counts_are_inferred_from_plays_read_to_their_end() -> None:
    state = _polled(_row())
    assert state is not None
    receiving = {FootballField.RECEIVING: FieldCoverage.NOT_APPLICABLE}  # no break, so no kickoff ending one
    assert state.coverage == CoverageMap.of({**dict.fromkeys(_COUNTS, FieldCoverage.INFERRED), **receiving})
    assert all(state.known(field) for field in FootballField if field is not FootballField.RECEIVING)


def test_counts_withheld_until_the_plays_are_read_through_are_unavailable_then_inferred() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p1"))]
    feed.plays = [
        _page(_change("p0", 100, "A.Back up the middle for 4 yards."), more=True, cursor="c1"),
        RuntimeError("connection reset"),
        _page(_change("p1", 200, "B.Back right guard for 2 yards.", yards_gained=2)),
    ]
    provider = _provider(feed)
    first = provider.poll(GAME, _at(T0)).state
    assert first is not None and (first.timeouts, first.challenges) == (None, None)
    assert _covered(first, *_COUNTS) == (FieldCoverage.UNAVAILABLE,) * 2
    assert not first.known(FootballField.TIMEOUTS) and not first.known(FootballField.CHALLENGES)
    second = provider.poll(GAME, _at(T0 + S10)).state
    assert _covered(second, *_COUNTS) == (FieldCoverage.INFERRED,) * 2


@pytest.mark.parametrize(
    ("situation", "expected"),
    [
        (None, (FieldCoverage.UNAVAILABLE,) * 3),
        (
            {"possession_abbr": "PIT", "down": 2, "distance": 3, "yardline_100": 0},
            (FieldCoverage.REPORTED, FieldCoverage.REPORTED, FieldCoverage.UNAVAILABLE),  # the down stands alone
        ),
        (
            {"possession_abbr": "PIT", "down": None, "distance": None, "yardline_100": 65},
            (FieldCoverage.REPORTED, FieldCoverage.UNAVAILABLE, FieldCoverage.REPORTED),
        ),
        ({"possession_abbr": "DAL", "down": 2, "distance": 3, "yardline_100": 40}, (FieldCoverage.UNAVAILABLE,) * 3),
    ],
)
def test_a_next_snap_the_row_doesnt_place_is_unavailable(situation: Any, expected: tuple[FieldCoverage, ...]) -> None:
    assert _covered(_polled(_row(situation=situation)), *_SNAP) == expected


def test_a_row_missing_its_clock_period_or_status_shows_stand_ins_for_them() -> None:
    state = _polled(_row(clock=None, period=0, status_detail=None))
    assert state is not None and (state.clock_seconds, state.period, state.interval) == (0, 1, None)
    fields = (FootballField.CLOCK, FootballField.PERIOD, FootballField.INTERVAL)
    assert _covered(state, *fields) == (FieldCoverage.DEFAULTED,) * 3
    assert not any(state.known(field) for field in fields)


def test_after_the_final_there_is_nothing_left_to_count_or_snap() -> None:
    state = _polled(_final_row())
    assert _covered(state, *_SNAP, *_COUNTS, FootballField.RECEIVING) == (FieldCoverage.NOT_APPLICABLE,) * 6
    assert _covered(state, FootballField.INTERVAL) == (FieldCoverage.REPORTED,)


def test_a_finals_snap_means_nothing_even_when_the_feed_left_its_last_down_line_behind() -> None:
    goal = {"possession_abbr": "CIN", "down": 1, "distance": 4, "text": "1st & Goal at PIT 4", "yardline_100": 4}
    state = _polled(_row(situation=goal), _final_row(situation=goal, home_team={"abbr": "CIN", "score": 16}))
    assert _covered(state, *_SNAP) == (FieldCoverage.NOT_APPLICABLE,) * 3


def test_a_down_line_left_behind_by_a_score_is_unavailable_until_the_feed_writes_a_new_one() -> None:
    goal = {"possession_abbr": "CIN", "down": 1, "distance": 4, "text": "1st & Goal at PIT 4", "yardline_100": 4}
    scored = {"abbr": "CIN", "score": 16}
    state = _polled(_row(situation=goal), _row(situation=goal, home_team=scored))
    assert _covered(state, *_SNAP) == (FieldCoverage.UNAVAILABLE,) * 3
    unplaced = {**goal, "possession_abbr": "DAL"}  # a line the row never placed stays unavailable, not reported
    state = _polled(_row(situation=unplaced), _row(situation=unplaced, home_team=scored))
    assert _covered(state, *_SNAP) == (FieldCoverage.UNAVAILABLE,) * 3


def test_halftime_infers_who_receives_and_has_no_timeouts_or_snap_to_show() -> None:
    opening = "K.Kicker kicks 60 yards from PIT 35 to CIN 5. R.Returner to CIN 24 for 19 yards."
    plays = [_page(_change("p1", 1, opening, play_type="kickoff", quarter=1, posteam_abbr="CIN"))]
    state = _polled(_synced("p1", status_detail="Halftime", clock="0:00"), plays=plays)
    assert state is not None and (state.receiving, state.possession) == (HomeAway.AWAY, None)
    assert _covered(state, FootballField.RECEIVING, *_SNAP, *_COUNTS) == (
        FieldCoverage.INFERRED,
        FieldCoverage.NOT_APPLICABLE,  # no one has the ball over the break
        FieldCoverage.NOT_APPLICABLE,
        FieldCoverage.NOT_APPLICABLE,
        FieldCoverage.NOT_APPLICABLE,  # timeouts start over for the second half
        FieldCoverage.INFERRED,
    )
    unseen = _polled(_row(status_detail="Halftime", clock="0:00"))  # no opening kickoff in the plays
    assert unseen is not None and (unseen.receiving, unseen.possession) == (None, None)
    assert _covered(unseen, FootballField.RECEIVING, FootballField.POSSESSION) == (
        FieldCoverage.UNAVAILABLE,
        FieldCoverage.NOT_APPLICABLE,
    )


def test_the_second_half_s_receiver_rides_with_a_live_answer_once_the_plays_are_read_through() -> None:
    opening = "K.Kicker kicks 60 yards from PIT 35 to CIN 5. R.Returner to CIN 24 for 19 yards."
    kickoff = _change("p1", 1, opening, play_type="kickoff", quarter=1, posteam_abbr="CIN")
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p2")), _scores(_synced("p2"))]
    feed.plays = [
        _page(kickoff, more=True, cursor="c1"),
        RuntimeError("connection reset"),  # the first read stops short of the feed's end
        _page(_change("p2", 2, "B.Back right guard for 2 yards.", yards_gained=2)),
    ]
    provider = _provider(feed)
    assert provider.poll(GAME, _at(T0)).receiver is None  # part of the game: the kickoff seen could be a later one
    read_through = provider.poll(GAME, _at(T0 + S10))
    assert read_through.receiver == HalfReceiver(side=HomeAway.AWAY, basis=ReceiverBasis.OPENING_KICKOFF)


def test_the_game_s_numbers_ride_with_a_live_answer_in_full_once_the_plays_are_read_through() -> None:
    level: dict[str, Any] = {"period": 1, "home_team": {"abbr": "CIN", "score": 0}}
    run = _change("p1", 1, "B.Back right guard for 2 yards.", quarter=1, posteam_abbr="CIN", yards_gained=2)
    throw = "A.Passer pass short left to C.Catcher for 9 yards."
    caught = _change("p2", 2, throw, play_type="pass_reception", quarter=1, posteam_abbr="CIN", yards_gained=9)
    feed = FakeFeed()
    feed.scores = [_scores(_synced("p2", **level))]
    feed.plays = [_page(run, more=True, cursor="c1"), RuntimeError("connection reset"), _page(caught)]
    provider = _provider(feed)
    level_score = FootballBox(line_score=BySide((0,), (0,)))
    assert provider.poll(GAME, _at(T0)).box == level_score  # part of the game: only its score is sure
    box = provider.poll(GAME, _at(T0 + S10)).box
    assert box is not None and box.line_score == level_score.line_score
    assert box.passers is not None and box.passers.home is not None and box.passers.home.name == "A.Passer"
    pregame = FakeFeed()
    pregame.scores = [_scores(_row(phase="pre", period=0))]
    assert _provider(pregame).poll(GAME, _at(T0)).box is None


def test_without_an_opening_kickoff_or_before_kickoff_nothing_says_who_receives() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row())]
    assert _provider(feed).poll(GAME, _at(T0)).receiver is None
    pregame = FakeFeed()
    pregame.scores = [_scores(_row(phase="pre", period=0))]
    assert _provider(pregame).poll(GAME, _at(T0)).receiver is None


def test_regulations_end_has_no_snap_or_counts_until_overtime_starts() -> None:
    state = _polled(_row(status_detail="End of 4th Quarter", period=4, clock="0:00"))
    assert _covered(state, *_SNAP, *_COUNTS) == (FieldCoverage.NOT_APPLICABLE,) * 5
    tied = _row(status_detail="End of 4th Quarter", period=4, clock="0:00", away_team={"abbr": "PIT", "score": 10})
    state = _polled(tied)
    assert state is not None and state.overtime_next and state.receiving is None
    assert _covered(state, FootballField.RECEIVING) == (FieldCoverage.UNAVAILABLE,)  # until overtime's coin toss


def test_overtime_has_no_challenges_and_postseason_overtimes_timeouts_are_unavailable() -> None:
    assert _covered(_overtime(5, week=11), *_COUNTS) == (FieldCoverage.INFERRED, FieldCoverage.NOT_APPLICABLE)
    assert _covered(_overtime(5, week=19), *_COUNTS) == (FieldCoverage.UNAVAILABLE, FieldCoverage.NOT_APPLICABLE)


def test_a_kickoff_infers_the_kicker_and_spot_and_has_no_down() -> None:
    touchdown = "A.Passer pass short left to B.Catcher for 2 yards, TOUCHDOWN. C.Kicker extra point is GOOD."
    scoring = _change(
        "p1",
        1,
        touchdown,
        play_type="passing_touchdown",
        touchdown=True,
        extra_point_result="good",
        posteam_abbr="CIN",
    )
    state = _polled(_synced("p1", situation=None, period=2), plays=[_page(scoring)])
    assert state is not None and state.set_piece is SetPiece.KICKOFF
    assert _covered(state, *_SNAP) == (FieldCoverage.INFERRED, FieldCoverage.NOT_APPLICABLE, FieldCoverage.INFERRED)
    toss = _overtime(5, week=11, situation=None, status_detail="15:00 - OT")  # the toss decides who kicks
    assert toss is not None and toss.set_piece is SetPiece.KICKOFF and toss.possession is None
    assert _covered(toss, *_SNAP) == (
        FieldCoverage.UNAVAILABLE,
        FieldCoverage.NOT_APPLICABLE,
        FieldCoverage.UNAVAILABLE,
    )


_SCORED = _change(
    "p1",
    1,
    "A.Passer pass short left to B.Catcher for 2 yards, TOUCHDOWN. C.Kicker extra point is GOOD.",
    play_type="passing_touchdown",
    touchdown=True,
    extra_point_result="good",
    posteam_abbr="CIN",
)
_TOUCHBACK = "C.Kicker kicks 65 yards from CIN 35 to end zone, Touchback."


def _kicked(words: str, play_id: str = "p2", **play: Any) -> dict[str, Any]:
    """CIN's kickoff to PIT after its touchdown; a kickoff's row names the receiving team."""
    return _change(play_id, 2, words, **{"play_type": "kickoff", "posteam_abbr": "PIT", **play})


def _snap(state: FootballGameState | None) -> tuple[Any, ...]:
    assert state is not None
    return (state.possession, state.down, state.distance, state.yards_to_goal, state.set_piece)


def test_a_kickoff_leaves_the_receiver_first_and_ten_where_the_kick_left_the_ball() -> None:
    state = _polled(_synced("p2", situation=None), plays=[_page(_SCORED, _kicked(_TOUCHBACK))])
    assert _snap(state) == (HomeAway.AWAY, 1, 10, 65, None)  # PIT's own 35
    assert _covered(state, *_SNAP) == (FieldCoverage.INFERRED,) * 3
    returned = "C.Kicker kicks 61 yards from CIN 35 to PIT 4. R.Returner to PIT 31 for 27 yards (D.Cover)."
    assert _snap(_polled(_synced("p2", situation=None), plays=[_page(_SCORED, _kicked(returned))])) == (
        HomeAway.AWAY,
        1,
        10,
        69,
        None,
    )


def test_a_kick_the_kicking_team_recovers_inside_the_ten_leaves_it_goal_to_go() -> None:
    muffed = "C.Kicker kicks 64 yards from CIN 35 to PIT 1. R.Returner MUFFS catch, RECOVERED by CIN-D.Cover at PIT 2."
    state = _polled(_synced("p2", situation=None), plays=[_page(_SCORED, _kicked(muffed, fumble_lost=True))])
    assert _snap(state) == (HomeAway.HOME, 1, 2, 2, None)
    assert state is not None and state.goal_to_go


def test_a_kick_the_words_dont_place_still_gives_the_receiver_the_ball_and_a_first_down() -> None:
    state = _polled(_synced("p2", situation=None), plays=[_page(_SCORED, _kicked("C.Kicker kicks 65 yards."))])
    assert _snap(state) == (HomeAway.AWAY, 1, 10, None, None)
    assert _covered(state, *_SNAP) == (FieldCoverage.INFERRED, FieldCoverage.INFERRED, FieldCoverage.UNAVAILABLE)


def test_a_down_line_a_score_left_behind_gives_way_to_the_kickoff_s_snap_until_a_fresh_one() -> None:
    goal = {"possession_abbr": "CIN", "down": 1, "distance": 4, "text": "1st & Goal at PIT 4", "yardline_100": 4}
    fresh = {"possession_abbr": "PIT", "down": 1, "distance": 10, "text": "1st & 10 at PIT 30", "yardline_100": 70}
    feed = FakeFeed()
    feed.scores = [
        _scores(_synced("p0", situation=goal)),
        _scores(_synced("p2", situation=goal, home_team={"abbr": "CIN", "score": 17})),  # the line stays behind
        _scores(_synced("p2", situation=fresh, home_team={"abbr": "CIN", "score": 17})),
    ]
    feed.plays = [
        _page(_change("p0", 0, "B.Back up the middle to PIT 4 for 2 yards.")),
        _page(_SCORED, _kicked(_TOUCHBACK)),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    inferred = provider.poll(GAME, _at(T0 + S10)).state
    assert _snap(inferred) == (HomeAway.AWAY, 1, 10, 65, None)
    reported = provider.poll(GAME, _at(T0 + S20)).state
    assert _snap(reported) == (HomeAway.AWAY, 1, 10, 70, None)  # the scoreboard's own line wins
    assert _covered(reported, *_SNAP) == (FieldCoverage.REPORTED,) * 3


def test_points_no_play_accounts_for_yet_hold_back_the_kickoff_s_snap() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_synced("p2", situation=None)),
        _scores(_synced("p3", situation=None, away_team={"abbr": "PIT", "score": 6})),  # PIT scored on a later snap
    ]
    feed.plays = [_page(_SCORED, _kicked(_TOUCHBACK)), _page()]
    provider = _provider(feed)
    assert _snap(provider.poll(GAME, _at(T0)).state) == (HomeAway.AWAY, 1, 10, 65, None)
    behind = provider.poll(GAME, _at(T0 + S10)).state
    assert _snap(behind) == (None, None, None, None, None)
    assert _covered(behind, *_SNAP) == (FieldCoverage.UNAVAILABLE,) * 3


@pytest.mark.parametrize(
    ("row", "plays"),
    [
        (_synced("p2", situation=None, clock="0:00", status_detail="0:00 - 2nd"), [_SCORED, _kicked(_TOUCHBACK)]),
        (
            _synced("p3", situation=None, clock="0:00"),
            [_SCORED, _kicked(_TOUCHBACK), _change("p3", 3, "END QUARTER 2", play_type="end_of_half")],
        ),
    ],
)
def test_no_first_down_follows_a_kick_the_half_ended_on(row: dict[str, Any], plays: list[Any]) -> None:
    state = _polled(row, plays=[_page(*plays)])
    assert _snap(state) == (None, None, None, None, None)
    assert _covered(state, *_SNAP) == (FieldCoverage.UNAVAILABLE,) * 3


def test_a_kickoff_returned_for_a_score_leaves_the_returners_try_not_a_first_down() -> None:
    returned = _kicked(
        "C.Kicker kicks 99 yards from CIN 35 to PIT -34. R.Returner for 100 yards, TOUCHDOWN.",
        play_type="kickoff_return_touchdown",
        touchdown=True,
    )
    state = _polled(_synced("p2", situation=None), plays=[_page(_SCORED, returned)])
    assert _snap(state) == (HomeAway.AWAY, None, None, None, SetPiece.TRY)


def _line(possession: str, to_goal: int, down: int = 1, distance: int = 10) -> dict[str, Any]:
    """A scoreboard line, written fresh."""
    return {"possession_abbr": possession, "down": down, "distance": distance, "text": "line", "yardline_100": to_goal}


def test_a_touchdown_s_pending_try_gives_the_scorer_the_ball_and_no_down() -> None:
    state = _polled(_home(16, "p1", situation=None), plays=[_page(_scoring("p1", 1))])
    assert _snap(state) == (HomeAway.HOME, None, None, None, SetPiece.TRY)
    assert _covered(state, *_SNAP) == (
        FieldCoverage.INFERRED,
        FieldCoverage.NOT_APPLICABLE,  # a try has no down
        FieldCoverage.UNAVAILABLE,
    )


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (_line("CIN", 15, distance=15), (HomeAway.HOME, None, None, 15, SetPiece.EXTRA_POINT)),  # its down unshown
        (_line("CIN", 2, distance=2), (HomeAway.HOME, None, None, 2, SetPiece.TWO_POINT)),
        (_line("CIN", 8, distance=8), (HomeAway.HOME, None, None, 8, SetPiece.TRY)),  # moved by a flag: kind unknown
    ],
)
def test_only_a_fresh_line_s_spot_tells_a_try_s_kind(line: dict[str, Any], expected: tuple[Any, ...]) -> None:
    state = _polled(_home(16, "p1", situation=line), plays=[_page(_scoring("p1", 1))])
    assert _snap(state) == expected
    assert _covered(state, FootballField.DOWN_DISTANCE, FootballField.SPOT) == (
        FieldCoverage.NOT_APPLICABLE,
        FieldCoverage.REPORTED,
    )


def test_a_fresh_line_giving_the_other_side_the_ball_stands_over_a_try_the_plays_still_owe() -> None:
    state = _polled(_home(16, "p1", situation=_line("PIT", 75)), plays=[_page(_scoring("p1", 1))])
    assert _snap(state) == (HomeAway.AWAY, 1, 10, 75, None)  # the plays trail: the try is already done
    assert _covered(state, FootballField.DOWN_DISTANCE, FootballField.SPOT) == (
        FieldCoverage.REPORTED,
        FieldCoverage.REPORTED,
    )


def test_a_line_the_touchdown_left_behind_tells_nothing_of_its_try() -> None:
    goal = _line("CIN", 4, distance=4)
    state = _polled(_home(10, "p0", situation=goal), _home(16, "p1", situation=goal), plays=[_page(_scoring("p1", 1))])
    assert _snap(state) == (HomeAway.HOME, None, None, None, SetPiece.TRY)


def test_a_defense_s_touchdown_gives_the_defense_its_try() -> None:
    pick_six = _change(
        "p1",
        1,
        "A.Passer pass short left INTERCEPTED by D.Back. D.Back for 40 yards, TOUCHDOWN.",
        play_type="interception_return_touchdown",
        touchdown=True,
        interception=True,
        posteam_abbr="CIN",
    )
    state = _polled(_synced("p1", situation=None, away_team={"abbr": "PIT", "score": 6}), plays=[_page(pick_six)])
    assert _snap(state) == (HomeAway.AWAY, None, None, None, SetPiece.TRY)


def _ot(number: int, words: str, play_type: str, offense: str | None, quarter: int = 5, **play: Any) -> Any:
    """An overtime play; its row names the team with the ball (a kickoff's, the receiver)."""
    return _change(f"o{number}", number, words, play_type=play_type, quarter=quarter, posteam_abbr=offense, **play)


def _ot_kickoff(number: int, receiver: str, quarter: int = 5) -> Any:
    return _ot(number, "K.Kicker kicks 65 yards to end zone, Touchback.", "kickoff", receiver, quarter)


def _ot_touchdown(number: int, offense: str | None, quarter: int = 5, **play: Any) -> Any:
    return _ot(number, _TD, "passing_touchdown", offense, quarter, touchdown=True, **play)


_OT_FIELD_GOAL = "K.Kicker 40 yard field goal is GOOD."
_OPENS = _ot_kickoff(1, "CIN")  # PIT kicks off overtime to CIN


@pytest.mark.parametrize(
    ("plays", "expected"),
    [
        (  # the opening possession's touchdown: PIT still gets the ball
            [_OPENS, _ot(2, "C.Brown up the middle for 4 yards.", "rush", "CIN"), _ot_touchdown(3, "CIN")],
            (HomeAway.HOME, SetPiece.TRY),
        ),
        (  # a kickoff returned for one on the opening play: the kicking team hasn't had the ball yet
            [
                _ot(
                    1,
                    "K.Kicker kicks 65 yards to CIN 0. R.Returner for 100 yards, TOUCHDOWN.",
                    "kickoff_return_touchdown",
                    "CIN",
                    touchdown=True,
                )
            ],
            (HomeAway.HOME, SetPiece.TRY),
        ),
        (  # the second possession's touchdown takes the lead over a field goal: the game is over
            [_OPENS, _ot(2, _OT_FIELD_GOAL, "field_goal_good", "CIN"), _ot_kickoff(3, "PIT"), _ot_touchdown(4, "PIT")],
            (None, None),
        ),
        (  # it trails a touchdown and its extra point: the try can tie it, or win it with two
            [
                _OPENS,
                _ot_touchdown(2, "CIN", extra_point_result="good"),
                _ot_kickoff(3, "PIT"),
                _ot_touchdown(4, "PIT"),
            ],
            (HomeAway.AWAY, SetPiece.TRY),
        ),
        (  # it ties a touchdown whose try failed: the try can win it
            [
                _OPENS,
                _ot_touchdown(2, "CIN", extra_point_result="failed"),
                _ot_kickoff(3, "PIT"),
                _ot_touchdown(4, "PIT"),
            ],
            (HomeAway.AWAY, SetPiece.TRY),
        ),
        (  # the defense's touchdown on the opening possession ends it
            [
                _OPENS,
                _ot(
                    2,
                    "C.Passer pass INTERCEPTED by P.Safety, TOUCHDOWN.",
                    "interception_return_touchdown",
                    "CIN",
                    touchdown=True,
                    interception=True,
                ),
            ],
            (None, None),
        ),
        (  # a later postseason period carries on from the one before, where CIN had the ball and punted
            [_OPENS, _ot(2, "P.Punter punts 50 yards to PIT 20.", "punt", "CIN"), _ot_touchdown(3, "PIT", quarter=6)],
            (None, None),
        ),
        (  # a score whose side can't be told: the try shows, and the final replaces it
            [_OPENS, _ot(2, _OT_FIELD_GOAL, "field_goal_good", None), _ot_kickoff(3, "PIT"), _ot_touchdown(4, "PIT")],
            (HomeAway.AWAY, SetPiece.TRY),
        ),
    ],
)
def test_an_overtime_touchdown_has_a_try_unless_it_ended_the_game(plays: list[Any], expected: tuple[Any, ...]) -> None:
    period = max(change["play"]["quarter"] for change in plays)
    row = _synced(plays[-1]["source_play_id"], situation=None, period=period, week=19, status_detail="6:00 - OT")
    state = _polled(row, plays=[_page(*plays)])
    assert _snap(state)[0::4] == expected


def test_where_the_first_overtime_touchdown_wins_it_has_no_try() -> None:
    row = _synced("o2", situation=None, period=5, week=11, kickoff_at="2024-11-17T18:00:00.000Z")
    state = _polled(row, plays=[_page(_OPENS, _ot_touchdown(2, "CIN"))])
    assert _snap(state) == (None, None, None, None, None)


def test_once_the_try_is_in_the_kickoff_follows_and_the_basis_names_each() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_home(16, "p1", situation=None)),
        _scores(_home(17, "p1", situation=None)),
        _scores(_home(17, "p1", situation=None)),
    ]
    feed.plays = [_page(_scoring("p1", 1)), _page(_scoring("p1", 1, revision=2, extra_point_result="good"))]
    provider = _provider(feed)
    trying = provider.poll(GAME, _at(T0))
    assert _snap(trying.state)[4] is SetPiece.TRY
    assert trying.basis is not None and trying.basis.words == "absent | try (unknown)"
    kicking = provider.poll(GAME, _at(T0 + S10))
    assert _snap(kicking.state) == (HomeAway.HOME, None, None, 65, SetPiece.KICKOFF)
    assert kicking.basis is not None and kicking.basis.words == "absent | kickoff (score)"


def test_a_try_a_fresh_line_placed_is_named_by_the_kind_it_told() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_home(16, "p1", situation=_line("CIN", 15, distance=15))),
        _scores(_home(16, "p1", situation=_line("CIN", 10, distance=10))),  # a flag moves it: the kind already told
        _scores(_final_row(home_team={"abbr": "CIN", "score": 16})),  # a try waived at the end ends with the final
    ]
    feed.plays = [_page(_scoring("p1", 1, quarter=4))]
    for row in feed.scores[:2]:
        row["data"][0].update(period=4, clock="0:00", status_detail="0:00 - 4th")
    provider = _provider(feed)
    placed = provider.poll(GAME, _at(T0))
    assert _snap(placed.state)[4] is SetPiece.EXTRA_POINT
    assert placed.basis is not None and placed.basis.words == "taken | try (kick)"
    moved = provider.poll(GAME, _at(T0 + S10))
    assert _snap(moved.state)[3:] == (10, SetPiece.TRY)
    assert moved.basis is not None and moved.basis.words == "taken | try (unknown)"
    final = provider.poll(GAME, _at(T0 + S20))
    assert _snap(final.state) == (None, None, None, None, None)
    assert final.basis is not None and final.basis.words == "break"


@pytest.mark.parametrize(
    ("changes", "stage"),
    [
        ({"week": 11}, SeasonStage.REGULAR),
        ({"week": 18}, SeasonStage.REGULAR),
        ({"week": 19}, SeasonStage.POSTSEASON),
        ({}, SeasonStage.UNKNOWN),
        ({"week": 0}, SeasonStage.UNKNOWN),
    ],
)
def test_a_games_stage_comes_from_its_week(changes: dict[str, Any], stage: SeasonStage) -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row(**changes))]
    game = _provider(feed).poll(GAME, _at(T0)).game
    assert game.stage is stage
    assert (game.game_number, game.provider_date, game.neutral_site, game.national_broadcast) == (None,) * 4


@pytest.mark.parametrize("week", [1, 2, 3, 4])
def test_no_nfl_game_is_known_to_be_in_the_preseason_so_the_nerf_leaves_each_alone(week: int) -> None:
    """A preseason week numbered 1-4 would read as the regular season's: no field is known to mark the preseason,
    and none is guessed at until one is seen."""
    feed = FakeFeed()
    feed.scores = [_scores(_row(week=week))]
    game = _provider(feed).poll(GAME, _at(T0)).game
    assert game.stage is SeasonStage.REGULAR and not in_preseason(game)


# --- slate reads: several games in one live-scores read, no plays ---------------------------------------------


def _game_row(game_id: int, away: str, home: str, phase: str, **changes: Any) -> dict[str, Any]:
    return _row(
        game_id=game_id,
        away_team={"abbr": away, "score": 3},
        home_team={"abbr": home, "score": 7},
        phase=phase,
        **changes,
    )


def test_the_day_list_reads_every_listed_game_unfiltered_as_answers_without_plays() -> None:
    feed = FakeFeed()
    pre = _game_row(1, "CAR", "ATL", "pre", period=0, situation=None)
    final = _game_row(3, "DAL", "NYG", "post", status_detail="Final", play_sync={"status": "unknown"})
    unreadable = _game_row(4, "XXX", "NYG", "in")
    feed.scores = [_scores(pre, _row(), final, unreadable, "junk", {"game_id": "5"}, poll=7)]
    slate = _provider(feed).day_list()
    assert feed.requests == [("/api/v1/live-scores", {})]  # unfiltered
    assert [snapshot.game.id.raw for snapshot in slate.snapshots] == ["1", str(GAME), "3"]
    assert slate.listed == frozenset({1, GAME, 3, 4})  # every id it listed, read or not
    assert slate.warnings == (
        "game 4: unreadable (KeyError: 'XXX')",
        "game 5: unreadable (ValueError: no kickoff time)",
    )
    upcoming, live, done = slate.snapshots
    assert (upcoming.phase, upcoming.state, upcoming.game.status) == (NflPhase.PRE, None, GameStatus.PREGAME)
    assert all(snapshot.events == () and not snapshot.caught_up for snapshot in slate.snapshots)
    assert all(snapshot.poll_every == DurationSeconds(7) for snapshot in slate.snapshots)
    assert [snapshot.settled for snapshot in slate.snapshots] == [False, False, True]  # a final has nothing left
    assert live.state is not None and live.state.timeouts is None  # only the plays could count them
    assert live.state.coverage[FootballField.TIMEOUTS] is FieldCoverage.UNAVAILABLE
    assert done.state is not None and done.state.interval is FootballInterval.FINAL
    assert done.state.coverage[FootballField.TIMEOUTS] is FieldCoverage.NOT_APPLICABLE  # nothing left to spend
    assert done.state.coverage[FootballField.CHALLENGES] is FieldCoverage.NOT_APPLICABLE


def test_a_slate_read_at_halftime_has_no_timeouts_to_count() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row(status_detail="Halftime", clock="0:00", situation=None))]
    [snapshot] = _provider(feed).day_list().snapshots
    assert snapshot.state is not None and snapshot.state.interval is FootballInterval.HALFTIME
    assert snapshot.state.coverage[FootballField.TIMEOUTS] is FieldCoverage.NOT_APPLICABLE  # they start over
    assert snapshot.state.coverage[FootballField.CHALLENGES] is FieldCoverage.UNAVAILABLE


def test_the_live_scores_read_names_its_games_and_asks_only_those_in_progress() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_row())]
    provider = _provider(feed)
    [snapshot] = provider.live_scores([GAME, 7]).snapshots
    assert feed.requests == [("/api/v1/live-scores", {"phase": "in", "game_ids": f"7,{GAME}"})]
    assert snapshot.phase is NflPhase.IN and snapshot.events == ()
    for wrong in ([], list(range(101))):
        with pytest.raises(ValueError, match="names 1 to 100 games"):
            provider.live_scores(wrong)


def test_a_games_scoreboard_is_read_by_its_id_or_says_why_it_cant_be() -> None:
    feed = FakeFeed()
    final = _row(phase="post", status_detail="Final")
    feed.scores = [
        _scores(_game_row(7, "DAL", "NYG", "in"), final),
        _scores(),
        _scores(_row(away_team={"abbr": "XXX"})),
    ]
    provider = _provider(feed)
    snapshot = provider.scoreboard(GAME)
    assert feed.requests == [("/api/v1/live-scores", {"game_id": GAME})]
    assert snapshot.game.id.raw == str(GAME) and snapshot.settled and snapshot.events == ()
    with pytest.raises(ProviderError, match=f"NFLMeta has no readable game {GAME}: no longer lists it"):
        provider.scoreboard(GAME)
    with pytest.raises(ProviderError, match=f"game {GAME}: unreadable \\(KeyError: 'XXX'\\)"):
        provider.scoreboard(GAME)


def test_the_hold_s_end_is_known_once_it_has_begun_and_games_are_dated_in_the_league_s_zone() -> None:
    feed = FakeFeed()
    halftime = _scores(_synced("p0", status_detail="Halftime", clock="0:00"))
    feed.scores = [_scores(_row()), halftime]
    feed.plays = [_page(_change("p0", 100, "Kneel."))]
    provider = _provider(feed)
    assert provider.hold_ends(GAME) is None  # never polled
    provider.poll(GAME, _at(T0))
    assert provider.hold_ends(GAME) is None  # no halftime yet
    provider.poll(GAME, _at(T0 + timedelta(minutes=1)))
    assert provider.hold_ends(GAME) == _at(T0 + timedelta(minutes=1) + HALFTIME_HOLD).monotonic
    assert str(provider.schedule_timezone) == "America/New_York"
