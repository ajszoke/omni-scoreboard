"""What a live football field rests on: the scoreboard's down line as the provider read it, and what the plays infer
in the down's place or beside it: a kickoff, the snap a kickoff leaves, a touchdown's try.

The board's field comes from two feeds that don't move together: the scoreboard's down line, and the plays behind it.
`FieldBasis` names which of them the field stands on and why, in our own words alone (no score, down, spot, clock or
play), so a log can say which path a field took without retelling the game.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from omni.core.enum import StrEnumMixin

__all__ = ["FieldBasis", "KickoffReason", "LineBasis", "LineGap", "PlaysBasis", "ScorePosting", "TryKind"]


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
