"""Basketball's events: the taxonomy, and the plays and rulings a board captions.

A caption says only what the data can establish: a made basket (with its assister when one is known), a free throw
as it lands or a whole trip to the line, a personal foul and the player's count, a sixth that fouls the player out,
a turnover (with the steal behind it when one is known), a technical foul seen through its free throw, a timeout and
what's left, a won challenge, and a call taken back with no challenge signal. Each is a typed event, and its words
on the board (the headline, the detail and the tone they're drawn in) come from the event, never from free text.

A headline that belongs to a side leads with the code the card draws for it: the scorer's (``MIN: 3-POINT FG
GOOD``, or for an and-one ``MIN: 2PT FG + FOUL``), the shooter's, the fouler's (``LAL: FOULED OUT`` for a sixth),
the stealer's (``MIN: STEAL``) or else the side that lost the ball, the side a technical is charged to
(``LAL: TECHNICAL``), and the side whose timeout or challenge it was. A call taken back with no challenge belongs to
no side, and names none.

Every headline fits the quad's 6x10 lane (21 characters). One too long for a 16-character lane also comes in fewer
words for one, and a ruling's full lines don't fit one either, so it comes as a pair of lines for each 6 s half of
its turn (`CaptionWords.narrow`); a foul-out's keeps its headline there, over the player alone.

A play features the players it names (`featured`), the main one first, each in the part they played
(`PlayerRole`): the scorer and then the assister (or, for an and-one, the fouler), the shooter, the fouler, the
stealer and then the player who lost the ball. Held a whole turn, its caption turns to their stat lines for the
turn's second half, each showing the stats that tell that part. A timeout and a ruling feature no one, so they keep
their words all turn.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from omni.core.enum import HomeAway, StrEnumMixin
from omni.domain.basketball import FOUL_LIMIT, TIMEOUTS_PER_GAME, BySide, CallChange, PlayerCallChange
from omni.domain.football import PlayTone, other_side

__all__ = [
    "BasketballCaption",
    "BasketballGameEventType",
    "CallReversed",
    "CaptionLines",
    "CaptionWords",
    "ChallengeWon",
    "FeaturedPlayer",
    "FieldGoalMade",
    "FoulOut",
    "FreeThrow",
    "FreeThrows",
    "PersonalFoul",
    "PlayerRole",
    "ShotValue",
    "TechnicalFoul",
    "TimeoutTaken",
    "Turnover",
    "personal_foul",
    "points_scored",
    "scoring_side",
]


class BasketballGameEventType(StrEnumMixin, str, Enum):
    GAME_SCHEDULED = "game_scheduled"
    GAME_STARTED = "game_started"
    SCORE_CHANGE = "score_change"
    LEAD_CHANGE = "lead_change"
    CLUTCH_TIME = "clutch_time"
    TIMEOUT = "timeout"
    GAME_FINAL = "game_final"


@dataclass(frozen=True, slots=True)
class CaptionLines:
    """A caption's two lines: the headline over the detail."""

    headline: str
    detail: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CaptionWords:
    """An event in a board's words: a headline drawn in the event's tone, over a detail line.

    ``narrow`` is the wording for a 16-character lane when the lines above don't fit one: the first 6 s half's
    lines, then the second's, each headline fitting one whole. None when the full lines serve both halves.
    """

    tone: PlayTone
    headline: str
    detail: str
    narrow: tuple[CaptionLines, CaptionLines] | None = None


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _headline(codes: BySide[str], side: HomeAway, words: str) -> str:
    """A side's headline: its code, then the words (``POR: PERSONAL FOUL``)."""
    return f"{codes[side]}: {words}"


# The characters a lane holds: the quad's, the board's whole width in 6x10, and the stack's, 16 in 4x6.
_QUAD_LANE = 21
_NARROW_LANE = 16


def _fitted(codes: BySide[str], side: HomeAway, forms: tuple[str, ...], lane: int) -> str:
    """A side's headline in the first of ``forms``, longest first, that fits ``lane`` whole; the last if none does."""
    headlines = [_headline(codes, side, words) for words in forms]
    return next((headline for headline in headlines if len(headline) <= lane), headlines[-1])


def _both_halves(tone: PlayTone, headline: str, narrow: str, detail: str) -> CaptionWords:
    """Words that hold all turn, with a headline in fewer words for a 16-character lane when it differs."""
    lines = CaptionLines(narrow, detail)
    return CaptionWords(
        tone=tone, headline=headline, detail=detail, narrow=None if narrow == headline else (lines, lines)
    )


class PlayerRole(StrEnumMixin, str, Enum):
    """The part a featured player played, which picks the stats their line shows."""

    SCORER = "scorer"
    ASSISTER = "assister"
    SHOOTER = "shooter"  # at the line
    FOULER = "fouler"
    STEALER = "stealer"
    BALL_LOSER = "ball_loser"


@dataclass(frozen=True, slots=True)
class FeaturedPlayer:
    """A player a play features, by the name its caption gives, and the part they played."""

    name: str
    role: PlayerRole


_NO_ONE: tuple[FeaturedPlayer, ...] = ()  # the players a timeout or a ruling features


def _named(player: str) -> None:
    if not player:
        raise ValueError("a caption names its player")


class ShotValue(StrEnumMixin, str, Enum):
    """What a made field goal counted for."""

    TWO = "two"
    THREE = "three"

    @property
    def points(self) -> int:
        return 3 if self is ShotValue.THREE else 2


@dataclass(frozen=True, slots=True, kw_only=True)
class FieldGoalMade:
    """A made field goal, and the teammate credited with the assist when one is: ``POR: 3-POINT FG GOOD`` over
    ``J.Grant (J.Holiday asst.)``; ``POR: 3PT FG GOOD`` on a 16-character lane. It features the shooter, then the
    assister.

    An and-one names its ``fouler``, the other side's player whose shooting foul on the shooter came with the basket.
    Its headline drops ``GOOD`` for ``+ FOUL``, as football's play with a flag reads ``+ FLAG``, in the longest form
    the lane fits whole: ``POR: 3-POINT FG + FOUL`` would overflow the quad's lane, so it reads ``POR: 3PT FG + FOUL``
    there, and ``POR: 3PT + FOUL`` on a 16-character lane. It features the shooter, then the fouler (the assister is
    named in the detail): the second half's pair sets the basket against the foul it drew, and keeps the fouler's
    count, which the foul's own caption would have told.
    """

    side: HomeAway
    shooter: str
    value: ShotValue
    assister: str | None = None
    fouler: str | None = None

    def __post_init__(self) -> None:
        _named(self.shooter)
        for other in (self.assister, self.fouler):
            if other is not None:
                _named(other)

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        scorer = FeaturedPlayer(self.shooter, PlayerRole.SCORER)
        if self.fouler is not None:
            return scorer, FeaturedPlayer(self.fouler, PlayerRole.FOULER)
        return (scorer,) if self.assister is None else (scorer, FeaturedPlayer(self.assister, PlayerRole.ASSISTER))

    def words(self, codes: BySide[str]) -> CaptionWords:
        detail = self.shooter if self.assister is None else f"{self.shooter} ({self.assister} asst.)"
        points = self.value.points
        forms: tuple[str, ...]
        if self.fouler is None:
            forms = (f"{points}-POINT FG GOOD", f"{points}PT FG GOOD")
        else:
            forms = (f"{points}-POINT FG + FOUL", f"{points}PT FG + FOUL", f"{points}PT + FOUL")
        return _both_halves(
            PlayTone.SCORE,
            _fitted(codes, self.side, forms, _QUAD_LANE),
            _fitted(codes, self.side, forms, _NARROW_LANE),
            detail,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FreeThrows:
    """A trip to the line: ``made`` of ``attempted`` on this trip, and the shooter's free throws for the game.

    ``MIN: FREE THROWS GOOD`` over ``A.Edwards (6/6 FT)`` when every one went in (a lone free throw in the singular,
    ``MIN: FREE THROW GOOD``). Any other headline in those words would overflow the quad's lane, so it counts in
    free throws: ``MIN: 1 OF 2 FT`` when some went in, ``MIN: 0 OF 2 FT`` when none did, ``MIN: FT MISSED`` for a
    lone one. A 16-character lane counts a trip that way whatever went in (``MIN: 2 OF 2 FT``), and a lone free
    throw as ``MIN: FT GOOD``. It features the shooter.
    """

    side: HomeAway
    shooter: str
    made: int
    attempted: int
    game_made: int
    game_attempted: int

    def __post_init__(self) -> None:
        _named(self.shooter)
        if not 0 <= self.made <= self.attempted or self.attempted < 1:
            raise ValueError("a trip to the line has an attempt, and no more makes than attempts")
        if not self.made <= self.game_made <= self.game_attempted:
            raise ValueError("the game's free throws include the trip's, with no more makes than attempts")
        if self.game_attempted - self.game_made < self.attempted - self.made:
            raise ValueError("the game's misses include the trip's")

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return (FeaturedPlayer(self.shooter, PlayerRole.SHOOTER),)

    def words(self, codes: BySide[str]) -> CaptionWords:
        lone = self.attempted == 1
        count = f"{self.made} OF {self.attempted} FT"
        if lone:
            headline = "FREE THROW GOOD" if self.made else "FT MISSED"
            narrow = "FT GOOD" if self.made else headline
        else:
            headline = "FREE THROWS GOOD" if self.made == self.attempted else count
            narrow = count
        tone = PlayTone.SCORE if self.made else PlayTone.STANDARD
        detail = f"{self.shooter} ({self.game_made}/{self.game_attempted} FT)"
        return _both_halves(tone, _headline(codes, self.side, headline), _headline(codes, self.side, narrow), detail)


def _free_throw_result(made: bool) -> str:
    return "GOOD" if made else "MISSED"


def _free_throw_line(made: bool, game_made: int, game_attempted: int) -> None:
    """A shooter's free throws for the game include this one: its make, or its miss."""
    if not 0 <= game_made <= game_attempted or game_attempted < 1:
        raise ValueError("the game's free throws include this one, with no more makes than attempts")
    if made and game_made < 1:
        raise ValueError("a free throw that went in is among the game's makes")
    if not made and game_made == game_attempted:
        raise ValueError("a missed free throw is among the game's misses")


@dataclass(frozen=True, slots=True, kw_only=True)
class FreeThrow:
    """One free throw, told as it lands: its place among the shooter's free throws on the trip, whether it went
    in, and the shooter's free throws for the game. ``MIN: FT 1 GOOD`` over ``A.Edwards (6/7 FT)``: ``FREE THROW``
    spelled out would overflow the quad's lane.

    The words never give the trip's size: at its first free throw, a two-shot trip and a three-shot one look the
    same. A narrow lane keeps the headline, over the shooter in the first half and the game's line (``6/7 FT``) in
    the second. It features the shooter.
    """

    side: HomeAway
    shooter: str
    place: int
    made: bool
    game_made: int
    game_attempted: int

    def __post_init__(self) -> None:
        _named(self.shooter)
        if self.place < 1:
            raise ValueError("a free throw's place on its trip counts from 1")
        _free_throw_line(self.made, self.game_made, self.game_attempted)

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return (FeaturedPlayer(self.shooter, PlayerRole.SHOOTER),)

    def words(self, codes: BySide[str]) -> CaptionWords:
        headline = _headline(codes, self.side, f"FT {self.place} {_free_throw_result(self.made)}")
        line = f"{self.game_made}/{self.game_attempted} FT"
        return CaptionWords(
            tone=PlayTone.SCORE if self.made else PlayTone.STANDARD,
            headline=headline,
            detail=f"{self.shooter} ({line})",
            narrow=(CaptionLines(headline, self.shooter), CaptionLines(headline, line)),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicalFoul:
    """A technical foul, as its free throw shows it: ``LAL: TECHNICAL`` over ``A.George FT GOOD (5/6)``.

    ``side`` is the side charged: the side that didn't shoot, whose code leads the headline. The data can't say
    whether a player, a coach or the bench was charged, so the words name no one but the shooter, along with whether
    the free throw went in and the shooter's free throws for the game. A narrow lane keeps the headline over
    ``A.George FT``, then over the result and the game's line (``GOOD 5/6 FT``). A ruling, it features no one.
    """

    side: HomeAway
    shooter: str
    made: bool
    game_made: int
    game_attempted: int

    def __post_init__(self) -> None:
        _named(self.shooter)
        _free_throw_line(self.made, self.game_made, self.game_attempted)

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return _NO_ONE

    def words(self, codes: BySide[str]) -> CaptionWords:
        result = _free_throw_result(self.made)
        headline = _headline(codes, self.side, "TECHNICAL")
        narrow = (
            CaptionLines(headline, f"{self.shooter} FT"),
            CaptionLines(headline, f"{result} {self.game_made}/{self.game_attempted} FT"),
        )
        return CaptionWords(
            tone=PlayTone.ALERT,
            headline=headline,
            detail=f"{self.shooter} FT {result} ({self.game_made}/{self.game_attempted})",
            narrow=narrow,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PersonalFoul:
    """A personal foul, with the player's count for the game: ``POR: PERSONAL FOUL`` over ``D.Clingan (4th foul)``;
    ``POR: FOUL`` on a 16-character lane. It features the player. The sixth is a `FoulOut`."""

    side: HomeAway
    player: str
    count: int

    def __post_init__(self) -> None:
        _named(self.player)
        if not 1 <= self.count < FOUL_LIMIT:
            raise ValueError(f"a personal foul's count is 1..{FOUL_LIMIT - 1}: the {_ordinal(FOUL_LIMIT)} fouls out")

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return (FeaturedPlayer(self.player, PlayerRole.FOULER),)

    def words(self, codes: BySide[str]) -> CaptionWords:
        return _both_halves(
            PlayTone.ALERT,
            _headline(codes, self.side, "PERSONAL FOUL"),
            _headline(codes, self.side, "FOUL"),
            f"{self.player} ({_ordinal(self.count)} foul)",
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FoulOut:
    """A player's sixth personal foul, which puts them out of the game: ``LAL: FOULED OUT`` over
    ``L.Doncic (6th foul)``. The headline fits a 16-character lane whole, so a narrow lane keeps it, over the player
    alone. An offensive foul that is the sixth is one as well, and overtime starts no count over. It features the
    player, as the fouler: held a whole turn, its second half shows their line with its six fouls, the last of it the
    live player panels show. It reads in a foul's alert tone."""

    side: HomeAway
    player: str

    def __post_init__(self) -> None:
        _named(self.player)

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return (FeaturedPlayer(self.player, PlayerRole.FOULER),)

    def words(self, codes: BySide[str]) -> CaptionWords:
        headline = _headline(codes, self.side, "FOULED OUT")
        lines = CaptionLines(headline, self.player)
        return CaptionWords(
            tone=PlayTone.ALERT,
            headline=headline,
            detail=f"{self.player} ({_ordinal(FOUL_LIMIT)} foul)",
            narrow=(lines, lines),
        )


def personal_foul(side: HomeAway, player: str, count: int) -> PersonalFoul | FoulOut:
    """A player's ``count``-th personal foul as it's told: a `PersonalFoul`, or the sixth, a `FoulOut`."""
    if count >= FOUL_LIMIT:
        return FoulOut(side=side, player=player)
    return PersonalFoul(side=side, player=player, count=count)


@dataclass(frozen=True, slots=True, kw_only=True)
class Turnover:
    """A player lost the ball. With a steal the same read pins on the other side, it's the stealer's play:
    ``MIN: STEAL`` over ``N.Reid (D.Clingan TO)``, featuring the stealer and then the player who lost the ball.
    Without one (a travel, a bad pass out of bounds), it's ``POR: TURNOVER`` over the player who lost it, featuring
    them alone.

    ``side`` is whose play it is: the stealer's side, or without a steal the side that lost the ball.
    """

    side: HomeAway
    player: str
    stealer: str | None = None

    def __post_init__(self) -> None:
        _named(self.player)
        if self.stealer is not None:
            _named(self.stealer)

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        loser = FeaturedPlayer(self.player, PlayerRole.BALL_LOSER)
        return (loser,) if self.stealer is None else (FeaturedPlayer(self.stealer, PlayerRole.STEALER), loser)

    def words(self, codes: BySide[str]) -> CaptionWords:
        if self.stealer is None:
            headline, detail = _headline(codes, self.side, "TURNOVER"), self.player
        else:
            headline, detail = _headline(codes, self.side, "STEAL"), f"{self.stealer} ({self.player} TO)"
        return CaptionWords(tone=PlayTone.TURNOVER, headline=headline, detail=detail)


@dataclass(frozen=True, slots=True, kw_only=True)
class TimeoutTaken:
    """A side's timeouts dropped by one: ``POR: TIMEOUT`` over ``4 LEFT``, whatever its length class. It features
    no one."""

    side: HomeAway
    left: int

    def __post_init__(self) -> None:
        if not 0 <= self.left < TIMEOUTS_PER_GAME:
            raise ValueError(f"a side has 0..{TIMEOUTS_PER_GAME - 1} timeouts left after taking one")

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return _NO_ONE

    def words(self, codes: BySide[str]) -> CaptionWords:
        return CaptionWords(
            tone=PlayTone.ALERT, headline=_headline(codes, self.side, "TIMEOUT"), detail=f"{self.left} LEFT"
        )


# How each change reads on a full lane, and in the few words a 16-character lane puts over the player's name.
_CHANGE_DETAIL = {
    CallChange.FOUL_OFF: "FOUL OFF {player}",
    CallChange.FOUL_TO_BLOCK: "BLOCK, NOT FOUL: {player}",
    CallChange.OFFENSIVE_FOUL_OFF: "OFFENSIVE FOUL OFF: {player}",
}
_CHANGE_WORDS = {
    CallChange.FOUL_OFF: "FOUL OFF",
    CallChange.FOUL_TO_BLOCK: "BLOCK, NOT FOUL",
    CallChange.OFFENSIVE_FOUL_OFF: "OFFENSIVE FOUL OFF",
}
_REVERSED = "CALL REVERSED"
_CALL_CHANGED = PlayTone.TURNOVER  # a challenge won or a call taken back reads in red, as a turnover does


def _change_detail(change: PlayerCallChange) -> str:
    return _CHANGE_DETAIL[change.change].format(player=change.player)


@dataclass(frozen=True, slots=True, kw_only=True)
class ChallengeWon:
    """A side's timeouts came back with the clock still stopped: its challenge won, and the call reversed.

    ``POR: CHALLENGE WON`` over ``CALL REVERSED``, or over the change when a player's line shows one
    (``BLOCK, NOT FOUL: T.Camara``). A narrow lane gives the first half to ``POR: CHALLENGE`` over
    ``CALL REVERSED``, and the second to the change over the player, when there is one. A ruling, it features no
    one: the player is the one the call was about. A call changed reads in the turnover's red tone.
    """

    side: HomeAway
    change: PlayerCallChange | None = None

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return _NO_ONE

    def words(self, codes: BySide[str]) -> CaptionWords:
        headline = _headline(codes, self.side, "CHALLENGE WON")
        first = CaptionLines(_headline(codes, self.side, "CHALLENGE"), _REVERSED)
        if self.change is None:
            return CaptionWords(tone=_CALL_CHANGED, headline=headline, detail=_REVERSED, narrow=(first, first))
        second = CaptionLines(_CHANGE_WORDS[self.change.change], self.change.player)
        return CaptionWords(
            tone=_CALL_CHANGED,
            headline=headline,
            detail=_change_detail(self.change),
            narrow=(first, second),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CallReversed:
    """A player's line took a call back with no challenge signal: ``CALL REVERSED`` over ``FOUL OFF J.Randle``.

    Nobody is named as having asked, and no side is credited: the data doesn't say who did. A ruling, it features
    no one. A call changed reads in the turnover's red tone.
    """

    change: PlayerCallChange

    @property
    def side(self) -> None:
        return None

    @property
    def featured(self) -> tuple[FeaturedPlayer, ...]:
        return _NO_ONE

    def words(self, codes: BySide[str]) -> CaptionWords:
        narrow = (
            CaptionLines(_REVERSED, _CHANGE_WORDS[self.change.change]),
            CaptionLines(_REVERSED, self.change.player),
        )
        return CaptionWords(tone=_CALL_CHANGED, headline=_REVERSED, detail=_change_detail(self.change), narrow=narrow)


BasketballCaption = (
    FieldGoalMade
    | FreeThrow
    | FreeThrows
    | PersonalFoul
    | FoulOut
    | Turnover
    | TechnicalFoul
    | TimeoutTaken
    | ChallengeWon
    | CallReversed
)
"""Anything a basketball card captions: a play, a timeout, or a ruling."""


def scoring_side(caption: BasketballCaption) -> HomeAway | None:
    """The side a caption's play scored for: a made basket's, a trip's or a free throw's that went in, or for a
    technical whose free throw went in, the side that shot it (not the one charged); None for a play that scored
    nothing."""
    if isinstance(caption, FieldGoalMade):
        return caption.side
    if isinstance(caption, FreeThrows):
        return caption.side if caption.made else None
    if isinstance(caption, FreeThrow):
        return caption.side if caption.made else None
    if isinstance(caption, TechnicalFoul):
        return other_side(caption.side) if caption.made else None
    return None


def points_scored(caption: BasketballCaption) -> int:
    """The points a caption's play put on the board for its `scoring_side`: a basket's value (an and-one's free throw
    is its own caption), a trip's made free throws, one for a made free throw or a technical's; 0 for a play that
    scored nothing."""
    if isinstance(caption, FieldGoalMade):
        return caption.value.points
    if isinstance(caption, FreeThrows):
        return caption.made
    if isinstance(caption, FreeThrow | TechnicalFoul):
        return 1 if caption.made else 0
    return 0
