"""What a live football field rests on: the scoreboard's down line as the provider read it, and what the plays infer
in the down's place or beside it: a kickoff, the snap a kickoff leaves, a touchdown's try.

The board's field comes from two feeds that don't move together: the scoreboard's down line, and the plays behind it.
`FieldBasis` names which of them the field stands on and why, in our own words alone (no score, down, spot, clock or
play), so a log can say which path a field took without retelling the game.

A touchdown's try is named by its kind only when the down line tells it. While one is owed, `TryLine` classes what the
line says of its kind, part by part, and `SettledTry` matches those classes with the kind the try turned out to be, so
a log can count whether the line ever tells it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from omni.core.enum import StrEnumMixin

__all__ = [
    "FieldBasis",
    "KickoffReason",
    "LineBasis",
    "LineGap",
    "PlaysBasis",
    "ScorePosting",
    "SettledTry",
    "TryBall",
    "TryDown",
    "TryKind",
    "TryLine",
    "TryOutcome",
    "TryPart",
    "TryTold",
    "TryWords",
    "TryYards",
]


class KickoffReason(StrEnumMixin, str, Enum):
    """Why the plays say a kickoff is next."""

    SCORE = "score"  # a touchdown with its try done, or a field goal
    SAFETY = "safety"  # the free kick after a safety
    REKICK = "rekick"  # a kickoff a penalty wiped out ("No Play"), kicked again
    HALF = "half"  # the second half opens with one
    TOSS = "toss"  # the game, or overtime, opens with one the coin toss decides


class TryKind(StrEnumMixin, str, Enum):
    """A touchdown's try, by its kind as a fresh scoreboard line's spot tells it."""

    KICK = "kick"  # an extra point, from the 15
    TWO = "two"  # a two-point try, from the 2
    UNKNOWN = "unknown"  # no fresh line has placed it


class TryBall(StrEnumMixin, str, Enum):
    """Whose ball the scoreboard's down line gives while a touchdown's try is owed."""

    SCORER = "scorer"  # the side that scored the touchdown: the try's
    OTHER = "other"  # the other side: the receiver's line after the kickoff, or one from before the score
    NONE = "none"  # neither of the game's sides, or no line


class TryDown(StrEnumMixin, str, Enum):
    """Whether the scoreboard's down line gives a down (1 to 4) while a touchdown's try is owed: a try has none."""

    GIVEN = "given"
    NONE = "none"


class TryYards(StrEnumMixin, str, Enum):
    """What a yardage on the scoreboard's down line says of a try's kind while one is owed: its distance and its spot,
    each read alone."""

    KICK = "kick"  # the 15, where an extra point is snapped from
    TWO = "two"  # the 2, where a two-point try is snapped from
    NEITHER = "neither"  # another yardage
    NONE = "none"  # none given


class TryWords(StrEnumMixin, str, Enum):
    """What the words of the scoreboard's down line say of a try's kind while one is owed."""

    KICK = "kick"  # an extra point's: PAT, XP, extra point, kick
    TWO = "two"  # a two-point try's: 2PT, 2-PT, two-point, conversion
    DOWN = "down"  # a down and distance: 1st & 10, 3rd & Goal
    OTHER = "other"  # anything else, words for both kinds included
    NONE = "none"  # no words


class TryPart(StrEnumMixin, str, Enum):
    """A part of the scoreboard's down line that a `TryLine` classes, by the name a log gives it."""

    BALL = "ball"  # `TryBall`
    DOWN = "down"  # `TryDown`
    DISTANCE = "distance"  # `TryYards`
    SPOT = "spot"  # `TryYards`
    WORDS = "words"  # `TryWords`


class TryOutcome(StrEnumMixin, str, Enum):
    """The kind a touchdown's try turned out to be, once it settled."""

    KICK = "kick"  # an extra point
    TWO = "two"  # a two-point try
    UNSETTLED = "unsettled"  # neither the plays nor the points posted for it say: a miss with no result row, say


class TryTold(StrEnumMixin, str, Enum):
    """What told a settled try's kind."""

    PLAYS = "plays"  # the touchdown's row, revised with the try's result
    POINTS = "points"  # with no result row, the points the scoreboard posted for it: one for a kick, two for a two


class PlaysBasis(StrEnumMixin, str, Enum):
    """What the plays put in the down's place, or beside the scoreboard's down."""

    KICKOFF = "kickoff"  # a kickoff, in the down's place, by its `KickoffReason`
    KICKOFF_SET_ASIDE = "kickoff set aside"  # one the plays still call for, after the scoreboard put the ball in play
    AFTER_KICKOFF = "after kickoff"  # the receiver's 1st and 10 where the kick left the ball
    SPOT_FROM_KICK = "spot from kick"  # the scoreboard's down, with the spot where the kick left the ball
    TRY = "try"  # a touchdown's try, in the down's place, by its `TryKind`


class LineBasis(StrEnumMixin, str, Enum):
    """What became of the scoreboard's down line."""

    TAKEN = "taken"  # its down and distance stand on the field
    LEFT_BEHIND = "left behind"  # a score posted while it stood still: it's from before the score
    UNREADABLE = "unreadable"  # it failed a check (`LineGap`): no down stands
    ABSENT = "absent"  # the row gave none
    BREAK = "break"  # there's no next snap to read: halftime, regulation's end, the final


class LineGap(StrEnumMixin, str, Enum):
    """A check the scoreboard's down line failed."""

    POSSESSION = "no possession"  # no side with the ball, or one that isn't in the game
    SPOT = "no spot"  # no yard line, or one on a goal line: the down still stands without it
    DOWN = "no down"  # no down 1 to 4
    DISTANCE = "no distance"  # no yards to go


class ScorePosting(StrEnumMixin, str, Enum):
    """What a change of the scoreboard's score was, by how it moved."""

    TOUCHDOWN = "touchdown"  # six to one side: a try to follow
    TOUCHDOWN_AND_TRY = "touchdown and try"  # seven or eight at once
    TRY = "try"  # a touchdown's try, one or two to the side that scored it, posted after the touchdown
    FIELD_GOAL = "field goal"
    TWO_POINTS = "two points"  # a safety, or the defense's two on a try
    UNUSUAL = "unusual change"  # anything else: both sides at once, a score taken back, another amount


@dataclass(frozen=True, slots=True, kw_only=True)
class FieldBasis:
    """What a live football field rests on, as one answer read it.

    ``line`` is what became of the scoreboard's down line; ``gaps`` the checks it failed (a line taken without its
    spot is still taken), and ``left_by`` the score that left it behind. ``plays`` is what the plays inferred in the
    down's place or beside it, and ``why``: a kickoff's reason, or a try's kind.
    """

    line: LineBasis
    gaps: tuple[LineGap, ...] = ()
    left_by: ScorePosting | None = None
    plays: PlaysBasis | None = None
    why: KickoffReason | TryKind | None = None

    @property
    def words(self) -> str:
        """The basis as a log line says it: ``unreadable (no spot, no down) | kickoff (score)``."""
        because = [str(self.left_by)] if self.left_by is not None else [str(gap) for gap in self.gaps]
        said = str(self.line) + (f" ({', '.join(because)})" if because else "")
        if self.plays is not None:
            said += f" | {self.plays}" + (f" ({self.why})" if self.why is not None else "")
        return said


@dataclass(frozen=True, slots=True, kw_only=True)
class TryLine:
    """The scoreboard's down line in one answer while a touchdown's try is owed, part by part, by what each says of the
    try's kind: what became of the line (`LineBasis`), whose ball it gives, whether it gives a down, and what its
    distance, its spot and its words say. Only our own classes: no side, yardage or word of the feed's."""

    line: LineBasis
    ball: TryBall = TryBall.NONE
    down: TryDown = TryDown.NONE
    distance: TryYards = TryYards.NONE
    spot: TryYards = TryYards.NONE
    words: TryWords = TryWords.NONE

    @property
    def parts(self) -> tuple[tuple[TryPart, TryBall | TryDown | TryYards | TryWords], ...]:
        """Each part and what it says, in the order a log gives them."""
        return (
            (TryPart.BALL, self.ball),
            (TryPart.DOWN, self.down),
            (TryPart.DISTANCE, self.distance),
            (TryPart.SPOT, self.spot),
            (TryPart.WORDS, self.words),
        )

    @property
    def told(self) -> str:
        """The line as a log says it: ``taken: ball scorer, down given, distance neither, spot neither, words down``.
        A line that gives none of its parts, such as no line at all, is said by what became of it alone (``absent``)."""
        if self == TryLine(line=self.line):
            return str(self.line)
        return f"{self.line}: " + ", ".join(f"{part} {said}" for part, said in self.parts)


@dataclass(frozen=True, slots=True, kw_only=True)
class SettledTry:
    """A touchdown's try once it settled: the kind it turned out to be, what told it (None when nothing did), and each
    down line the scoreboard showed while it was owed (`TryLine`), with how many answers showed it, in the order they
    were first seen."""

    kind: TryOutcome
    told_by: TryTold | None = None
    lines: tuple[tuple[TryLine, int], ...] = ()

    @property
    def words(self) -> str:
        """The try as a log line says it: ``kick (plays) | absent x3; taken: ball scorer, down given, distance neither,
        spot neither, words down x1``, or ``unsettled | none`` when it settled with no line seen."""
        kind = str(self.kind) + (f" ({self.told_by})" if self.told_by is not None else "")
        seen = "; ".join(f"{line.told} x{times}" for line, times in self.lines)
        return f"{kind} | {seen or 'none'}"
