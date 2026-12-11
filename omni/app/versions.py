"""What a run decides with: the board policy, the settings, the rules, the models and the code.

A decision can only be compared with another made under the same things, so every run names them in
one `Versions` record:
- **policy:** the board policy in force, by its published name (`PolicyName`);
- **config:** the settings that change what the board decides (`DecisionConfig`), under a schema version,
  as a short digest of their canonical rendering. The rendering itself is logged once at startup, so a
  digest can be read back. Keys, URLs, the display's command and the frame rate are left out: they change
  where things come from or go, not what is decided;
- **rules:** the version of the rule table (`omni.domain.rules`);
- **models:** each registered model the run loaded (`omni.models.registry`), by league and id, with its compiled
  artifact's digest, its effective capability and its manifest's digest: ``models NFL wp-fastr-2.1.0@f833d26ff10b
  [candidate] manifest cd285638f9a4``. A run that loads none, the default, reads ``models none``;
- **shadow:** a candidate policy run beside the board for the trace alone (``--shadow-policy 5``), named last on the
  header with the policy it layers over: ``| shadow omni-board-policy/5 over omni-board-policy/4``. A run without one
  leaves it off, so its line reads as it always has;
- **source:** the running code's git commit, or "unknown" when it can't be read;
- **migrations:** each older setting a run read as today's, with the entry as it was given.

The running MLB board's trace writes the record when the run starts and again only if it changes
(`omni.app.trace`), the NFL runner writes it through its log, and a replay's decisions open with its
header, which leaves out the code's commit (it changes every commit, and replay fixtures must not) and
the migrations (a replay is given its settings typed).

The record lives with the running app because its settings are the app's: favorites, the scroll speed, NBA's
period style, the play feed's pace, and the board policy's own (`omni.policy.settings`): which policy decides, the
mutes, the league weights, whether promotions may cut in, whether the preseason nerf drops a game in the preseason a
tier and whether the postseason buff weighs a postseason game's stakes. Replays build on the app the same way.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import timedelta
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from omni.core.enum import League, PanelProfile, StrEnumMixin
from omni.models.permissions import Capability, ModelId, Sha256
from omni.models.registry import LoadedModel
from omni.policy.names import PolicyName
from omni.domain.rules import RulesVersion
from omni.preferences.favorites import AppliedMigration, Favorites
from omni.providers.nflmeta import PlayFeedPace
from omni.renderers.period_style import PeriodStyle
from omni.renderers.text_lane import ScrollSpeed

if TYPE_CHECKING:  # the settings name their policies here, so only the type checker reads them back
    from omni.app.quota import BalldontliePlan
    from omni.policy.settings import Mutes

__all__ = [
    "CONFIG_SCHEMA",
    "ConfigSchema",
    "DecisionConfig",
    "ModelVersion",
    "PolicyName",
    "ShadowVersion",
    "SourceRevision",
    "Versions",
    "read_source_revision",
]

_DIGEST_LENGTH = 12  # hex characters of the sha256: plenty to tell a few configurations apart


class ConfigSchema(StrEnumMixin, str, Enum):
    """The version of `DecisionConfig`'s settings and their rendering."""

    V1 = "omni-config/1"


CONFIG_SCHEMA = ConfigSchema.V1  # the schema in force


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionConfig:
    """The settings that change what a board decides, as a run has them in effect.

    A setting the runner doesn't have stays None and is left out of the rendering, so adding one later
    leaves the digests of runs without it as they were.
    """

    profile: PanelProfile
    delay: timedelta  # the broadcast delay the board holds its feed back by
    favorites: Favorites | None = None  # in rank order
    turn: timedelta | None = None  # a rotation card's turn
    takeover_cap: timedelta | None = None  # takeover airtime back to back
    timezone: ZoneInfo | None = None  # the schedule's day and the board's clocks
    meter: bool | None = None  # the live win meter
    odds: bool | None = None  # sportsbook odds on the pregame card
    scroll_speed: ScrollSpeed | None = None
    halftime_hold: timedelta | None = None  # how long after halftime begins the feed isn't asked
    play_feed: PlayFeedPace | None = None
    meter_lag: timedelta | None = None  # how far the win meter trails the market
    policy: PolicyName | None = None  # the board policy the settings choose
    mutes: Mutes | None = None  # leagues and teams never shown
    league_weights: Mapping[League, float] | None = None  # each league's weight the user set; the rest weigh 1
    promotions: bool | None = None  # whether big moments elsewhere may cut in
    preseason_nerf: bool | None = None  # whether a game in the preseason drops one tier (`omni.policy.season_stage`)
    postseason_buff: bool | None = None  # whether a postseason game's stakes weigh (`omni.policy.season_stage`)
    nfl_delay: timedelta | None = None  # the broadcast delay NFL's games are held back by
    nba_delay: timedelta | None = None  # the broadcast delay NBA's games are held back by
    nba_plan: BalldontliePlan | None = None  # the BALLDONTLIE tier: whether NBA's cards have the players' lines
    nba_period: PeriodStyle | None = None  # how NBA's cards name the period: in words, or as pips

    def canonical(self) -> str:
        """The settings in force, sorted by name, e.g. ``delay=45s;favorites=mlb:ATL,mlb:COL;meter=off;...``."""
        settings = ((field.name, getattr(self, field.name)) for field in fields(self))
        return ";".join(f"{name}={_rendered(value)}" for name, value in sorted(settings) if value is not None)

    @property
    def digest(self) -> str:
        """A short sha256 of the canonical rendering: equal settings, equal digests."""
        return hashlib.sha256(self.canonical().encode("utf-8")).hexdigest()[:_DIGEST_LENGTH]

    def line(self) -> str:
        """The rendering a digest stands for, as a log line: ``config <digest>: <canonical>``."""
        return f"config {self.digest}: {self.canonical()}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelVersion:
    """A model a run loaded: its league and registry id, the digests of its compiled artifact and of its manifest,
    and its effective capability (its lifecycle and the uses granted to it)."""

    league: League
    model: ModelId
    artifact: Sha256
    manifest: Sha256
    capability: Capability

    @classmethod
    def of(cls, loaded: LoadedModel) -> ModelVersion:
        entry = loaded.entry
        return cls(
            league=entry.identity.league,
            model=entry.identity.model,
            artifact=loaded.artifact_sha256,
            manifest=loaded.manifest_sha256,
            capability=entry.permission,
        )

    def __str__(self) -> str:
        """``NFL wp-fastr-2.1.0@f833d26ff10b [candidate] manifest cd285638f9a4``."""
        return (
            f"{self.league.value.upper()} {self.model}@{self.artifact.short} [{self.capability}]"
            f" manifest {self.manifest.short}"
        )


@dataclass(frozen=True, slots=True)
class ShadowVersion:
    """A policy run in shadow beside the board, and the policy it layers over, if any."""

    policy: PolicyName
    base: PolicyName | None = None

    def __str__(self) -> str:
        """``omni-board-policy/5 over omni-board-policy/4``."""
        return f"{self.policy}" + (f" over {self.base}" if self.base is not None else "")


@dataclass(frozen=True, slots=True)
class SourceRevision:
    """The running code's git commit; None when it couldn't be read."""

    commit: str | None

    def __str__(self) -> str:
        return self.commit if self.commit is not None else "unknown"


@dataclass(frozen=True, slots=True, kw_only=True)
class Versions:
    """What a run decides with. Two runs that decide alike on the same input share all but `source`."""

    policy: PolicyName
    config: DecisionConfig
    rules: RulesVersion
    models: tuple[ModelVersion, ...] = ()
    shadow: ShadowVersion | None = None  # a candidate run beside the board, for the trace alone
    source: SourceRevision = SourceRevision(None)
    migrations: tuple[AppliedMigration, ...] = ()
    schema: ConfigSchema = CONFIG_SCHEMA

    def line(self) -> str:
        """The run's versions line: the header's, then the code's commit and the migrations applied."""
        migrations = ", ".join(_migration(each) for each in self.migrations) or "none"
        return f"{self.header()} | source {self.source} | migrations {migrations}"

    def header(self) -> str:
        """A replay's first line: policy, config schema and digest, rules and models, and a shadow beside the policy
        when one runs; nothing that changes with each commit."""
        models = ", ".join(str(model) for model in self.models) or "none"
        shadow = f" | shadow {self.shadow}" if self.shadow is not None else ""
        return (
            f"versions: policy {self.policy} | config {self.schema} {self.config.digest} | rules {self.rules}"
            f" | models {models}{shadow}"
        )


def read_source_revision(repo: Path, *, run: Callable[[Sequence[str]], str] | None = None) -> SourceRevision:
    """The commit checked out at ``repo``, read with ``git``; unknown if git can't say."""
    read = run if run is not None else _git
    try:
        commit = read(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"]).strip()
    except (OSError, subprocess.SubprocessError):
        return SourceRevision(None)
    return SourceRevision(commit or None)


def _git(command: Sequence[str]) -> str:  # pragma: no cover - runs git
    return subprocess.run(command, capture_output=True, text=True, timeout=5).stdout


def _rendered(value: bool | timedelta | Favorites | ZoneInfo | Enum | Mapping[League, float] | Mutes) -> str:
    """One setting as the canonical rendering writes it."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, timedelta):
        return f"{value.total_seconds():g}s"
    if isinstance(value, Favorites):
        return ",".join(f"{league}:{team}" for league, teams in value.ranked for team in teams) or "none"
    if isinstance(value, ZoneInfo):
        return value.key
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, Mapping):  # league weights, in the leagues' order
        return ",".join(f"{league}={value[league]:g}" for league in League if league in value) or "none"
    muted = [league.value for league in League if league in value.leagues]
    muted += [f"{league}:{team}" for league in League for team in sorted(value.teams.get(league, ()))]
    return ",".join(muted) or "none"


def _migration(applied: AppliedMigration) -> str:
    return f"{applied.migration}({applied.original}->{applied.migrated})"
