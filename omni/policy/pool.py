"""The live pool: one typed entry per game the board could give a base turn (`BOARD_POLICY.md` §1, §3.2).

The board builds each entry from released state only, never a raw receipt: the contest, its leverage, the
favorite rank, whether it's in action or a confirmed break, whether it's muted, fresh and drawable, the
teams' records and the game's stakes. The allocation (`omni.policy.allocation`) turns the pool into shares.

A favorite's rank is its better team's among the board's favorites. Under `omni-board-policy/4` a primetime game (its
league's national window, `omni.domain.primetime`) counts as a favorite of `PRIMETIME_RANK` too, unless it's
muted (`primetime_rank`): the better rank counts, once, and the game is then a favorite in every respect, its entry
saying its rank is primetime's. Then the preseason nerf (`omni.policy.season_stage`, on unless the user turns it off)
drops a game in the preseason one tier: a first favorite counts as a second, a lower favorite or a primetime game is
no favorite at all, and a matinee is a preseason matinee (`Ranking`). The entry's rank is the nerfed one, so whatever
reads a favorite from it reads the nerf too.

What the caller leaves out of the pool: a suspended or delayed game is a status card, not a weighted game;
a final is a result. What the allocation sets aside itself: a muted game, a game without a drawable card,
and a favorite in a confirmed break while there's anything else to show.
"""

from __future__ import annotations

from dataclasses import dataclass

from omni.core.enum import League
from omni.core.ids import LeagueScopedId
from omni.domain.baseball import WinLossRecord
from omni.domain.contest import Contest, TeamGame
from omni.domain.primetime import is_primetime
from omni.policy.leverage import Leverage
from omni.policy.names import PolicyName
from omni.policy.red_zone import RedZoneFactor
from omni.policy.season_stage import PreseasonNerf, in_postseason, nerf
from omni.preferences.favorites import Favorites

__all__ = [
    "PRIMETIME_POLICIES",
    "PRIMETIME_RANK",
    "MatchupRecords",
    "PoolEntry",
    "Ranking",
    "Stakes",
    "StartingRecords",
    "TeamRecord",
    "primetime_rank",
]

PRIMETIME_POLICIES = frozenset({PolicyName.BOARD_V4})  # the policies that rank a primetime game as a favorite
# The favorite rank a primetime game counts as. The favorites share the floor by their blended shares, so the NFL's
# short-season boost (`BOARD_POLICY.md` §3.3) counts: a second favorite's F = 2.5 beside six other NBA games gets 39%
# to a first NBA favorite's 33% at equal leverage, where a first favorite's F = 4 would get 45% to 27% (§9).
PRIMETIME_RANK = 2


def primetime_rank(policy: PolicyName, game: Contest, *, muted: bool = False) -> int | None:
    """The favorite rank ``game`` counts as for being primetime under ``policy``: `PRIMETIME_RANK` when the policy
    ranks primetime games and ``game`` is in its league's window; None otherwise, and always for a muted game."""
    return PRIMETIME_RANK if policy in PRIMETIME_POLICIES and not muted and is_primetime(game) else None


@dataclass(frozen=True, slots=True)
class Ranking:
    """Where a game stands among the board's favorites: the favorite rank it counts as (None when it isn't one),
    whether that rank is its primetime slot's, and what the preseason nerf made of it (None when it moved nothing)."""

    rank: int | None
    primetime: bool = False
    preseason: PreseasonNerf | None = None

    @classmethod
    def of(
        cls, game: TeamGame, favorites: Favorites, *, primetime: int | None = None, preseason_nerf: bool = True
    ) -> Ranking:
        """``game``'s ranking: the better of its teams' ranks among ``favorites`` and ``primetime`` (the rank its
        primetime slot counts as, None when it earns none), counted once, a tie the team's; then, with
        ``preseason_nerf`` on and the game in the preseason, one tier lower."""
        team = favorites.of(game)
        by_primetime = primetime is not None and (team is None or primetime < team)
        rank = primetime if by_primetime else team
        dropped = nerf(game, rank, on=preseason_nerf)
        if dropped is None:
            return cls(rank, by_primetime)
        return cls(dropped.rank, by_primetime and dropped.rank is not None, dropped)


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamRecord:
    """A team's season record from complete, permitted results. Ties count for football."""

    wins: int
    losses: int
    ties: int = 0

    def __post_init__(self) -> None:
        if min(self.wins, self.losses, self.ties) < 0:
            raise ValueError("a record can't be negative")

    @classmethod
    def of(cls, record: WinLossRecord) -> TeamRecord:
        """A win-loss record, which has no ties."""
        return cls(wins=record.wins, losses=record.losses)

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.ties


@dataclass(frozen=True, slots=True, kw_only=True)
class MatchupRecords:
    """Both teams' records, as they stood when the game started."""

    away: TeamRecord
    home: TeamRecord


class StartingRecords:
    """Each game's records as they stood at its start, so a result during the game never moves them.

    Before a game starts the latest records stand; from its start the first records seen are kept until the
    game is forgotten.
    """

    def __init__(self) -> None:
        self._kept: dict[LeagueScopedId, MatchupRecords] = {}

    def read(self, contest: LeagueScopedId, records: MatchupRecords | None, *, started: bool) -> MatchupRecords | None:
        """The records to weigh ``contest`` by, given the latest released ``records``."""
        kept = self._kept.get(contest)
        if kept is not None:
            return kept
        if started and records is not None:
            self._kept[contest] = records
        return records

    def forget(self, contest: LeagueScopedId) -> None:
        """Drop a game that's over."""
        self._kept.pop(contest, None)


@dataclass(frozen=True, slots=True, kw_only=True)
class Stakes:
    """What a game is worth beyond its own score, only from verified facts. The allocation weighs its postseason and
    Cup knockout with the postseason buff (`omni.policy.season_stage.buff`), which may count them for nothing."""

    postseason: bool = False  # a confirmed postseason game
    cup_knockout: bool = False  # an NBA Cup knockout game, which `SeasonStage` can't say yet
    season_decider: bool = False  # a verified clinch or elimination game; nothing verifies one yet
    national_tv: bool = False  # verified US national TV

    @classmethod
    def of(cls, contest: Contest, *, cup_knockout: bool = False) -> Stakes:
        """A contest's stakes from its schedule: the postseason from its stage, national TV only when the
        source says so."""
        return cls(
            postseason=in_postseason(contest),
            cup_knockout=cup_knockout,
            national_tv=contest.national_broadcast is True,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PoolEntry:
    """One game the board could give a base turn, read from one released generation.

    ``favorite_rank`` is the better of its teams' ranks among the board's favorites (None if neither is
    one), or the rank its primetime slot counts as when that's better (``primetime``), after the preseason nerf
    (``preseason``, what it made of a game in the preseason). A stale entry gets no share (the allocation sets it
    aside), nor any favorite's boost; a muted one never counts, whoever plays in it.
    """

    contest: LeagueScopedId
    leverage: Leverage
    favorite_rank: int | None = None
    primetime: bool = False  # its favorite rank is its primetime slot's, not a favorite team's
    preseason: PreseasonNerf | None = None  # what the preseason nerf made of it; None when it moved nothing
    in_break: bool = False  # a confirmed break (`omni.domain.breaks`), never one guessed from a quiet feed
    muted: bool = False  # the league or either team is muted
    fresh: bool = True  # its released state is current
    drawable: bool = True  # the panel has a card to draw for it
    records: MatchupRecords | None = None  # as they stood at the game's start; None when unknown
    stakes: Stakes = Stakes()
    red_zone: RedZoneFactor | None = None  # policy 5's factor at this decision; None where the policy has none

    def __post_init__(self) -> None:
        if self.favorite_rank is not None and self.favorite_rank < 1:
            raise ValueError("a favorite's rank counts from 1")
        if self.primetime and self.favorite_rank is None:
            raise ValueError("a rank from primetime is a favorite's rank")
        if self.preseason is not None and self.preseason.rank != self.favorite_rank:
            raise ValueError("a game the preseason nerf moved counts as the rank it left it")
        if self.red_zone is not None and self.red_zone.contest != self.contest:
            raise ValueError("a red-zone factor is its own game's")

    @property
    def league(self) -> League:
        return self.contest.league

    @classmethod
    def of(
        cls,
        game: TeamGame,
        *,
        leverage: Leverage,
        favorites: Favorites,
        primetime: int | None = None,
        in_break: bool = False,
        muted: bool = False,
        fresh: bool = True,
        drawable: bool = True,
        records: MatchupRecords | None = None,
        cup_knockout: bool = False,
        red_zone: RedZoneFactor | None = None,
        preseason_nerf: bool = True,
    ) -> PoolEntry:
        """A team game's entry, ranked by the board's favorites in its own league, or by ``primetime`` (the rank its
        primetime slot counts as, None when it earns none) when that's better, then dropped a tier by the preseason
        nerf when it's on and the game is in the preseason (`Ranking`), and staked by its schedule."""
        ranking = Ranking.of(game, favorites, primetime=primetime, preseason_nerf=preseason_nerf)
        return cls(
            contest=game.id,
            leverage=leverage,
            favorite_rank=ranking.rank,
            primetime=ranking.primetime,
            preseason=ranking.preseason,
            in_break=in_break,
            muted=muted,
            fresh=fresh,
            drawable=drawable,
            records=records,
            stakes=Stakes.of(game, cup_knockout=cup_knockout),
            red_zone=red_zone,
        )

    @property
    def acting_favorite(self) -> bool:
        """A favorite in action: fresh, and not in a confirmed break. Only these earn the rank boost and the
        floor."""
        return self.favorite_rank is not None and self.fresh and not self.in_break
