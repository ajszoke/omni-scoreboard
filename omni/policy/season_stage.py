"""The season stage's settings (`BOARD_POLICY.md` §3.2): the preseason nerf and the postseason buff.

Both read the stage a game's schedule files it under (`Contest.stage`). Each is a user setting, on by default
(`PolicySettings.preseason_nerf` and `PolicySettings.postseason_buff`; ``--no-preseason-nerf`` and
``--no-postseason-buff`` turn them off), and the ranked policies (`/3`, `/4`, and `/5` over either) honor both. The
pool applies the nerf as it ranks each game (`omni.policy.pool.Ranking`), so the director reads the nerfed rank
everywhere it reads a favorite, and the allocation weighs what it made of the game (`omni.policy.allocation.weigh`).
The pool reads the postseason for a game's stakes (`omni.policy.pool.Stakes`), and the allocation weighs them with
the buff (`omni.policy.allocation.stakes_factor`). Their constants are the versioned policy's, as
`omni.policy.allocation.AllocationPolicy`'s are: changing one changes the policy.

**The preseason nerf** drops a game in the preseason exactly one tier, after its ranking is decided: the better of its
teams' favorite ranks and, under `/4`, its primetime slot's.
- A first favorite (``F = 4``) counts as a second favorite (`NERFED_RANK`, ``F = 2.5``), still in the favorite floor.
- A second or lower favorite, or a primetime game (``F = 1 + 3/rank``), becomes a matinee (``F = 1``): a favorite in
  no respect. It's out of the floor, doesn't rest in its breaks or host guests in them, doesn't set the favorites'
  moment for promotions, and its cards aren't a favorite's own.
- A matinee (``F = 1``) becomes a preseason matinee (`PRESEASON_MATINEE_F`, ``F = 0.4``).

So a preseason primetime game weighs as a regular-season matinee. A mute still wins: a muted game is set aside before
anything weighs it. Off, every game is ranked and weighed as it was before the nerf.

**The preseason** is `SeasonStage.PRESEASON` or `SeasonStage.EXHIBITION`: MLB files spring training (``S``) and its
exhibitions (``E``) apart, and both count. A game whose stage is unknown isn't in it. Only MLB's StatsAPI marks the
preseason today; NFLMeta and BALLDONTLIE don't, so they file a preseason game, if they list one, as the regular
season, and the nerf leaves it alone (`SOURCES.md`).

**The postseason buff** is the stakes' stage term ``J`` in ``T = 1 + 0.20*(Q - 0.5) + 0.15*J + ...``: `POSTSEASON_J`
for a confirmed postseason game, `CUP_KNOCKOUT_J` for an NBA Cup knockout, else 0. Off, ``J`` is 0 for every game,
so a postseason game weighs as a regular-season one; on, it's the stakes as they always were. It weighs the base
weight only: an interrupt's value keeps its own postseason stake (`omni.policy.interrupts.Stakes`) either way.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from omni.core.enum import SeasonStage, StrEnumMixin
from omni.domain.contest import Contest

if TYPE_CHECKING:  # the pool imports this module to rank its games
    from omni.policy.pool import Stakes

__all__ = [
    "CUP_KNOCKOUT_J",
    "NERFED_RANK",
    "POSTSEASON_J",
    "PRESEASON_MATINEE_F",
    "PRESEASON_STAGES",
    "PreseasonNerf",
    "buff",
    "in_postseason",
    "in_preseason",
    "nerf",
]

# The stages the nerf counts as the preseason: MLB's spring training and its exhibitions.
PRESEASON_STAGES = frozenset({SeasonStage.PRESEASON, SeasonStage.EXHIBITION})
NERFED_RANK = 2  # the rank a first favorite counts as in the preseason: a second favorite's
# A preseason matinee's F: the matinee-to-primetime ratio (F = 1 to 2.5), so the step down from a matinee is the step
# from a primetime game down to a matinee.
PRESEASON_MATINEE_F = 1.0 / 2.5
# The postseason buff's J: what a game's stage adds to its stakes, before `AllocationPolicy.stage_weight` weighs it.
POSTSEASON_J = 1.0  # a confirmed postseason game
CUP_KNOCKOUT_J = 0.5  # an NBA Cup knockout game


class PreseasonNerf(StrEnumMixin, str, Enum):
    """What the preseason nerf made of a game in the preseason: the tier one below its ranking's."""

    SECOND_FAVORITE = "second favorite"  # a first favorite, counted as a second: still in the favorite floor
    MATINEE = "matinee"  # a second or lower favorite, or a primetime game: a favorite in no respect
    PRESEASON_MATINEE = "preseason matinee"  # a matinee, weighed at `PRESEASON_MATINEE_F`

    @property
    def rank(self) -> int | None:
        """The favorite rank the game counts as now: a second favorite's, or None, as no favorite."""
        return NERFED_RANK if self is PreseasonNerf.SECOND_FAVORITE else None


def in_preseason(contest: Contest) -> bool:
    """Whether the schedule files ``contest`` in the preseason (`PRESEASON_STAGES`); an unknown stage isn't."""
    return contest.stage in PRESEASON_STAGES


def nerf(contest: Contest, rank: int | None, *, on: bool) -> PreseasonNerf | None:
    """What the preseason nerf makes of ``contest``, ranked ``rank`` (its better team's or its primetime slot's; None
    when nothing ranks it): one tier down when the nerf is ``on`` and the game is in the preseason. None when it
    moves nothing."""
    if not on or not in_preseason(contest):
        return None
    if rank is None:
        return PreseasonNerf.PRESEASON_MATINEE
    return PreseasonNerf.SECOND_FAVORITE if rank == 1 else PreseasonNerf.MATINEE


def in_postseason(contest: Contest) -> bool:
    """Whether the schedule files ``contest`` in the postseason; an unknown stage isn't."""
    return contest.stage is SeasonStage.POSTSEASON


def buff(stakes: Stakes, *, on: bool) -> float:
    """The postseason buff: ``J``, what a game's stage adds to its stakes. A confirmed postseason game's
    `POSTSEASON_J`, an NBA Cup knockout's `CUP_KNOCKOUT_J`, else 0; 0 for every game when the buff isn't ``on``."""
    if not on:
        return 0.0
    return POSTSEASON_J if stakes.postseason else CUP_KNOCKOUT_J if stakes.cup_knockout else 0.0
