"""A turn's bounds on the shared board under `omni-board-policy/4` (`BOARD_POLICY.md` §6), through `BoardSession`:

- a turn that renews (its card winning again) is protected from the decision that renewed it, as a fresh turn is
  from its first frame, still ends where its card's turns fall, and is credited from where the last turn's credit
  stopped;
- a line that starts on a card already up keeps the card up for its runway, and the line that's up stays beside a
  newer field only while that field keeps the line's score;
- at a turn's end an overdue rescue goes before a waiting promotion;
- a display's loss heard after a turn was credited takes back the time it never showed, and owes again a recovery that
  time had discharged.

Every game is invented: two made-up clubs, AAA and BBB, and made-up plays, fields and times.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from omni.cards.base import (
    CardId,
    CardKind,
    CardPriority,
    DedupeKey,
    DisplayTiming,
    EndBasis,
    GameEnd,
    LayoutSupport,
    ScoreboardCard,
)
from omni.cards.football import LiveFootballCardPayload, PlayRef, StagedCaption
from omni.core.clock import MonotonicTime
from omni.core.enum import DisplayPriority, PanelProfile
from omni.core.time import DurationSeconds
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState, PlaySummary, PlayTone
from omni.policy.allocation import AllocationPolicy
from omni.policy.names import PolicyName
from omni.policy.settings import PolicySettings
from omni.policy.view import GameFacts
from omni.preferences.favorites import Favorites
from omni.tower.decisions import BaseReason, BaseTurnNote, ClampNote
from omni.tower.director import DirectorPolicy
from omni.tower.interruption import Interruption, InterruptionReason
from tests.board_policy import PROFILES, T0, Run, at, facts, major
from tests.football_fixtures import invented_game

V4 = PolicySettings(policy=PolicyName.BOARD_V4)
_SUNDAY = datetime(2026, 9, 20, 17, 0, tzinfo=timezone.utc)  # an early Sunday window: no game here is primetime
ONE, TWO, THREE = (invented_game(raw, start=_SUNDAY) for raw in ("901", "902", "903"))
_LAYOUT = LayoutSupport(profiles=frozenset(PROFILES))

_ZERO = FootballGameState(period=2, clock_seconds=600, away_score=0, home_score=0)
_SEVEN = FootballGameState(period=2, clock_seconds=590, away_score=7, home_score=0)  # after AAA's touchdown
_TEN = FootballGameState(period=2, clock_seconds=560, away_score=7, home_score=3)  # after BBB's field goal
_TAKEN = FootballGameState(period=2, clock_seconds=585, away_score=0, home_score=0)  # the touchdown's points gone
_TD = PlaySummary(tone=PlayTone.SCORE, headline="TOUCHDOWN AAA")
_FG = PlaySummary(tone=PlayTone.SCORE, headline="FIELD GOAL BBB")
_RUN = PlaySummary(tone=PlayTone.STANDARD, headline="AAA RUN +4")


def _staged(play: str, *, latest: float = 300) -> StagedCaption:
    return StagedCaption(
        play=PlayRef(play, play, 0), latest_start=MonotonicTime(latest), hard_end=MonotonicTime(latest + 30)
    )


def _card(
    game: TeamGame, kind: CardKind, suffix: str, payload: LiveFootballCardPayload, timing: DisplayTiming, **extra: Any
) -> ScoreboardCard[Any]:
    key = f"{game.id}:{suffix}"
    return ScoreboardCard(
        id=CardId(key),
        kind=kind,
        contest=game,
        timing=timing,
        priority=CardPriority(band=DisplayPriority.NORMAL, score=0.0),
        layout_support=_LAYOUT,
        dedupe_key=DedupeKey(key),
        payload=payload,
        **extra,
    )


def _live(
    game: TeamGame, state: FootballGameState = _ZERO, line: PlaySummary | None = None, *, available: float = 0
) -> ScoreboardCard[Any]:
    """``game``'s live card from ``available``: its field, and ``line``, its newest play's, staged to show."""
    caption = _staged(line.headline) if line is not None else None
    timing = DisplayTiming(
        available_at=T0 + timedelta(seconds=available),
        min_display=DurationSeconds(8),
        max_display=DurationSeconds(30),
    )
    payload = LiveFootballCardPayload(state=state, last_play=line, caption=caption)
    return _card(game, CardKind.LIVE_GAME, "live", payload, timing)


def _alert(game: TeamGame, *, released: float) -> ScoreboardCard[Any]:
    """A play card of ``game``'s released at ``released``, for a promotion to put up."""
    timing = DisplayTiming(
        available_at=T0 + timedelta(seconds=released),
        min_display=DurationSeconds(8),
        max_display=DurationSeconds(12),
        expires_at=T0 + timedelta(seconds=released + 200),
    )
    payload = LiveFootballCardPayload(state=_TEN, last_play=_FG, caption=_staged("x", latest=released + 120))
    return _card(game, CardKind.BIG_PLAY, "play:x", payload, timing)


def _final(game: TeamGame, *, ended: float) -> ScoreboardCard[Any]:
    timing = DisplayTiming(available_at=T0, min_display=DurationSeconds(8), max_display=DurationSeconds(8))
    ending = GameEnd(T0 + timedelta(seconds=ended), EndBasis.FIRST_SEEN)
    return _card(game, CardKind.FINAL, "final", LiveFootballCardPayload(state=_TEN), timing, ended=ending)


def _board(
    *cards: ScoreboardCard[Any],
    described: tuple[GameFacts, ...],
    profile: PanelProfile = PanelProfile.QUAD_128X64,
    rules: DirectorPolicy | None = None,
) -> Run:
    run = Run(profile=profile, settings=V4, favorites=Favorites(), rules=rules)
    run.stage(*cards)
    run.describe(*described)
    return run


def _even(*games: TeamGame) -> tuple[GameFacts, ...]:
    return tuple(facts(game, 0.4) for game in games)


def _offer(run: Run, card: ScoreboardCard[Any], *, released: float) -> None:
    """``card`` released at ``released`` with a promotion's offer for it, eligible at once."""

    def arrive() -> None:
        run.stage(card, when=released)
        run.offers.append(major(card, 2.0, eligible=released))

    run.publish_at(released, arrive)


def _lines(run: Run, game: TeamGame, since: float, until: float) -> list[tuple[float, str | None, str]]:
    """Each frame of ``game``'s live card cued from ``since`` until (not at) ``until``: its line and its score."""
    drawn = []
    for when, cue in run.cues:
        card = cue.payload
        if since <= when < until and isinstance(card, ScoreboardCard) and card.dedupe_key.raw == f"{game.id}:live":
            payload = card.payload
            assert isinstance(payload, LiveFootballCardPayload)
            line = payload.last_play.headline if payload.last_play is not None else None
            drawn.append((when, line, f"{payload.state.away_score}-{payload.state.home_score}"))
    return drawn


def _loss(last_word: float, heard: float) -> Interruption:
    return Interruption(serial=1, reason=InterruptionReason.OUTPUT_LOSS, before=at(last_word), after=at(heard))


def _key(card: ScoreboardCard[Any]) -> str:
    return card.dedupe_key.raw


# --- A renewed turn -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("renewed", [True, False], ids=["renewed", "fresh"])
def test_an_alert_just_after_a_turn_begins_waits_out_its_minimum_whether_its_game_won_again_or_another_did(
    profile: PanelProfile, renewed: bool
) -> None:
    others = () if renewed else (THREE,)
    run = _board(_live(ONE), *map(_live, others), described=_even(ONE, TWO, *others), profile=profile)
    alert = _alert(TWO, released=12.05)
    _offer(run, alert, released=12.05)
    run.publish()
    run.run(0, 40)
    on, since = (ONE, 0.0) if renewed else (THREE, 12.0)  # the card whose turn began at 12, and its first frame
    assert [(up.at, up.key) for up in run.ups[-3:]] == [
        (since, _key(_live(on))),
        (20.0, _key(alert)),
        (32.0, _key(_live(on))),
    ]
    assert run.promotions() == [(20.0, _key(alert))]  # the turn begun at 12 has had its 8 s


def test_a_renewal_decided_late_is_protected_from_its_decision_and_still_ends_where_its_card_s_turns_fall() -> None:
    run = _board(_live(ONE), described=_even(ONE))
    run.publish()
    run.step(0)
    run.step(14)  # the board is next cued 2 s after the turn's end, as a stalled frame loop would
    assert run.board.next_deadline(at(14)) == MonotonicTime(22)  # its minimum, from the decision
    run.step(22)
    assert run.board.next_deadline(at(22)) == MonotonicTime(24)  # its card's turns fall every 12 s from 0


def test_a_renewal_decided_late_is_credited_from_where_the_last_turn_s_credit_stopped() -> None:
    run = _board(_live(ONE), _live(TWO), described=(facts(ONE, 1.0), facts(TWO, 0.0)))  # 2.5:1, ONE wins at 36
    run.publish()
    run.run(0, 35)
    run.run(38, 50)  # the turn's end at 36 is decided at 38
    renewals = [(note.at.monotonic.seconds, round(note.debt, 2)) for note in run.of(BaseTurnNote) if note.continues]
    assert renewals == [(38.0, 1.71), (48.0, -1.71)]  # 12 s of ONE's at 48, not the 10 from its decision


# --- A line on a card that's up ----------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", PROFILES)
def test_a_line_that_starts_on_a_card_already_up_keeps_it_up_for_its_runway_before_an_alert_cuts_in(
    profile: PanelProfile,
) -> None:
    run = _board(_live(ONE), described=_even(ONE, TWO), profile=profile)
    run.publish_at(7.9, lambda: run.stage(_live(ONE, _SEVEN, _TD, available=7.9), when=7.9))  # 4.1 s of the turn left
    alert = _alert(TWO, released=8.0)
    _offer(run, alert, released=8.0)
    run.publish()
    run.run(0, 30)
    assert [line for _, line, _ in _lines(run, ONE, 7.9, 12)] == ["TOUCHDOWN AAA"] * 2  # its first frame, and 11.9
    [(promoted, key)] = run.promotions()
    assert (promoted, key) == (pytest.approx(11.9), _key(alert))  # not at 8, a frame after the line went up


def test_a_line_held_back_for_want_of_runway_starts_at_its_game_s_renewal_with_the_renewal_s_minimum() -> None:
    run = _board(_live(ONE, _SEVEN, _TD), described=_even(ONE, TWO))
    run.publish_at(9, lambda: run.stage(_live(ONE, _TEN, _FG, available=9), when=9))  # 3 s left: it waits for 12
    alert = _alert(TWO, released=12.05)
    _offer(run, alert, released=12.05)
    run.publish()
    run.run(0, 40)
    assert [(when, line) for when, line, _ in _lines(run, ONE, 9, 20)] == [
        (9, "TOUCHDOWN AAA"),
        (12, "FIELD GOAL BBB"),
        (12.05, "FIELD GOAL BBB"),
    ]
    assert run.promotions() == [(20.0, _key(alert))]  # the field goal's line stays up its turn's minimum


@pytest.mark.parametrize(
    ("newer", "beside"),
    [
        pytest.param(_live(ONE, _TEN, _FG, available=9), "TOUCHDOWN AAA", id="a-second-score"),
        pytest.param(_live(ONE, _TAKEN, _RUN, available=9), None, id="its-points-taken-back"),
    ],
)
def test_without_the_runway_the_line_up_stays_beside_a_newer_field_only_while_that_field_keeps_its_score(
    newer: ScoreboardCard[Any], beside: str | None
) -> None:
    run = _board(_live(ONE, _SEVEN, _TD), described=_even(ONE))
    run.publish_at(9, lambda: run.stage(newer, when=9))  # 3 s of the turn left: the newer play waits for 12
    run.publish()
    run.run(0, 13)
    payload = newer.payload
    assert isinstance(payload, LiveFootballCardPayload) and payload.last_play is not None
    score = f"{payload.state.away_score}-{payload.state.home_score}"
    assert _lines(run, ONE, 9, 13) == [(9, beside, score), (12, payload.last_play.headline, score)]


# --- The ladder at a turn's end -----------------------------------------------------------------------------------


def test_at_a_turn_s_end_an_overdue_rescue_goes_before_a_waiting_promotion() -> None:
    rules = DirectorPolicy(
        name=V4.policy, allocation=AllocationPolicy(rescue_turns=0.3, debt_limit=timedelta(seconds=1))
    )
    described = (facts(ONE, 1.0), facts(TWO, 0.0), facts(THREE, 0.4))
    alone = _board(_live(ONE), _live(TWO), described=described, rules=rules)
    alone.publish()
    alone.run(0, 40)
    rescued = [
        (note.at.monotonic.seconds, note.contest) for note in alone.of(BaseTurnNote) if note.reason is BaseReason.RESCUE
    ]
    assert rescued[0] == (24.0, TWO.id)  # with no alert, TWO is rescued at 24

    run = _board(_live(ONE), _live(TWO), described=described, rules=rules)
    alert = _alert(THREE, released=24)
    _offer(run, alert, released=24)
    run.publish()
    run.run(0, 50)
    rescues = [
        (note.at.monotonic.seconds, note.contest) for note in run.of(BaseTurnNote) if note.reason is BaseReason.RESCUE
    ]
    assert rescues == [(24.0, TWO.id)]
    assert run.promotions() == [(32.0, _key(alert))]  # then the promotion, once the rescue has had its minimum


def test_a_final_taking_its_live_card_s_place_at_the_turn_s_end_leaves_the_turn_counted_in_full() -> None:
    rules = DirectorPolicy(
        name=V4.policy, allocation=AllocationPolicy(rescue_turns=0.3, debt_limit=timedelta(seconds=1))
    )
    described = (facts(ONE, 1.0), facts(TWO, 0.0), facts(THREE, 0.0))
    run = _board(_live(ONE), _live(TWO), _live(THREE), described=described, rules=rules)

    def ending() -> None:  # as ONE's turn renewed at 12 ends, its final takes its live card's place, and THREE goes
        run.queue.remove(_key(_live(ONE)))
        run.queue.remove(_key(_live(THREE)))
        run.stage(dataclasses.replace(_final(ONE, ended=23), replaces=_live(ONE).dedupe_key), when=24)
        del run.facts[THREE.id]

    run.publish_at(24, ending)
    run.publish()
    run.run(0, 24)
    run.run(25, 30)  # the board's next cue
    rescues = [(note.at.monotonic.seconds, note.contest) for note in run.of(BaseTurnNote) if note.rescue is not None]
    # ONE's turns 0-12 and 12-24 are TWO's two misses, the second counted though the pool changed as it ended: TWO
    # is rescued now, not after another turn of ONE's.
    assert rescues == [(25.0, TWO.id)]


# --- A display's loss heard late ----------------------------------------------------------------------------------


def test_a_loss_heard_after_a_turn_was_credited_takes_back_the_time_past_the_display_s_last_word() -> None:
    run = _board(_live(ONE), _live(TWO), described=_even(ONE, TWO))
    run.publish()
    run.run(0, 24)  # ONE 0-12 and TWO 12-24, each credited in full; ONE up again at 24
    run.board.interrupted(_loss(22, 26))  # the display's last word was at 22
    run.step(26)
    [*_, last] = run.of(BaseTurnNote)
    # TWO's turn counts 10 s, not 12: TWO is owed a second and goes up, where the tie would have gone to ONE.
    assert (last.at.monotonic.seconds, last.contest, last.debt) == (26.0, TWO.id, pytest.approx(1.0))
    assert run.of(ClampNote) == []


def test_a_debt_that_taking_credit_back_pushes_past_the_limit_is_held_there_and_said_so() -> None:
    rules = DirectorPolicy(name=V4.policy, allocation=AllocationPolicy(debt_limit=timedelta(seconds=1)))
    run = _board(_live(ONE), _live(TWO), described=_even(ONE, TWO), rules=rules)
    run.publish()
    run.run(0, 24)
    run.board.interrupted(_loss(18, 26))  # 6 s of TWO's turn taken back: its debt would be 2 s
    [note] = [decision for decision in run.board.decisions() if isinstance(decision, ClampNote)]
    assert note.at.monotonic.seconds == 26.0 and TWO.id in {clamp.contest for clamp in note.clamps}


@pytest.mark.parametrize("profile", PROFILES)
def test_a_loss_heard_after_a_full_recovery_was_credited_owes_the_recovery_again(profile: PanelProfile) -> None:
    finals = [_final(invented_game(f"91{index}", start=_SUNDAY), ended=-50 + 10 * index) for index in range(4)]
    run = _board(_live(ONE), *finals, described=_even(ONE), profile=profile)
    run.publish()
    run.run(0, 44)  # the four finals 0-32, then the recovery they owe, 32-44, credited in full at 44
    reserved = [note.at.monotonic.seconds for note in run.of(BaseTurnNote) if note.reason is BaseReason.RECOVERY]
    assert reserved == [32.0]
    run.board.interrupted(_loss(40, 46))  # the display went quiet at 40: the recovery ran 8 s, not 12
    run.step(46)
    reserved = [note.at.monotonic.seconds for note in run.of(BaseTurnNote) if note.reason is BaseReason.RECOVERY]
    assert reserved == [32.0, 46.0]
