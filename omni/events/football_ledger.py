"""A game's plays so far, and what a board reads off them: the strip's events, players' lines, timeouts.

The feed publishes a play, then corrects it, sometimes minutes later and sometimes more than once. The
ledger keeps each play's newest revision and recomputes everything from those, so a correction flows
into every total. A correction that changes what happened (a review's ruling, the try after a touchdown)
is announced as an event of its own; the rest (a spot, a drive's result) are absorbed quietly. A play
first seen after a later one has already been announced is late: the field has moved past it, so it is
absorbed for the totals but held back from the strip (`held_back`).

Players' lines come from the play text, each player on the side his part in the play puts him (a passer and a
ball carrier with the ball, a tackler and an interceptor against it). Timeouts come from the text too, as the live
feed carries no counts: a club's timeout reads "Timeout #2 by PIT", and a lost challenge "(Timeout #1.)". So does where
a kick left the ball (`after_kick`), as the live feed's rows carry no spot for after the play.

What a board shows of the game's numbers (`box`) is counted from the plays as well: the line score, each team's totals,
each side's passer, and the players in the latest plays. A play with a clear winner and loser (an interception, a lost
fumble, a sack, a touchdown pass) carries its two players' lines as of that play in its summary (`PlayMatchup`), when
its words name both.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

from omni.core.enum import HomeAway
from omni.domain.basketball import BySide
from omni.domain.football import (
    CHALLENGES_PER_GAME,
    FootballGameState,
    PlaySummary,
    PlayTone,
    TeamChallenges,
    TeamTimeouts,
    other_side,
)
from omni.domain.football_basis import KickoffReason
from omni.domain.football_box import (
    FootballBox,
    MatchupLine,
    PlayerGameLine,
    PlayMatchup,
    PlayRole,
    TeamGameStats,
)
from omni.domain.teams import Team
from omni.events.football import (
    _NAME,
    FieldGoalResult,
    FieldSpot,
    FootballEvent,
    FootballEventKind,
    FootballPlay,
    FootballPlayType,
    KickResult,
    ReviewVerdict,
    conversion_headline,
    review_headline,
    summarize_play,
)
from omni.events.football_clubs import club_code

__all__ = ["KickoffCall", "NextSnap", "PendingTry", "PlayLedger", "PlayerLine"]

_TIMEOUTS_PER_HALF = 3
_TIMEOUTS_IN_OVERTIME = 2
_REGULATION_PERIODS = 4

_PASS = re.compile(rf"^(?P<passer>{_NAME}) pass (?!incomplete)(?:[a-z ]+ )?to (?P<catcher>{_NAME})")
_INCOMPLETE = re.compile(rf"^(?P<passer>{_NAME}) pass incomplete")
_INTERCEPTED = re.compile(rf"^(?P<passer>{_NAME}) pass .*?INTERCEPTED by (?P<defender>{_NAME})")
_SACK = re.compile(rf"^(?P<passer>{_NAME}) sacked .*?\((?P<by>[^)]*)\)")
_RUN = re.compile(rf"^(?P<runner>{_NAME}) (?!pass|sacked|kicks|punts|extra point|\d+ yard field goal)")
_RETURN = re.compile(rf"(?:kicks|punts) .*?\. (?P<returner>{_NAME}) to [A-Z]{{2,3}} -?\d+ for (?P<yards>-?\d+|no gain)")
_FUMBLE = re.compile(rf"(?P<player>{_NAME}) FUMBLES")
_TACKLERS = re.compile(r"\((?P<names>[^()]*)\)\.?\s*$")
_NAMES = re.compile(_NAME)
_RECOVERY = re.compile(rf"(?:RECOVERED|recovered) by (?P<club>[A-Z]{{2,3}})-(?P<player>{_NAME})")
_RECENT_PLAYS = 5  # how far back a box looks for the players in the latest plays
# The rows whose ball is lost to the other side on the snap: the offense's turnover, however its flags are set.
_GIVEAWAYS = frozenset(
    {
        FootballPlayType.PASS_INTERCEPTION_RETURN,
        FootballPlayType.INTERCEPTION_RETURN_TOUCHDOWN,
        FootballPlayType.FUMBLE_RECOVERY_OPPONENT,
        FootballPlayType.FUMBLE_RETURN_TOUCHDOWN,
    }
)
_SNAPS = frozenset(
    {
        FootballPlayType.PASS_RECEPTION,
        FootballPlayType.PASS_INCOMPLETION,
        FootballPlayType.PASS_INTERCEPTION_RETURN,
        FootballPlayType.PASSING_TOUCHDOWN,
        FootballPlayType.INTERCEPTION_RETURN_TOUCHDOWN,
        FootballPlayType.RUSH,
        FootballPlayType.RUSHING_TOUCHDOWN,
        FootballPlayType.SACK,
        FootballPlayType.FUMBLE_RECOVERY_OWN,
        FootballPlayType.FUMBLE_RECOVERY_OPPONENT,
        FootballPlayType.FUMBLE_RETURN_TOUCHDOWN,
        FootballPlayType.SAFETY,
        FootballPlayType.PENALTY,
        FootballPlayType.OTHER,
    }
)
_KICKOFFS = frozenset({FootballPlayType.KICKOFF, FootballPlayType.KICKOFF_RETURN_TOUCHDOWN})
KICKOFF_YARDS = 35  # a kickoff goes from the kicking team's 35
SAFETY_KICK_YARDS = 20  # the free kick after a safety goes from the kicking team's 20
# Where the dynamic kickoff's rules put the ball for the receiving team, on its own side: a touchback (since 2025) at
# its 35 when the kick reached the end zone, and at its 20 when it came down short and then went in; a kick out of
# bounds at its 40. A safety's free kick isn't held to be under them.
KICKOFF_TOUCHBACK = 35
KICKOFF_SHORT_TOUCHBACK = 20
KICKOFF_OUT_OF_BOUNDS = 40
_FIRST_DOWN = 10  # yards to gain on a first down, short of goal to go
_FIELD = 100
# A penalty's enforcement: who was flagged (a player of the club, or the club itself), how far, and where ("at CIN
# 35", "between downs", "on the kickoff").
_ENFORCED = re.compile(
    r"PENALTY on (?P<team>[A-Z]{2,3})(?:-[^,]*)?, (?P<foul>[^,]+), (?P<yards>\d+) yards?, enforced (?P<where>.*?)"
    r"(?: - No Play|\.(?:\s|$)|$)"
)
_KICKED_OUT = re.compile(r"\bkick\w* out of bounds\b", re.IGNORECASE)  # a foul named for a kick out of bounds
_AT_SPOT = re.compile(r"\bat (?P<side>[A-Z]{2,3}) (?P<line>\d{1,2})\b")
_STOPPAGES = frozenset(
    {
        FootballPlayType.TIMEOUT,
        FootballPlayType.OFFICIAL_TIMEOUT,
        FootballPlayType.TWO_MINUTE_WARNING,
        FootballPlayType.END_PERIOD,
        FootballPlayType.END_OF_HALF,
        FootballPlayType.END_OF_GAME,
        FootballPlayType.COIN_TOSS,
    }
)
_PERIOD_ENDS = frozenset({FootballPlayType.END_PERIOD, FootballPlayType.END_OF_HALF, FootballPlayType.END_OF_GAME})
# Scores by the team without the ball, whose rows still name the other team as having it.
_DEFENSIVE_SCORES = frozenset(
    {
        FootballPlayType.INTERCEPTION_RETURN_TOUCHDOWN,
        FootballPlayType.FUMBLE_RETURN_TOUCHDOWN,
        FootballPlayType.PUNT_RETURN_TOUCHDOWN,
        FootballPlayType.BLOCKED_PUNT,
        FootballPlayType.BLOCKED_FIELD_GOAL,
    }
)
_KICKS = frozenset(
    {
        FootballPlayType.KICKOFF,
        FootballPlayType.KICKOFF_RETURN_TOUCHDOWN,
        FootballPlayType.PUNT,
        FootballPlayType.PUNT_RETURN_TOUCHDOWN,
    }
)


@dataclass(frozen=True, slots=True)
class KickoffCall:
    """A kickoff the plays say is next: the kicking side and its own yard line (either None when unknown), and why
    the plays say so."""

    kicker: HomeAway | None
    own_line: int | None
    reason: KickoffReason


@dataclass(frozen=True, slots=True)
class NextSnap:
    """The snap a kick leaves next: the side with the ball, 1st and 10 (goal to go from the 10 in), from
    ``yards_to_goal`` when the play places the ball, and None when it doesn't."""

    side: HomeAway
    yards_to_goal: int | None

    @property
    def distance(self) -> int:
        """The yards to gain: 10, or the goal line inside the 10; 10 when the spot isn't known."""
        to_goal = self.yards_to_goal
        return min(to_goal, _FIRST_DOWN) if to_goal is not None else _FIRST_DOWN


@dataclass(frozen=True, slots=True)
class PendingTry:
    """A touchdown whose try is next: the side that scored it, and its play's number."""

    side: HomeAway
    play: int


@dataclass(slots=True)
class PlayerLine:
    """One player's game so far."""

    name: str
    completions: int = 0
    attempts: int = 0
    passing_yards: int = 0
    passing_touchdowns: int = 0
    interceptions_thrown: int = 0
    carries: int = 0
    rushing_yards: int = 0
    receptions: int = 0
    receiving_yards: int = 0
    returns: int = 0
    return_yards: int = 0
    touchdowns: int = 0  # scored with the ball: rushing, receiving, returns
    fumbles: int = 0
    tackles: int = 0
    sacks: float = 0.0
    interceptions: int = 0
    times_sacked: int = 0
    recoveries: int = 0  # fumbles recovered, either side's

    @property
    def all_purpose_yards(self) -> int:
        return self.rushing_yards + self.receiving_yards + self.return_yards

    def describe(self) -> str:
        """The line a board shows, leading with what the player mostly did."""
        parts: list[str] = []
        if self.attempts:
            parts.append(f"{self.completions}/{self.attempts} {self.passing_yards} YDS")
            parts += _counts((self.passing_touchdowns, "TD"), (self.interceptions_thrown, "INT"))
            if self.carries:
                parts.append(f"{self.rushing_yards} RUSH")
        elif self.carries or self.receptions or self.returns:
            parts.append(f"{self.all_purpose_yards} YDS")
            parts += _counts((self.touchdowns, "TD"), (self.receptions, "REC"), (self.carries, "CAR"))
        if self.tackles or self.sacks or self.interceptions:
            sacks = f"{self.sacks:g} SCK" if self.sacks else ""
            parts += _counts((self.tackles, "TKL")) + ([sacks] if sacks else []) + _counts((self.interceptions, "INT"))
        parts += _counts((self.fumbles, "FUM"))
        return " ".join([self.name, *parts])


def _counts(*pairs: tuple[int, str]) -> list[str]:
    return [f"{count} {label}" for count, label in pairs if count]


@dataclass(slots=True)
class _Totals:
    lines: dict[str, PlayerLine] = field(default_factory=dict)
    sides: dict[str, HomeAway] = field(default_factory=dict)  # the side a player's first part in a play put him on

    def __getitem__(self, name: str) -> PlayerLine:
        return self.lines.setdefault(name, PlayerLine(name))

    def on(self, side: HomeAway | None, *names: str) -> None:
        """Put ``names`` on ``side``, if it's known and they aren't on one already."""
        if side is not None:
            for name in names:
                self.sides.setdefault(name, side)

    def game_line(self, name: str, side: HomeAway | None = None) -> PlayerGameLine | None:
        """``name``'s line on ``side`` (by default the side the plays put him on); None for a player the plays haven't
        named, or whose side they don't tell."""
        line = self.lines.get(name)
        side = side if side is not None else self.sides.get(name)
        if line is None or side is None:
            return None
        return PlayerGameLine(
            name=line.name,
            side=side,
            completions=line.completions,
            attempts=line.attempts,
            passing_yards=line.passing_yards,
            passing_touchdowns=line.passing_touchdowns,
            interceptions_thrown=line.interceptions_thrown,
            times_sacked=line.times_sacked,
            carries=line.carries,
            rushing_yards=line.rushing_yards,
            receptions=line.receptions,
            receiving_yards=line.receiving_yards,
            returns=line.returns,
            return_yards=line.return_yards,
            touchdowns=line.touchdowns,
            fumbles=line.fumbles,
            tackles=line.tackles,
            sacks=line.sacks,
            interceptions=line.interceptions,
            recoveries=line.recoveries,
        )


class PlayLedger:
    """One game's plays, newest revision each, and what follows from them."""

    def __init__(self, away: Team, home: Team) -> None:
        self._sides = {away.abbreviation: HomeAway.AWAY, home.abbreviation: HomeAway.HOME}
        # How play text names each club in a challenge: its city, its nickname, or both.
        self._names: dict[str, str] = {}
        for team in (away, home):
            city = team.display_name.removesuffix(team.short_name).strip()
            for name in (city, team.short_name, team.display_name, team.abbreviation):
                self._names[name] = team.abbreviation
        self._plays: dict[int, FootballPlay] = {}
        self._totals = _Totals()
        self.held_back: tuple[FootballEvent, ...] = ()  # the last batch's late plays, absorbed but not announced
        self._late: set[int] = set()  # every play held back as late, and so never shown

    def absorb(self, plays: Iterable[FootballPlay], *, announce: bool = True) -> list[FootballEvent]:
        """Take in a batch of new and corrected plays; the events it brings, in the order they happened.

        With ``announce`` off (a board catching up on a game already under way), only the latest is
        returned, so the strip starts on the last play rather than replaying the game.
        """
        newest = self.latest  # a new play older than this is late
        arrivals: dict[int, FootballPlay] = {}  # new plays, at their latest revision in the batch
        corrected: dict[int, tuple[FootballPlay, FootballPlay]] = {}  # each play's revision before and after
        for play in plays:
            before = self._plays.get(play.number)
            if before is not None and play.revision <= before.revision:
                continue
            self._plays[play.number] = play
            if before is None or play.number in arrivals:
                arrivals[play.number] = play
            else:
                corrected[play.number] = (corrected.get(play.number, (before, play))[0], play)
        self._recount()  # before any event reads a player's line
        late = [number for number in sorted(arrivals) if number < newest]
        self._late.update(late)
        events: list[FootballEvent] = []
        held: list[FootballEvent] = []
        for number, (before, after) in corrected.items():
            # A late play's corrections stay as unseen as the play.
            (held if number in self._late else events).extend(self._correction_events(before, after))
        held += [event for number in late if (event := self._event(arrivals[number]))]
        self.held_back = tuple(held)
        events += [event for number in sorted(arrivals) if number > newest and (event := self._event(arrivals[number]))]
        return events if announce else events[-1:]

    def timeouts(self, period: int) -> TeamTimeouts:
        """Timeouts each club has left in the half (or overtime) that ``period`` is in."""
        half = _half(period)
        allowed = _TIMEOUTS_IN_OVERTIME if half > 2 else _TIMEOUTS_PER_HALF
        used = {HomeAway.AWAY: 0, HomeAway.HOME: 0}
        for play in self._plays.values():
            if _half(play.quarter) != half:
                continue
            text = play.text
            calls: list[tuple[HomeAway | None, int]] = []
            if (call := text.timeout) is not None:
                calls.append((self._sides.get(call.team), call.number))
            review = text.review
            if review is not None and review.charged_timeout is not None and review.challenger is not None:
                calls.append((self._side_named(review.challenger), review.charged_timeout))
            for side, number in calls:
                if side is not None:
                    used[side] = max(used[side], number)
        return TeamTimeouts(away=max(allowed - used[HomeAway.AWAY], 0), home=max(allowed - used[HomeAway.HOME], 0))

    def challenges(self) -> TeamChallenges:
        """Challenges each club has left; winning either of the first two earns a third."""
        made = {HomeAway.AWAY: 0, HomeAway.HOME: 0}
        won = {HomeAway.AWAY: 0, HomeAway.HOME: 0}
        for play in self._plays.values():
            review = play.text.review
            if review is None or review.challenger is None:
                continue
            side = self._side_named(review.challenger)
            if side is not None:
                made[side] += 1
                won[side] += review.verdict is ReviewVerdict.REVERSED

        def left(side: HomeAway) -> int:
            earned = CHALLENGES_PER_GAME + (won[side] > 0)
            return min(max(earned - made[side], 0), CHALLENGES_PER_GAME)

        return TeamChallenges(away=left(HomeAway.AWAY), home=left(HomeAway.HOME))

    def second_half_receiver(self) -> HomeAway | None:
        """Who gets the ball to start the second half: whoever kicked off the first.

        The toss loser chooses for the second half and takes the ball, which is the team that kicked off
        the first unless the toss winner chose to kick, a rarity this doesn't cover. A kickoff's row
        names the receiving team as the one with the ball.
        """
        kickoffs = [play for play in self._plays.values() if play.play_type in _KICKOFFS and play.quarter == 1]
        opening = min(kickoffs, key=lambda play: play.number, default=None)
        if opening is None or opening.offense not in self._sides:
            return None
        return other_side(self._sides[opening.offense])

    def next_kickoff(self, period: int) -> tuple[HomeAway | None, int | None] | None:
        """Whether a kickoff is next in ``period``: the kicking side and its own yard line, or None (`kickoff_call`)."""
        call = self.kickoff_call(period)
        return (call.kicker, call.own_line) if call is not None else None

    def kickoff_call(self, period: int) -> KickoffCall | None:
        """Whether a kickoff is next in ``period``, by whom, from where and why; None if not.

        The kicker and the spot can be unknown (None) when the coin toss decides: before the opening kickoff, and in
        overtime. A kickoff follows a score once its try is done, and opens the second half. A later overtime period
        carries on from the one before, so it doesn't open with one.
        """
        snaps = self._snaps(period)
        if not snaps:
            if period == 1 or period == _REGULATION_PERIODS + 1:
                return KickoffCall(None, None, KickoffReason.TOSS)
            if period == 3:
                receiver = self.second_half_receiver()
                kicker = other_side(receiver) if receiver is not None else None
                return KickoffCall(kicker, KICKOFF_YARDS if kicker is not None else None, KickoffReason.HALF)
            return None
        last = snaps[-1]
        if last.play_type in _KICKOFFS and last.text.nullified:
            return KickoffCall(*self._rekick(last), KickoffReason.REKICK)
        if last.play_type is FootballPlayType.SAFETY:
            kicker = self._sides.get(last.offense or "")  # the team caught in its own end zone kicks
            if kicker is None:
                return KickoffCall(None, None, KickoffReason.SAFETY)
            return KickoffCall(kicker, self._moved_by_penalties(kicker, SAFETY_KICK_YARDS, last), KickoffReason.SAFETY)
        if last.touchdown and last.conversion is None:
            return None  # the try comes first
        if not (last.touchdown or last.field_goal is FieldGoalResult.MADE):
            if last.play_type is not FootballPlayType.FIELD_GOAL_GOOD:
                return None
        scorer = self.scorer(last)
        if scorer is None:
            return KickoffCall(None, None, KickoffReason.SCORE)
        return KickoffCall(scorer, self._moved_by_penalties(scorer, KICKOFF_YARDS, last), KickoffReason.SCORE)

    def pending_try(self, period: int) -> PendingTry | None:
        """The try ``period``'s newest snap owes: a touchdown that stands, whose try the feed hasn't written yet, by
        the side that scored it (`scorer`: a defense's or a return's touchdown is the other side's). None when the
        newest snap is anything else, or nothing says who scored.

        As `next_kickoff` does, this holds every touchdown to owe its try until the feed writes one: a try waived at
        the end of a game ends with the final."""
        snaps = self._snaps(period)
        last = snaps[-1] if snaps else None
        if last is None or not last.touchdown or last.conversion is not None or last.text.nullified:
            return None
        scorer = self.scorer(last)
        return PendingTry(scorer, last.number) if scorer is not None else None

    def touchdown_after(self, side: HomeAway, after: int) -> FootballPlay | None:
        """``side``'s first touchdown after play ``after`` that stands (`scorer`: a defense's or a return's is the other
        side's), as its row now stands: the row the try's result lands on, once the feed writes one. A row first seen
        late counts. None while the feed has none."""
        rows = [
            play
            for play in self._plays.values()
            if play.number > after and play.touchdown and not play.text.nullified and self.scorer(play) is side
        ]
        return min(rows, key=lambda play: play.number, default=None)

    def _snaps(self, period: int) -> list[FootballPlay]:
        """``period``'s plays in order, without the stoppages between them."""
        return sorted(
            (play for play in self._plays.values() if play.quarter == period and play.play_type not in _STOPPAGES),
            key=lambda play: play.number,
        )

    def after_kick(self, period: int) -> NextSnap | None:
        """The snap a kick leaves next in ``period``, once the period's newest snap is a kickoff (or a safety's free
        kick, punted or not) that stands: who has the ball, and where.

        The receiving team has it, unless the words say the kicking team recovered it (an onside kick, a muff) or the
        row says the receiver lost it. It's where the words leave it: the end of a return or a recovery, a touchback
        (`_touchback`), a kick out of bounds (the receiver's 40), and then moved by any penalty enforced on the play. A
        safety's free kick, which those rules aren't held to cover, places the ball only where its words name a spot.
        None when the kick scored (its try is next), when the period ended after it, or when nothing says who received
        it.
        """
        plays = sorted((play for play in self._plays.values() if play.quarter == period), key=lambda play: play.number)
        snaps = [play for play in plays if play.play_type not in _STOPPAGES]
        if not snaps:
            return None
        kick, text = snaps[-1], snaps[-1].text
        safety = snaps[-2] if len(snaps) > 1 and snaps[-2].play_type is FootballPlayType.SAFETY else None
        if kick.play_type not in (_KICKS if safety is not None else _KICKOFFS) or text.nullified or kick.scored:
            return None
        if any(play.play_type in _PERIOD_ENDS and play.number > kick.number for play in plays):
            return None  # the period ended on the kick
        if safety is not None:
            kicker = self._sides.get(safety.offense or "")  # the team caught in its own end zone kicks
            receiver = other_side(kicker) if kicker is not None else None
        else:
            receiver = self._sides.get(kick.offense or "")  # a kickoff's row names the receiving team
        if receiver is None:
            return None
        result = text.kick or KickResult()
        holder = self._side_coded(result.recovered_by) if result.recovered_by is not None else None
        if holder is None:
            holder = other_side(receiver) if kick.fumble_lost else receiver
        to_goal = self._kicked_to(holder, result, kickoff=safety is None)
        return NextSnap(holder, self._enforced(holder, to_goal, text.standing))

    def _kicked_to(self, holder: HomeAway, result: KickResult, *, kickoff: bool) -> int | None:
        """``holder``'s yards to the goal where the kick's words leave the ball, before any penalty; None where they
        don't place it. The rules' own spots (a touchback, out of bounds) apply to a ``kickoff`` alone."""
        rule_spot: int | None = None
        if result.touchback:
            if result.touchback_to is not None:
                return self._to_goal(holder, result.touchback_to)
            rule_spot = self._touchback(holder, result)
        elif result.ended is not None:
            return self._to_goal(holder, result.ended)
        elif result.recovered_by is not None and result.landed is not None:
            return self._to_goal(holder, result.landed)  # recovered where it came down
        elif result.out_of_bounds:
            rule_spot = KICKOFF_OUT_OF_BOUNDS
        return _FIELD - rule_spot if kickoff and rule_spot is not None else None

    def _touchback(self, holder: HomeAway, result: KickResult) -> int | None:
        """``holder``'s own yard line a kickoff's touchback puts the ball at, where the words don't name it: its 35 for
        a kick that reached the end zone ("to end zone", its 0 or deeper), its 20 for one that came down short of it
        and went in after. None when they don't say where the kick came down, which tells the two apart."""
        if result.end_zone:
            return KICKOFF_TOUCHBACK
        landed = result.landed
        side = self._side_coded(landed.club) if landed is not None else None
        if landed is None or side is None:
            return None
        in_end_zone = side is holder and landed.line <= 0  # the kicking team's side of the field is short of it
        return KICKOFF_TOUCHBACK if in_end_zone else KICKOFF_SHORT_TOUCHBACK

    def _enforced(self, holder: HomeAway, to_goal: int | None, words: str) -> int | None:
        """``holder``'s yards to goal, moved by each penalty enforced on the play: from the spot it names, or from the
        ball's own spot (between downs), back for ``holder``'s foul and up for the other side's. One enforced on the
        next kickoff isn't this snap's, and a kick out of bounds has its rule's spot already, however a flag words
        it."""
        for found in _ENFORCED.finditer(words):
            where = found["where"]
            if "kickoff" in where.lower() or _KICKED_OUT.search(found["foul"]):
                continue
            at = _AT_SPOT.search(where)
            if at is not None:
                to_goal = self._to_goal(holder, FieldSpot(club_code(at["side"]), int(at["line"])))
            if to_goal is not None:
                yards = int(found["yards"])
                moved = to_goal + yards if self._side_coded(found["team"]) is holder else to_goal - yards
                to_goal = min(max(moved, 1), _FIELD - 1)
        return to_goal

    def _to_goal(self, holder: HomeAway, spot: FieldSpot) -> int | None:
        """``holder``'s yards to the goal it attacks, from a yard line the words name; None for a club neither side
        is, or a line in an end zone."""
        side = self._side_coded(spot.club)
        if side is None:
            return None
        to_goal = _FIELD - spot.line if side is holder else spot.line
        return to_goal if 0 < to_goal < _FIELD else None

    def _rekick(self, kickoff: FootballPlay) -> tuple[HomeAway | None, int | None]:
        """A kickoff a penalty wiped out is kicked again, from where the penalty moves it."""
        receiver = self._sides.get(kickoff.offense or "")  # a kickoff's row names the receiving team
        if receiver is None:
            return None, None
        kicker = other_side(receiver)
        penalty = _ENFORCED.search(kickoff.description)
        spot = _AT_SPOT.search(penalty["where"]) if penalty is not None else None
        if penalty is None or spot is None:
            return kicker, None  # moved by a penalty this can't place: the spot is unknown, not the 35
        line = int(spot["line"])
        own = line if self._side_coded(spot["side"]) is kicker else _FIELD - line
        return kicker, _moved(own, int(penalty["yards"]), against_kicker=self._side_coded(penalty["team"]) is kicker)

    def _moved_by_penalties(self, kicker: HomeAway, own: int, play: FootballPlay) -> int:
        """``own`` yard line, moved by any penalty on ``play`` that's enforced on the kickoff."""
        for found in _ENFORCED.finditer(play.description):
            if "kickoff" in found["where"].lower():
                flagged = self._side_coded(found["team"]) is kicker
                own = _moved(own, int(found["yards"]), against_kicker=flagged)
        return own

    @property
    def ended(self) -> bool:
        """Whether the feed has written the game's end."""
        return any(play.play_type is FootballPlayType.END_OF_GAME for play in self._plays.values())

    @property
    def latest(self) -> int:
        """The newest play's number, or -1 before any; a newer play means the feed has moved on."""
        return max(self._plays, default=-1)

    def clock_after(self, number: int, period: int) -> int | None:
        """The game clock as the newest of ``period``'s rows after play ``number`` reads it (`PlayText.clock_seconds`):
        a stoppage the feed wrote after that play, or a snap; None when no row after it reads one."""
        after = (play for play in self._plays.values() if play.number > number and play.quarter == period)
        for play in sorted(after, key=lambda play: play.number, reverse=True):
            reading = play.text.clock_seconds
            if reading is not None:
                return reading
        return None

    def try_pending(self, side: HomeAway) -> bool:
        """Whether ``side``'s latest shown touchdown is still waiting on its try."""
        touchdowns = [
            play
            for play in self._plays.values()
            if play.touchdown and play.number not in self._late and self.scorer(play) is side
        ]
        last = max(touchdowns, key=lambda play: play.number, default=None)
        return last is not None and last.conversion is None

    def points(self, side: HomeAway, *, shown: bool = False) -> int:
        """The points ``side``'s plays account for: touchdowns, tries, field goals, safeties.

        With ``shown``, only plays the strip could show count, not ones held back as late.
        """
        total = 0
        for play in self._plays.values():
            if play.text.nullified or self.scorer(play) is not side or (shown and play.number in self._late):
                continue
            total += _points(play)
        return total

    def overtime_won(self, touchdown: PendingTry) -> bool:
        """Whether an overtime ``touchdown`` ended the game under the rules where each team gets the ball: it did once
        the side that didn't score has had the ball in overtime and the scorer now leads.

        So a touchdown on the opening possession leaves a try, unless the defense scored it, and so does one on the
        second possession that only ties or trails. A row names the team with the ball (a kickoff's, the receiver), so
        the other side has had it once any overtime snap's row names it. Overtime starts level, so the lead is its own
        points. False when an overtime score's side can't be told: a try shown in error gives way to the final.
        """
        plays = [
            play
            for play in self._plays.values()
            if play.quarter > _REGULATION_PERIODS and play.number <= touchdown.play and play.play_type not in _STOPPAGES
        ]
        opponent = other_side(touchdown.side)
        if not any(self._sides.get(play.offense or "") is opponent for play in plays):
            return False  # the other side's possession is still to come
        lead = 0
        for play in plays:
            scored = 0 if play.text.nullified else _points(play)
            if not scored:
                continue
            side = self.scorer(play)
            if side is None:
                return False
            lead += scored if side is touchdown.side else -scored
        return lead > 0

    def scorer(self, play: FootballPlay) -> HomeAway | None:
        """The side a play put points on the board for, or None if it scored none (or can't be told).

        A row names the team with the ball, so a score by the other team (a pick six, a punt return, a
        safety) belongs to the side it doesn't name.
        """
        offense = self._sides.get(play.offense or "")
        if offense is None:
            return None
        defensive = play.play_type in _DEFENSIVE_SCORES or play.interception or play.fumble_lost
        if play.play_type is FootballPlayType.SAFETY:
            return other_side(offense)
        if play.touchdown:
            return other_side(offense) if defensive else offense
        made = play.field_goal is FieldGoalResult.MADE or play.play_type is FootballPlayType.FIELD_GOAL_GOOD
        converted = play.conversion is not None and play.conversion.scored
        return offense if made or converted else None

    def line(self, name: str) -> PlayerLine | None:
        return self._totals.lines.get(name)

    def _event(self, play: FootballPlay) -> FootballEvent | None:
        summarized = summarize_play(play, teams=self._names)
        if summarized is None:
            return None
        kind, summary = summarized
        players = self._players_line(play) if kind is FootballEventKind.PLAY else None
        if kind is FootballEventKind.PLAY and (matchup := self._matchup(play)) is not None:
            summary = replace(summary, matchup=matchup)
        return FootballEvent(
            key=f"{play.number}:{kind.value}",
            kind=kind,
            summary=summary,
            players_line=players,
            play=play.number,
            scored_or_turned_over=play.scored_or_turned_over,
            scored=play.scored,
            changes_hands=play.changes_hands,
        )

    def _correction_events(self, before: FootballPlay, after: FootballPlay) -> list[FootballEvent]:
        events: list[FootballEvent] = []
        ruled, text = before.text.review, after.text
        if ruled is None and (review := text.review) is not None:
            summary = PlaySummary(
                tone=PlayTone.ALERT, headline=review_headline(review, self._names), detail=text.standing
            )
            events.append(
                FootballEvent(
                    key=f"{after.number}:review",
                    kind=FootballEventKind.REVIEW,
                    summary=summary,
                    players_line=self._players_line(after),
                    play=after.number,
                    scored_or_turned_over=after.scored_or_turned_over,  # the play as the ruling leaves it
                    scored=after.scored,
                    changes_hands=after.changes_hands,
                )
            )
        if before.conversion is None and after.conversion is not None:
            result = after.conversion
            tone = PlayTone.SCORE if result.scored else PlayTone.STANDARD
            summary = PlaySummary(tone=tone, headline=conversion_headline(after), detail=text.conversion)
            events.append(
                FootballEvent(
                    key=f"{after.number}:conversion",
                    kind=FootballEventKind.CONVERSION,
                    summary=summary,
                    play=after.number,
                )
            )
        return events

    def _players_line(self, play: FootballPlay) -> str | None:
        """The named players' lines, each one with something to say (a passer sacked before he has thrown has none)."""
        lines = [line for name in _named(play) if (line := self._totals.lines.get(name)) is not None]
        return " | ".join(words for line in lines if (words := line.describe()) != line.name) or None

    def _side_coded(self, code: str) -> HomeAway | None:
        """The side a club code in play text names ("BLT" names Baltimore's), if either."""
        return self._sides.get(club_code(code))

    def _side_named(self, name: str) -> HomeAway | None:
        abbreviation = self._names.get(name) or next((a for n, a in self._names.items() if n and n in name), None)
        return self._sides.get(abbreviation) if abbreviation is not None else None

    def _recount(self) -> None:
        self._totals = self._through(self.latest)

    def _through(self, number: int) -> _Totals:
        """The players' totals as of play ``number``: every play up to it, and none after."""
        totals = _Totals()
        for play in self._plays.values():
            if play.number <= number:
                _credit(play, totals, self._sides.get(play.offense or ""), self._side_coded)
        return totals

    # --- the game's numbers ---------------------------------------------------------------------------------------

    def box(self, state: FootballGameState, *, complete: bool) -> FootballBox | None:
        """What a board may show of the game's numbers beside ``state``, or None for nothing.

        The line score only while its totals agree with ``state``'s score, so a play still to come (or one the feed
        dropped) never shows as a wrong quarter. The rest only once the plays are read through (``complete``): a
        partial read undercounts every total."""
        line_score = self._line_score(state)
        if not complete:
            return FootballBox(line_score=line_score) if line_score is not None else None
        totals = self._totals
        passers = BySide(self._passer(totals, HomeAway.AWAY), self._passer(totals, HomeAway.HOME))
        snaps = sorted(
            (play for play in self._plays.values() if play.play_type not in _STOPPAGES), key=lambda play: play.number
        )
        return FootballBox(
            line_score=line_score,
            teams=self._team_stats(),
            passers=passers if passers.away is not None or passers.home is not None else None,
            recent=_recent(snaps, totals),
        )

    def _line_score(self, state: FootballGameState) -> BySide[tuple[int, ...]] | None:
        """Each side's points by period through ``state``'s, or None when they don't add up to its score."""
        points = {side: [0] * state.period for side in HomeAway}
        for play in self._plays.values():
            scorer = self.scorer(play)
            if play.text.nullified or scorer is None:
                continue
            if not 1 <= play.quarter <= state.period:
                return None  # a play from a period the field hasn't reached: the two don't agree
            points[scorer][play.quarter - 1] += _points(play)
        away, home = tuple(points[HomeAway.AWAY]), tuple(points[HomeAway.HOME])
        if (sum(away), sum(home)) != (state.away_score, state.home_score):
            return None
        return BySide(away, home)

    @staticmethod
    def _passer(totals: _Totals, side: HomeAway) -> PlayerGameLine | None:
        """``side``'s passer: its player with the most attempts, the more yards breaking a tie."""
        passers = [line for name, line in totals.lines.items() if line.attempts and totals.sides.get(name) is side]
        best = max(passers, key=lambda line: (line.attempts, line.passing_yards), default=None)
        return totals.game_line(best.name) if best is not None else None

    def _team_stats(self) -> BySide[TeamGameStats]:
        """Each team's totals from its own snaps (`TeamGameStats`), and the penalties enforced against it on any
        play."""
        counts = {
            side: dict.fromkeys(("passing", "rushing", "firsts", "turnovers", "flags", "flag_yards"), 0)
            for side in HomeAway
        }
        for play in self._plays.values():
            if play.play_type in _STOPPAGES:
                continue
            text = play.text
            for found in _ENFORCED.finditer(text.standing):
                flagged = self._side_coded(found["team"])
                if flagged is not None:
                    counts[flagged]["flags"] += 1
                    counts[flagged]["flag_yards"] += int(found["yards"])
            side = self._sides.get(play.offense or "")
            if side is None or play.play_type not in _SNAPS:
                continue
            tally = counts[side]
            tally["firsts"] += play.first_down
            if text.nullified:
                continue
            tally["turnovers"] += play.interception or play.fumble_lost or play.play_type in _GIVEAWAYS
            words = text.standing.split("PENALTY")[0]
            gained = play.yards_gained or 0
            if _INTERCEPTED.search(words) is not None:
                continue
            if _PASS.search(words) is not None or _SACK.search(words) is not None:
                tally["passing"] += gained  # a sack's loss comes off the passing yards
            elif _INCOMPLETE.search(words) is None and _RUN.search(words) is not None:
                tally["rushing"] += gained

        def stats(side: HomeAway) -> TeamGameStats:
            tally = counts[side]
            return TeamGameStats(
                passing_yards=tally["passing"],
                rushing_yards=tally["rushing"],
                first_downs=tally["firsts"],
                turnovers=tally["turnovers"],
                penalties=tally["flags"],
                penalty_yards=tally["flag_yards"],
            )

        return BySide(stats(HomeAway.AWAY), stats(HomeAway.HOME))

    def _matchup(self, play: FootballPlay) -> PlayMatchup | None:
        """A play's winner and loser, by their lines as of it: an interception's passer and interceptor, a lost
        fumble's fumbler and recoverer, a sack's passer and sacker (the first named), a touchdown pass's passer and
        receiver (both the scoring side's). None for any other play, one a ruling or a flag wiped out, or one whose
        words don't name both, or whose sides can't be told."""
        text = play.text
        offense = self._sides.get(play.offense or "")
        if text.nullified or text.review is not None or offense is None:
            return None
        words = text.standing.split("PENALTY")[0]
        defense = other_side(offense)
        pair: tuple[tuple[str, HomeAway, bool, PlayRole], tuple[str, HomeAway, bool, PlayRole]] | None = None
        recovered = list(_RECOVERY.finditer(words))
        fumbled = _FUMBLE.search(words)
        if (intercepted := _INTERCEPTED.search(words)) is not None:
            pair = (
                (intercepted["passer"], offense, False, PlayRole.PASSER),
                (intercepted["defender"], defense, True, PlayRole.INTERCEPTOR),
            )
        elif play.fumble_lost and fumbled is not None and recovered:
            winner = self._side_coded(recovered[-1]["club"])
            if winner is None:
                return None
            pair = (
                (fumbled["player"], other_side(winner), False, PlayRole.FUMBLER),
                (recovered[-1]["player"], winner, True, PlayRole.RECOVERER),
            )
        elif (sacked := _SACK.search(words)) is not None and (sackers := _NAMES.findall(sacked["by"])):
            pair = ((sacked["passer"], offense, False, PlayRole.SACKED), (sackers[0], defense, True, PlayRole.SACKER))
        elif play.touchdown and not play.fumble_lost and (caught := _PASS.search(words)) is not None:
            pair = (
                (caught["passer"], offense, True, PlayRole.PASSER),
                (caught["catcher"], offense, True, PlayRole.RECEIVER),
            )
        if pair is None:
            return None
        totals = self._through(play.number)
        lines = []
        for name, side, won, role in pair:
            line = totals.game_line(name, side)
            assert line is not None  # the play itself named him
            lines.append(MatchupLine(won=won, role=role, line=line))
        return PlayMatchup(first=lines[0], second=lines[1])


def _points(play: FootballPlay) -> int:
    """The points a play put up, for whichever side scored them: a touchdown and its try, a safety, a field goal."""
    total = 0
    if play.touchdown:
        total += 6
    elif play.play_type is FootballPlayType.SAFETY:
        total += 2
    elif play.field_goal is FieldGoalResult.MADE or play.play_type is FootballPlayType.FIELD_GOAL_GOOD:
        total += 3
    conversion = play.conversion
    if conversion is not None and conversion.scored:
        total += 1 if play.extra_point is not None else 2
    return total


def _moved(own: int, yards: int, *, against_kicker: bool) -> int:
    """The kicking team's own yard line after a penalty: back for its own foul, up for the other side's."""
    moved = own - yards if against_kicker else own + yards
    return min(max(moved, 1), _FIELD - 1)


def _half(period: int) -> int:
    return 1 if period <= 2 else 2 if period <= _REGULATION_PERIODS else 3


def _named(play: FootballPlay) -> list[str]:
    """The players a play's standing text names, in order, once each."""
    return list(dict.fromkeys(_NAMES.findall(play.text.standing)))


def _credit(
    play: FootballPlay, totals: _Totals, offense: HomeAway | None, coded: Callable[[str], HomeAway | None]
) -> None:
    """Add one play to the players' totals, each player on the side his part puts him (the team with the ball is
    ``offense``; ``coded`` tells the side a club code names); a play a penalty wiped out adds nothing."""
    text = play.text
    if text.nullified or play.play_type not in _SNAPS | _KICKS:
        return
    words = text.standing.split("PENALTY")[0]
    gained = play.yards_gained or 0
    scored = play.touchdown and not (play.interception or play.fumble_lost)
    defense = other_side(offense) if offense is not None else None
    tackled = False  # whether the play ended with a ball carrier brought down, whose tacklers count
    tacklers_side = defense
    if (intercepted := _INTERCEPTED.search(words)) is not None:
        totals[intercepted["passer"]].attempts += 1
        totals[intercepted["passer"]].interceptions_thrown += 1
        totals[intercepted["defender"]].interceptions += 1
        totals.on(offense, intercepted["passer"])
        totals.on(defense, intercepted["defender"])
    elif (caught := _PASS.search(words)) is not None:
        passer, catcher = totals[caught["passer"]], totals[caught["catcher"]]
        passer.attempts += 1
        passer.completions += 1
        passer.passing_yards += gained
        catcher.receptions += 1
        catcher.receiving_yards += gained
        if scored:
            passer.passing_touchdowns += 1
            catcher.touchdowns += 1
        totals.on(offense, caught["passer"], caught["catcher"])
        tackled = True
    elif (missed := _INCOMPLETE.search(words)) is not None:
        totals[missed["passer"]].attempts += 1
        totals.on(offense, missed["passer"])
    elif (sacked := _SACK.search(words)) is not None:
        totals[sacked["passer"]].times_sacked += 1
        totals.on(offense, sacked["passer"])
        by = _NAMES.findall(sacked["by"])
        for name in by:
            totals[name].sacks += 1 / len(by)
        totals.on(defense, *by)
    elif play.play_type in _KICKS:
        if (returned := _RETURN.search(words)) is not None:
            totals[returned["returner"]].returns += 1
            totals[returned["returner"]].return_yards += 0 if returned["yards"] == "no gain" else int(returned["yards"])
            totals[returned["returner"]].touchdowns += scored
            # A kickoff's row names the receiving team as the one with the ball; a punt's, the punting team.
            receiver = offense if play.play_type in _KICKOFFS else defense
            totals.on(receiver, returned["returner"])
            tacklers_side = other_side(receiver) if receiver is not None else None
            tackled = True
    elif (ran := _RUN.search(words)) is not None:
        runner = totals[ran["runner"]]
        runner.carries += 1
        runner.rushing_yards += gained
        runner.touchdowns += scored
        totals.on(offense, ran["runner"])
        tackled = True
    for fumbled in _FUMBLE.finditer(words):
        totals[fumbled["player"]].fumbles += 1
    for recovered in _RECOVERY.finditer(words):
        totals[recovered["player"]].recoveries += 1
        totals.on(coded(recovered["club"]), recovered["player"])
    if tackled and (tacklers := _TACKLERS.search(words.strip())) is not None:
        names = _NAMES.findall(tacklers["names"])
        for name in names:
            totals[name].tackles += 1
        totals.on(tacklers_side, *names)


def _recent(plays: list[FootballPlay], totals: _Totals) -> tuple[PlayerGameLine, ...]:
    """The players in the latest plays (`_RECENT_PLAYS`), as a box shows them: the latest of each side, away first;
    or, where only one side has any, its two latest."""
    seen: list[PlayerGameLine] = []
    for play in plays[-_RECENT_PLAYS:][::-1]:
        for name in _featured(play):
            line = totals.game_line(name)
            if line is not None and all(each.name != name for each in seen):
                seen.append(line)
    away = next((line for line in seen if line.side is HomeAway.AWAY), None)
    home = next((line for line in seen if line.side is HomeAway.HOME), None)
    if away is not None and home is not None:
        return away, home
    return tuple(seen[:2])


def _featured(play: FootballPlay) -> list[str]:
    """The players a play features, the one who made it first: the receiver, the runner, the returner, the
    interceptor, the sacker, then the passer; and whoever recovered a fumble."""
    text = play.text
    if text.nullified or play.play_type not in _SNAPS | _KICKS:
        return []
    words = text.standing.split("PENALTY")[0]
    names: list[str] = []
    if (intercepted := _INTERCEPTED.search(words)) is not None:
        names += [intercepted["defender"], intercepted["passer"]]
    elif (caught := _PASS.search(words)) is not None:
        names += [caught["catcher"], caught["passer"]]
    elif (missed := _INCOMPLETE.search(words)) is not None:
        names.append(missed["passer"])
    elif (sacked := _SACK.search(words)) is not None:
        names += [*_NAMES.findall(sacked["by"]), sacked["passer"]]
    elif play.play_type in _KICKS:
        if (returned := _RETURN.search(words)) is not None:
            names.append(returned["returner"])
    elif (ran := _RUN.search(words)) is not None:
        names.append(ran["runner"])
    return names + [recovered["player"] for recovered in _RECOVERY.finditer(words)]
