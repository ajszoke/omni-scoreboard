"""Football plays, and the events a board shows for them.

A `FootballPlay` is one row of a game's play-by-play, typed. Its words are the league's own play text,
whose grammar is regular enough to read who did what ("J.Burrow pass short right to J.Chase to PIT 26 for
4 yards (J.Dean)") and where a kick left the ball; `PlayText` reads it. A review rewrites a play's text in
place, appending the ruling and then the play as it now stands, so everything here reads the text after the
last ruling. The text names a few clubs by play-by-play codes ("BLT" for Baltimore): `PlayText` reads and
shows them as the board's abbreviations.

A `FootballEvent` is what a board's play strip shows: a play, a timeout, a review's result, a conversion
or an injury, already put into a headline, a description, and the involved players' lines for the game.
A score, a turnover or a ruling is *major*: still worth showing when the strip has fallen behind the field.
A play that scored or turned the ball over, or points no play accounts for, is also *must-show*: the shared
board's line for its game holds it until it has been shown once (`omni.app.nfl_pipeline`). So is a ruling that
leaves its play a score or a turnover, so the correction airs. An event says, as its play now stands, whether it
put points on the board (``scored``) and whether the ball went to the other side (``changes_hands``: a kick, a
punt or a turnover), so the line knows when the game has moved past it; a ruling says so of the play as it leaves
it, so the line knows whether the call it held still stands.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Any

from omni.core.enum import StrEnumMixin
from omni.domain.football import PlaySummary, PlayTone
from omni.events.football_clubs import canonical_play_text, club_code

__all__ = [
    "ConversionResult",
    "EntryLabel",
    "FieldGoalResult",
    "FieldSpot",
    "FootballEvent",
    "FootballEventKind",
    "FootballGameEventType",
    "FootballPlay",
    "FootballPlayType",
    "KickResult",
    "PlayText",
    "Review",
    "ReviewVerdict",
    "TimeoutCall",
    "penalty_headline",
    "summarize_play",
]


class FootballGameEventType(StrEnumMixin, str, Enum):
    GAME_SCHEDULED = "game_scheduled"
    GAME_STARTED = "game_started"
    DRIVE_START = "drive_start"
    RED_ZONE = "red_zone"
    SCORE = "score"
    TOUCHDOWN = "touchdown"
    FIELD_GOAL = "field_goal"
    TURNOVER = "turnover"
    TWO_MINUTE_WARNING = "two_minute_warning"
    GAME_FINAL = "game_final"


class _Lenient(StrEnumMixin, str, Enum):
    """A feed vocabulary that can grow: a value not listed reads as ``OTHER``."""

    @classmethod
    def _missing_(cls, value: object) -> Any:
        return cls["OTHER"]


class FootballPlayType(_Lenient):
    """A play's type, as the live feed names it."""

    PASS_RECEPTION = "pass_reception"
    PASS_INCOMPLETION = "pass_incompletion"
    PASS_INTERCEPTION_RETURN = "pass_interception_return"
    PASSING_TOUCHDOWN = "passing_touchdown"
    INTERCEPTION_RETURN_TOUCHDOWN = "interception_return_touchdown"
    RUSH = "rush"
    RUSHING_TOUCHDOWN = "rushing_touchdown"
    SACK = "sack"
    FUMBLE_RECOVERY_OWN = "fumble_recovery_own"
    FUMBLE_RECOVERY_OPPONENT = "fumble_recovery_opponent"
    FUMBLE_RETURN_TOUCHDOWN = "fumble_return_touchdown"
    SAFETY = "safety"
    KICKOFF = "kickoff"
    KICKOFF_RETURN_TOUCHDOWN = "kickoff_return_touchdown"
    PUNT = "punt"
    PUNT_RETURN_TOUCHDOWN = "punt_return_touchdown"
    BLOCKED_PUNT = "blocked_punt"
    FIELD_GOAL_GOOD = "field_goal_good"
    FIELD_GOAL_MISSED = "field_goal_missed"
    BLOCKED_FIELD_GOAL = "blocked_field_goal"
    PENALTY = "penalty"
    TIMEOUT = "timeout"
    OFFICIAL_TIMEOUT = "official_timeout"
    TWO_MINUTE_WARNING = "two_minute_warning"
    END_PERIOD = "end_period"
    END_OF_HALF = "end_of_half"
    END_OF_GAME = "end_of_game"
    COIN_TOSS = "coin_toss"
    OTHER = "other"


class FieldGoalResult(_Lenient):
    MADE = "made"
    MISSED = "missed"
    BLOCKED = "blocked"
    OTHER = "other"


class ConversionResult(_Lenient):
    """An extra point's or a two-point try's result; the feed words the two differently."""

    GOOD = "good"
    SUCCESS = "success"
    FAILED = "failed"
    FAILURE = "failure"
    BLOCKED = "blocked"
    ABORTED = "aborted"
    OTHER = "other"

    @property
    def scored(self) -> bool:
        return self in (ConversionResult.GOOD, ConversionResult.SUCCESS)


class ReviewVerdict(StrEnumMixin, str, Enum):
    REVERSED = "reversed"
    STANDS = "stands"


class FootballEventKind(StrEnumMixin, str, Enum):
    """What a strip entry is about; only plays carry players' lines."""

    PLAY = "play"
    TIMEOUT = "timeout"  # a club's timeout
    # The officials stopped play, and the feed doesn't say why: a commercial break, an injury, a
    # measurement, equipment. So its caption names the officials' timeout and nothing more.
    OFFICIAL_TIMEOUT = "official_timeout"
    REVIEW = "review"  # a challenge's or the booth's ruling, arriving after the play
    CONVERSION = "conversion"  # the try after a touchdown, arriving after the touchdown
    INJURY = "injury"
    TWO_MINUTE_WARNING = "two_minute_warning"
    SCORE = "score"  # points the scoreboard shows that no play in the feed accounts for

    @property
    def spans(self) -> bool:
        """Whether this names a stoppage that lasts until play resumes, rather than a moment."""
        return self in _SPANNING


_SPANNING = frozenset(
    {
        FootballEventKind.TIMEOUT,
        FootballEventKind.OFFICIAL_TIMEOUT,
        FootballEventKind.REVIEW,
        FootballEventKind.INJURY,
        FootballEventKind.TWO_MINUTE_WARNING,
    }
)


# A touchdown or a safety is toned as a score, or as a turnover when the defense scores it (a pick six).
_MAJOR_TONES = frozenset({PlayTone.SCORE, PlayTone.TURNOVER})
_MAJOR_KINDS = frozenset({FootballEventKind.SCORE, FootballEventKind.REVIEW})
# What a must-show can be: a play, or points no play accounts for. A ruling and a try follow a play already told.
_MUST_SHOW_KINDS = frozenset({FootballEventKind.PLAY, FootballEventKind.SCORE})


@dataclass(frozen=True, slots=True)
class EntryLabel:
    """A strip entry named by our own labels, never its words: how much it matters, its kind, and its play's number.
    It reads "routine play #57", "major score", so a log or a trace can name an entry without quoting the feed."""

    kind: FootballEventKind
    major: bool
    play: int | None = None

    def __str__(self) -> str:
        weight = "major" if self.major else "routine"
        return f"{weight} {self.kind.value}" + (f" #{self.play}" if self.play is not None else "")


@dataclass(frozen=True, slots=True, kw_only=True)
class FootballEvent:
    """One entry for the play strip: its headline and description, then the players' lines."""

    key: str  # stable across polls, so an entry is shown once
    kind: FootballEventKind
    summary: PlaySummary
    players_line: str | None = None  # the named players' game lines, shown after the description
    play: int | None = None  # the number of the play-by-play row it's about; None when no row is behind it
    written_at: datetime | None = None  # when the feed wrote that row (or the correction this entry announces)
    scored_or_turned_over: bool = False  # the play behind it did, however its summary is toned
    # Points on the board, either side's: the play behind it put them there as it now stands (a ruling's, as the ruling
    # leaves it), or no play accounts for them. A try is its own entry, and carries neither this nor the next.
    scored: bool = False
    changes_hands: bool = False  # the play behind it gave the ball to the other side: a kick, a punt or a turnover

    @property
    def major(self) -> bool:
        """A score, a turnover, or a review's ruling, by its kind, its tone, or the play behind it (a play
        first seen with a ruling on it is toned as the ruling). Everything else is routine: a play, a
        stoppage, a flag, an injury."""
        return self.kind in _MAJOR_KINDS or self.summary.tone in _MAJOR_TONES or self.scored_or_turned_over

    @property
    def must_show(self) -> bool:
        """Whether a game's line must show it once: a play that, as it now stands, scored (a touchdown, a made field
        goal, a safety, a defensive or return score) or turned the ball over (an interception, a lost fumble, or a
        missed or blocked kick, after which the ball goes over), or points the scoreboard shows that no play accounts
        for. A ruling that leaves its play one of those is too, so the correction airs; any other ruling, and a try,
        are major, but follow a play the line has told already."""
        if self.kind is FootballEventKind.REVIEW:
            return self.scored_or_turned_over
        return self.kind in _MUST_SHOW_KINDS and self.major

    @property
    def label(self) -> EntryLabel:
        """The entry by our own labels: what a log or a trace may say of it."""
        return EntryLabel(self.kind, self.major, self.play)


@dataclass(frozen=True, slots=True)
class Review:
    """A ruling on a play: who asked (None for the booth), what was ruled on, and the verdict."""

    challenger: str | None
    ruling: str
    verdict: ReviewVerdict
    charged_timeout: int | None  # a lost challenge costs a timeout; this is its number in the half


@dataclass(frozen=True, slots=True)
class TimeoutCall:
    team: str  # the club's abbreviation
    number: int  # its count in the half: #2 means two used
    clock: str | None = None  # the game clock when it was called, "1:52"

    def describe(self) -> str:
        """The call in brief: "CIN #3 at 1:52"."""
        return f"{self.team} #{self.number}" + (f" at {self.clock}" if self.clock else "")


@dataclass(frozen=True, slots=True)
class FieldSpot:
    """A yard line as play text names it: the club whose half it's in, and the line, "PIT 31". A line of 0 or less
    is in that club's end zone ("PIT -1")."""

    club: str  # the club's abbreviation
    line: int


@dataclass(frozen=True, slots=True)
class KickResult:
    """What a kick's words say became of the ball, as the play now stands, before any penalty on it.

    ``landed`` is where the kick came down or was fielded ("to PIT 4"), and ``end_zone`` says the words put that in
    the end zone without a yard line ("to end zone"); ``ended`` is the last spot the words name after that, where a
    return or a recovery left the ball ("K.Wetjen to PIT 31"). A touchback may name where it puts the ball
    (``touchback_to``). ``recovered_by`` is the club the words say last recovered it ("RECOVERED by CIN-X.Y").
    """

    landed: FieldSpot | None = None
    end_zone: bool = False
    ended: FieldSpot | None = None
    touchback: bool = False
    touchback_to: FieldSpot | None = None
    out_of_bounds: bool = False
    recovered_by: str | None = None


# The league's play text. A name is an initial or two, a dot, then the surname ("J.Burrow", "A.St. Brown").
_NAME = r"[A-Z][A-Za-z']{0,2}\.(?:St\. )?[A-Z][A-Za-z'\-]+"
_REVIEW = re.compile(
    r"(?:(?P<challenger>(?:[A-Z][A-Za-z]+ ){0,2}[A-Z][A-Za-z]+) challenged|The Replay Official reviewed)"
    r" the (?P<ruling>.+?) ruling, and the play was (?P<verdict>\w+)\."
    r"(?:[^(]*\(Timeout #(?P<charged>\d)\.\))?"
)
_TIMEOUT = re.compile(r"Timeout #(?P<number>\d) by (?P<team>[A-Z]{2,3})(?: at (?P<clock>\d{1,2}:\d{2}))?")
# A foul names the player after the club ("PENALTY on CIN-J.B, Holding,"), or only the club when it's charged to the
# club itself ("PENALTY on PIT, Delay of Game,").
_PENALTY = re.compile(r"PENALTY on (?P<team>[A-Z]{2,3})(?:-[^,]*)?, (?P<foul>[^,]+),")
# The side that fouled, leading a foul's name ("Defensive Pass Interference"): the club named says as much.
_FOUL_SIDE = re.compile(r"^(?:offensive|defensive)\s+(?=\S)", re.IGNORECASE)
# What leads a play's words without being the play: formation tags ("(Shotgun) ", "(No Huddle, Shotgun) ",
# "(14:21) ") and eligibility reports ("J.Bayer reported in as eligible. ").
_LEADING_TAGS = re.compile(rf"^(?:\s*\([^)]*\)\s*|\s*{_NAME} reported in as eligible\.\s*)+")
# The game clock among those tags, "(1:52)" or "(15:00)"; the league writes a time under a minute as "(:43)".
_CLOCK_TAG = re.compile(r"\((?P<minutes>\d{0,2}):(?P<seconds>[0-5]\d)\)")
_CONVERSION = re.compile(r"TOUCHDOWN(?: \[[^\]]*\])?\.\s*(?P<try>.+)$")  # "[Y.Black]" credits a QB hit
_NO_PLAY = "No Play"
# A kick and where it came down: "kicks 61 yards from CIN 35 to PIT 4", "kicks onside 12 yards from CIN 35 to CIN 47",
# "kicks 65 yards from NYJ 35 to end zone", "kicks 59 yards from CIN 35 to out of bounds at PIT 6", "punts 45 yards to
# PIT 20".
_KICK = re.compile(
    r"\b(?:kicks|punts)\b(?: onside)?(?: -?\d+ yards?)?(?: from [A-Z]{2,3} -?\d{1,2})?"
    r"(?: to (?P<out>out of bounds at )?"
    r"(?:(?P<club>[A-Z]{2,3}) (?P<line>-?\d{1,2})\b|(?P<end_zone>(?:the )?end zone)))?"
)
_SPOT = re.compile(r"\b(?:to|at) (?P<club>[A-Z]{2,3}) (?P<line>-?\d{1,2})\b")  # "to PIT 31", "ob at PIT 40"
_TOUCHBACK = re.compile(r"\bTouchback\b(?: to the (?P<club>[A-Z]{2,3}) (?P<line>\d{1,2})\b)?")
_RECOVERED = re.compile(r"\b(?:RECOVERED|recovered) by (?P<club>[A-Z]{2,3})\b")


def _untagged(text: str) -> str:
    return _LEADING_TAGS.sub("", text).strip()


class PlayText:
    """A play's description: as published, and as the play stands after any ruling.

    A reversed play's text goes on to describe the play as it now stands; an upheld one stands as first
    described, before the ruling. Clubs read as the board's abbreviations, wherever the text names them.
    """

    def __init__(self, raw: str) -> None:
        self.raw = canonical_play_text(raw.strip())
        self._ruling: re.Match[str] | None = None
        for self._ruling in _REVIEW.finditer(self.raw):
            pass
        standing = self.raw
        if self._ruling is not None:
            reversed_ = self._ruling["verdict"].upper() == "REVERSED"
            standing = self.raw[self._ruling.end("verdict") + 1 :] if reversed_ else self.raw[: self._ruling.start()]
        self.standing = _untagged(standing) or _untagged(self.raw)

    @property
    def nullified(self) -> bool:
        """Whether a penalty wiped the play out, so none of it counts."""
        return _NO_PLAY in self.standing

    @property
    def review(self) -> Review | None:
        found = self._ruling
        if found is None:
            return None
        verdict = ReviewVerdict.REVERSED if found["verdict"].upper() == "REVERSED" else ReviewVerdict.STANDS
        charged = int(found["charged"]) if found["charged"] else None
        challenger = club_code(found["challenger"]) if found["challenger"] else None
        return Review(challenger, found["ruling"], verdict, charged)

    @property
    def timeout(self) -> TimeoutCall | None:
        found = _TIMEOUT.search(self.raw)
        if found is None:
            return None
        clock = found["clock"]
        if clock is not None:
            minutes, seconds = clock.split(":")
            clock = f"{int(minutes)}:{seconds}"
        return TimeoutCall(club_code(found["team"]), int(found["number"]), clock)

    @property
    def clock_seconds(self) -> int | None:
        """The game clock the row reads, in seconds left in its period: the clock tag leading it ("(1:52)": at its
        snap, or at the stoppage it records), else a club's timeout's ("Timeout #2 by CIN at 01:46"); None for words
        that read none."""
        leading = _LEADING_TAGS.match(self.raw)
        tag = _CLOCK_TAG.search(leading.group()) if leading is not None else None
        if tag is not None:
            return int(tag["minutes"] or 0) * 60 + int(tag["seconds"])
        timeout = self.timeout
        if timeout is None or timeout.clock is None:
            return None
        minutes, seconds = timeout.clock.split(":")
        return int(minutes) * 60 + int(seconds)

    @property
    def penalty(self) -> tuple[str, str] | None:
        """The penalized club and the foul, if a flag was thrown."""
        found = _PENALTY.search(self.standing)
        return (club_code(found["team"]), found["foul"]) if found else None

    @property
    def conversion(self) -> str | None:
        """The try after a touchdown, in words ("E.McPherson extra point is GOOD")."""
        found = _CONVERSION.search(self.standing)
        return found["try"].split(",")[0].rstrip(".") if found else None

    @property
    def kick(self) -> KickResult | None:
        """What became of a kick, as the play now stands (`KickResult`), or None for words that tell of no kick."""
        words = self.standing.split("PENALTY")[0]  # a flag's words name its own spots
        found = _KICK.search(words)
        if found is None:
            return None
        rest = words[found.end() :]
        ended = None
        for ended in _SPOT.finditer(rest):
            pass
        touchback = _TOUCHBACK.search(rest)
        recovered = None
        for recovered in _RECOVERED.finditer(rest):
            pass
        return KickResult(
            landed=_spot(found),
            end_zone=found["end_zone"] is not None,
            ended=_spot(ended),
            touchback=touchback is not None,
            touchback_to=_spot(touchback),
            out_of_bounds=found["out"] is not None or "out of bounds" in rest,
            recovered_by=club_code(recovered["club"]) if recovered is not None else None,
        )


def _spot(found: re.Match[str] | None) -> FieldSpot | None:
    """The yard line a match names in its ``club`` and ``line`` groups, if it names one."""
    if found is None or found["club"] is None:
        return None
    return FieldSpot(club_code(found["club"]), int(found["line"]))


@dataclass(frozen=True, slots=True, kw_only=True)
class FootballPlay:
    """One play-by-play row, typed; ``revision`` grows with each correction the feed publishes."""

    number: int
    revision: int
    play_type: FootballPlayType
    quarter: int
    description: str
    offense: str | None = None  # the club with the ball, by abbreviation
    yards_gained: int | None = None
    first_down: bool = False
    touchdown: bool = False
    interception: bool = False
    fumble_lost: bool = False
    penalty: bool = False
    field_goal: FieldGoalResult | None = None
    extra_point: ConversionResult | None = None
    two_point: ConversionResult | None = None

    @property
    def text(self) -> PlayText:
        return PlayText(self.description)

    @property
    def conversion(self) -> ConversionResult | None:
        return self.extra_point if self.extra_point is not None else self.two_point

    @property
    def scored_or_turned_over(self) -> bool:
        """Whether the play, as it now stands, scored (a touchdown, a safety, a made field goal) or turned the
        ball over (an interception, a lost fumble, a missed or blocked kick), however a ruling on it is worded."""
        return self.play_type not in _MARKERS and _standing(self, self.text).tone in _MAJOR_TONES

    @property
    def scored(self) -> bool:
        """Whether the play, as it now stands, put points on the board, either side's: a touchdown (a defense's or a
        return's too), a safety, a made field goal. The try after a touchdown is its own."""
        return self.play_type not in _MARKERS and _standing(self, self.text).scored

    @property
    def changes_hands(self) -> bool:
        """Whether the play, as it now stands, gave the ball to the other side: a kickoff or a punt, or a turnover
        (an interception, a lost fumble, a missed or blocked kick)."""
        return self.play_type not in _MARKERS and _standing(self, self.text).changes_hands


class _Gain(Enum):
    """A play the strip names by its yardage: "4 YARD RUN", "RUN, NO GAIN", "7 YARD SACK"."""

    RUN = "RUN"
    PASS = "PASS"
    SACK = "SACK"

    def headline(self, gained: int | None, *, first_down: bool) -> str:
        if gained is None:
            return self.value
        if self is _Gain.SACK:
            return f"{abs(gained)} YARD SACK" if gained else self.value
        if gained > 0:
            said = f"{gained} YARD {self.value}"
        elif gained == 0:
            said = f"{self.value}, NO GAIN"
        else:
            said = f"{self.value}, {-gained} YARD LOSS"
        return said + (", 1ST DOWN" if first_down else "")


@dataclass(frozen=True, slots=True)
class _Reading:
    """How a play type reads on the strip: a fixed headline (``{team}`` fills in), or its yardage. Its tone says
    whether it scored or turned the ball over, but for a kick or a punt, which give the ball over though no turnover
    (``kicked``), and a defense's touchdown, toned as the turnover it was (``defense_scored``)."""

    tone: PlayTone
    headline: str = ""
    kind: FootballEventKind = FootballEventKind.PLAY
    gain: _Gain | None = None
    kicked: bool = False
    defense_scored: bool = False

    @property
    def scored(self) -> bool:
        return self.tone is PlayTone.SCORE or self.defense_scored

    @property
    def changes_hands(self) -> bool:
        return self.tone is PlayTone.TURNOVER or self.kicked


_STANDARD, _SCORE, _ALERT, _TURNOVER = PlayTone.STANDARD, PlayTone.SCORE, PlayTone.ALERT, PlayTone.TURNOVER
_READINGS: dict[FootballPlayType, _Reading] = {
    FootballPlayType.PASS_RECEPTION: _Reading(_STANDARD, gain=_Gain.PASS),
    FootballPlayType.PASS_INCOMPLETION: _Reading(_STANDARD, "INCOMPLETE"),
    FootballPlayType.PASS_INTERCEPTION_RETURN: _Reading(_TURNOVER, "INTERCEPTION"),
    FootballPlayType.PASSING_TOUCHDOWN: _Reading(_SCORE, "TOUCHDOWN {team}"),
    FootballPlayType.INTERCEPTION_RETURN_TOUCHDOWN: _Reading(_TURNOVER, "PICK SIX", defense_scored=True),
    FootballPlayType.RUSH: _Reading(_STANDARD, gain=_Gain.RUN),
    FootballPlayType.RUSHING_TOUCHDOWN: _Reading(_SCORE, "TOUCHDOWN {team}"),
    FootballPlayType.SACK: _Reading(_STANDARD, gain=_Gain.SACK),
    FootballPlayType.FUMBLE_RECOVERY_OWN: _Reading(_STANDARD, "FUMBLE, RECOVERED"),
    FootballPlayType.FUMBLE_RECOVERY_OPPONENT: _Reading(_TURNOVER, "FUMBLE LOST"),
    FootballPlayType.FUMBLE_RETURN_TOUCHDOWN: _Reading(_TURNOVER, "FUMBLE RETURN TD", defense_scored=True),
    FootballPlayType.SAFETY: _Reading(_SCORE, "SAFETY"),
    FootballPlayType.KICKOFF: _Reading(_STANDARD, "KICKOFF", kicked=True),
    FootballPlayType.KICKOFF_RETURN_TOUCHDOWN: _Reading(_SCORE, "KICK RETURN TD", kicked=True),
    FootballPlayType.PUNT: _Reading(_STANDARD, "PUNT", kicked=True),
    FootballPlayType.PUNT_RETURN_TOUCHDOWN: _Reading(_SCORE, "PUNT RETURN TD", kicked=True),
    FootballPlayType.BLOCKED_PUNT: _Reading(_TURNOVER, "PUNT BLOCKED", kicked=True),
    FootballPlayType.FIELD_GOAL_GOOD: _Reading(_SCORE, "FIELD GOAL GOOD"),
    FootballPlayType.FIELD_GOAL_MISSED: _Reading(_TURNOVER, "FG NO GOOD"),
    FootballPlayType.BLOCKED_FIELD_GOAL: _Reading(_TURNOVER, "FG BLOCKED"),
    FootballPlayType.PENALTY: _Reading(_ALERT, "PENALTY"),
    FootballPlayType.TIMEOUT: _Reading(_ALERT, "TIMEOUT {team}", FootballEventKind.TIMEOUT),
    FootballPlayType.OFFICIAL_TIMEOUT: _Reading(_STANDARD, "OFFICIAL TIMEOUT", FootballEventKind.OFFICIAL_TIMEOUT),
    FootballPlayType.TWO_MINUTE_WARNING: _Reading(_ALERT, "TWO-MINUTE WARNING", FootballEventKind.TWO_MINUTE_WARNING),
    FootballPlayType.OTHER: _Reading(_STANDARD, "PLAY"),
}
# Plays the feed files under another type, known by their words: a kneel-down is a "rush".
_TEXT_READINGS: tuple[tuple[re.Pattern[str], _Reading], ...] = (
    (re.compile(r"\bkneels\b"), _Reading(_STANDARD, "KNEEL")),
    (re.compile(r"\bspiked\b"), _Reading(_STANDARD, "SPIKE")),
)
# What the flags say happened, when the row's type hasn't caught up; the first that applies wins.
_FLAG_READINGS: tuple[tuple[tuple[str, ...], _Reading], ...] = (
    (("touchdown", "interception"), _Reading(_TURNOVER, "PICK SIX", defense_scored=True)),
    (("touchdown", "fumble_lost"), _Reading(_TURNOVER, "FUMBLE RETURN TD", defense_scored=True)),
    (("touchdown",), _Reading(_SCORE, "TOUCHDOWN {team}")),
    (("interception",), _Reading(_TURNOVER, "INTERCEPTION")),
    (("fumble_lost",), _Reading(_TURNOVER, "FUMBLE LOST")),
)
_FIELD_GOAL_READINGS: dict[FieldGoalResult, _Reading] = {
    FieldGoalResult.MADE: _Reading(_SCORE, "FIELD GOAL GOOD"),
    FieldGoalResult.MISSED: _Reading(_TURNOVER, "FG NO GOOD"),  # the ball goes over
    FieldGoalResult.BLOCKED: _Reading(_TURNOVER, "FG BLOCKED"),
}
_VERDICT_WORDS = {ReviewVerdict.REVERSED: "REVERSED", ReviewVerdict.STANDS: "STANDS"}
# Feed entries that aren't for the strip: the last real play stays up through them.
_MARKERS = frozenset(
    {
        FootballPlayType.END_PERIOD,
        FootballPlayType.END_OF_HALF,
        FootballPlayType.END_OF_GAME,
        FootballPlayType.COIN_TOSS,
    }
)


def conversion_headline(play: FootballPlay) -> str:
    """What the try after a touchdown came to: "XP GOOD", "2-PT FAILS"."""
    result = play.conversion
    is_kick = play.extra_point is not None
    if result is not None and result.scored:
        return "XP GOOD" if is_kick else "2-PT GOOD"
    return "XP NO GOOD" if is_kick else "2-PT FAILS"


def penalty_headline(club: str, foul: str) -> str:
    """A flag's headline, the club then the foul, as a basketball foul reads: "CAR: HOLDING". A leading Offensive or
    Defensive goes, since the club named already says which side fouled; the alert's color says it was a flag."""
    return f"{club}: {_FOUL_SIDE.sub('', foul).upper()}"


def review_headline(review: Review, teams: dict[str, str]) -> str:
    """A ruling's headline: "CIN CHALLENGE: STANDS", "REVIEW: REVERSED"."""
    who = "REVIEW" if review.challenger is None else f"{teams.get(review.challenger, review.challenger)} CHALLENGE"
    return f"{who.upper()}: {_VERDICT_WORDS[review.verdict]}"


def _standing(play: FootballPlay, text: PlayText) -> _Reading:
    """How a play reads as it now stands, as if no ruling on it were worded."""
    reading = typed = _READINGS[play.play_type]
    if reading.kind is FootballEventKind.PLAY:
        reading = next((r for words, r in _TEXT_READINGS if words.search(text.standing)), reading)
        reading = next((r for flags, r in _FLAG_READINGS if all(getattr(play, f) for f in flags)), reading)
        if play.field_goal is not None:
            reading = _FIELD_GOAL_READINGS.get(play.field_goal, reading)
        if typed.kicked:  # a kick returned for a score, or lost on its return, still gave the ball over
            reading = replace(reading, kicked=True)
    # A flag that wiped the play out is the whole story, as it is for a flag with no play (a false start). A penalty
    # whose text names no club or foul still reads "PENALTY".
    flagged = text.nullified or play.play_type is FootballPlayType.PENALTY
    if flagged and (penalty := text.penalty) is not None:
        reading = _Reading(_ALERT, penalty_headline(*penalty))
    return reading


def summarize_play(
    play: FootballPlay, *, teams: dict[str, str] | None = None
) -> tuple[FootballEventKind, PlaySummary] | None:
    """A play in a board's words, or None for a feed entry that isn't one (the end of a quarter).

    ``teams`` maps how play text names a club ("Cincinnati") to its abbreviation, for challenges.
    """
    if play.play_type in _MARKERS:
        return None
    text = play.text
    detail = text.standing or None
    if (review := text.review) is not None:
        summary = PlaySummary(tone=_ALERT, headline=review_headline(review, teams or {}), detail=detail)
        return FootballEventKind.PLAY, summary
    reading = _standing(play, text)
    timeout = text.timeout
    team = timeout.team if timeout is not None else (play.offense or "")
    if reading.gain is not None:
        headline = reading.gain.headline(play.yards_gained, first_down=play.first_down)
    else:
        headline = reading.headline.format(team=team).strip()
    if play.penalty and not text.nullified and reading.tone is not _ALERT and text.penalty is not None:
        headline += " + FLAG"
    if reading.kind is not FootballEventKind.PLAY:
        # A club's timeout in brief ("CIN #3 at 1:52"); "Official Timeout at 08:26." says no more than its headline.
        detail = timeout.describe() if timeout is not None else None
    return reading.kind, PlaySummary(tone=reading.tone, headline=headline, detail=detail)
