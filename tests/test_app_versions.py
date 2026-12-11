"""What a run decides with: the settings' digest, the versions line, and when the trace writes it."""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from omni.app.quota import BalldontliePlan

from omni.app import __main__ as mlb_app
from omni.app import football as nfl_app
from omni.app.trace import DecisionTracer
from omni.models.permissions import Capability, ModelId, ModelLifecycle
from omni.models.registry import LoadedModel, LoadRefused, Refusal, load
from omni.app.versions import (
    CONFIG_SCHEMA,
    DecisionConfig,
    ModelVersion,
    PolicyName,
    ShadowVersion,
    SourceRevision,
    Versions,
    read_source_revision,
)
from omni.core.enum import League, PanelProfile
from omni.domain.rules import RULES
from omni.policy.names import SUPERSEDED
from omni.policy.settings import BOARD_POLICIES
from omni.preferences.favorites import AppliedMigration, ConfigMigration, Favorites
from omni.providers.nflmeta import PlayFeedPace
from omni.renderers.text_lane import ScrollSpeed
from omni.tower.director import v5_rules

COMMIT = SourceRevision("7518dd6")
MLB_BASE = ["--profile", "quad_128x64", "--emulated", "--favorite", "mlb:ATL", "--favorite", "mlb:COL"]
NFL_BASE = ["--profile", "quad_128x64", "--teams", "PIT,CIN", "--sink-command", "ssh omni-board sudo python3 sink.py"]


def _mlb(*flags: str) -> Versions:
    return mlb_app._versions(mlb_app._parse_args([*MLB_BASE, *flags]), COMMIT)


def _nfl(*flags: str, base: Sequence[str] = NFL_BASE) -> Versions:
    return nfl_app._versions(nfl_app._parse_args([*base, *flags]), COMMIT)


# --- the digest -------------------------------------------------------------------------------------------


def test_a_configuration_s_digest_is_its_canonical_rendering_hashed_and_the_same_every_time() -> None:
    config = DecisionConfig(
        profile=PanelProfile.QUAD_128X64,
        delay=timedelta(seconds=45),
        favorites=Favorites({League.MLB: ("ATL", "COL"), League.NFL: ("CAR",)}),
        turn=timedelta(seconds=12),
        timezone=ZoneInfo("America/Denver"),
        meter=True,
        odds=False,
        scroll_speed=ScrollSpeed.MEDIUM,
        halftime_hold=timedelta(minutes=13),
        play_feed=PlayFeedPace.EVERY_POLL,
        meter_lag=timedelta(seconds=7.5),
    )
    assert config.canonical() == (
        "delay=45s;favorites=mlb:ATL,mlb:COL,nfl:CAR;halftime_hold=780s;meter=on;meter_lag=7.5s;odds=off;"
        "play_feed=every-poll;profile=quad_128x64;scroll_speed=medium;timezone=America/Denver;turn=12s"
    )
    assert config.digest == "e3b7afa83181"  # sha256 of the line above, its first 12 hex
    assert config.line() == f"config e3b7afa83181: {config.canonical()}"
    rebuilt = DecisionConfig(**{name: getattr(config, name) for name in DecisionConfig.__dataclass_fields__})
    assert rebuilt.digest == config.digest


def test_a_setting_a_runner_doesn_t_have_is_left_out_and_no_favorites_reads_none() -> None:
    bare = DecisionConfig(profile=PanelProfile.SINGLE_64X32, delay=timedelta(0), favorites=Favorites())
    assert bare.canonical() == "delay=0s;favorites=none;profile=single_64x32"


@pytest.mark.parametrize(
    "flags",
    [
        ["--profile", "stack_64x64"],
        ["--delay", "30"],
        ["--slot", "8"],
        ["--timezone", "America/Denver"],
        ["--no-meter"],
        ["--no-odds"],
        ["--scroll-speed", "medium"],
        ["--favorite", "nfl:CAR"],
        ["--board-policy", "3"],
        ["--board-policy", "1"],
        ["--mute", "nba"],
        ["--mute", "nfl:DAL"],
        ["--league-weight", "nfl=1.5"],
        ["--no-promotions"],
        ["--no-preseason-nerf"],
        ["--no-postseason-buff"],
        ["--nfl-delay", "30"],
    ],
)
def test_a_flag_that_changes_what_the_mlb_board_decides_changes_its_digest(flags: list[str]) -> None:
    assert _mlb(*flags).config.digest != _mlb().config.digest


def test_the_mlb_board_s_favorites_count_in_rank_order() -> None:
    swapped = ["--profile", "quad_128x64", "--favorite", "mlb:COL", "--favorite", "mlb:ATL"]
    assert mlb_app._versions(mlb_app._parse_args(swapped), COMMIT).config.digest != _mlb().config.digest


def test_where_the_mlb_board_draws_how_often_and_where_its_market_lives_don_t_change_its_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _mlb().config.digest
    monkeypatch.setenv("OMNI_CLOUD_URL", "https://example.invalid/market")
    without_emulator = [flag for flag in MLB_BASE if flag != "--emulated"]
    assert mlb_app._versions(mlb_app._parse_args(without_emulator), COMMIT).config.digest == before
    assert _mlb("--fps", "30").config.digest == before
    assert _mlb().config.digest == before


@pytest.mark.parametrize(
    "flags",
    [
        ["--profile", "single_64x32"],
        ["--delay", "20"],
        ["--meter-lag", "5"],
        ["--halftime-hold", "600"],
        ["--scroll-speed", "fast"],
        ["--timezone", "America/Chicago"],
        ["--play-feed", "every-poll"],
        ["--odds"],
    ],
)
def test_a_flag_that_changes_what_the_nfl_runner_decides_changes_its_digest(flags: list[str]) -> None:
    assert _nfl(*flags).config.digest != _nfl().config.digest


def test_the_nfl_runner_s_display_recording_frame_rate_and_game_don_t_change_its_digest() -> None:
    before = _nfl().config.digest
    assert _nfl("--sink-command", "cat").config.digest == before  # another host, another command
    emulated = ["--profile", "quad_128x64", "--teams", "PIT,CIN", "--emulated"]
    assert _nfl(base=emulated).config.digest == before
    assert _nfl("--record", "--fps", "4").config.digest == before
    other_game = ["--profile", "quad_128x64", "--teams", "LAC,BAL", "--sink-command", "cat"]
    assert _nfl(base=other_game).config.digest == before  # the game followed is the input, not a setting


def test_the_nfl_runner_s_digest_is_of_the_settings_in_effect() -> None:
    """A halftime hold given as the default is the default."""
    assert _nfl("--halftime-hold", "780").config == _nfl().config
    assert _nfl().config.halftime_hold == timedelta(minutes=13)


# --- the versions line ------------------------------------------------------------------------------------


def test_the_mlb_board_names_its_policy_rules_commit_and_settings() -> None:
    versions = _mlb()
    assert versions.policy is PolicyName.BOARD_V4 and versions.rules is RULES and versions.schema is CONFIG_SCHEMA
    assert versions.line() == (
        f"versions: policy omni-board-policy/4 | config omni-config/1 {versions.config.digest}"
        " | rules omni-rules/2026.1 | models none | source 7518dd6 | migrations none"
    )
    assert _mlb("--board-policy", "3").policy is PolicyName.BOARD_V3  # the run's policy is the one its settings chose
    assert _mlb("--board-policy", "1").policy is PolicyName.BOARD_V1


def test_by_default_the_board_runs_policy_4_with_the_meter_on_and_names_policy_5_in_shadow_and_its_model() -> None:
    args = mlb_app._parse_args(MLB_BASE)
    said: list[str] = []
    models = mlb_app._shadow_models(args.shadow_model, say=said.append)
    shadow, _ = mlb_app._shadow_policy(args, models, None, say=said.append)
    versions = mlb_app._versions(args, COMMIT, models, shadow)
    assert versions.header() == (
        f"versions: policy omni-board-policy/4 | config omni-config/1 {versions.config.digest}"
        " | rules omni-rules/2026.1 | models NFL wp-fastr-2.1.0@f833d26ff10b [shadow:td-ref] manifest cd285638f9a4"
        " | shadow omni-board-policy/5 over omni-board-policy/4"
    )
    canonical = versions.config.canonical()
    assert "meter=on;" in canonical and "policy=omni-board-policy/4;" in canonical
    assert _mlb("--no-meter").config.canonical() == canonical.replace("meter=on;", "meter=off;")


def test_the_retired_policy_2_flag_decides_as_policy_3_and_its_versions_line_records_the_reading() -> None:
    retired, current = _mlb("--board-policy", "2"), _mlb("--board-policy", "3")
    assert retired.policy is PolicyName.BOARD_V3 and retired.config == current.config
    assert retired.header() == current.header() and retired.header().startswith(
        "versions: policy omni-board-policy/3 |"
    )
    assert retired.line().endswith(" | migrations board_policy_2_is_3(2->3)")
    assert current.line().endswith(" | migrations none")


def test_a_header_written_under_the_retired_policy_2_still_reads_back_as_its_name_and_names_its_successor() -> None:
    header = "versions: policy omni-board-policy/2 | config omni-config/1 c64466b01010 | rules omni-rules/2026.1"
    policy = PolicyName(header.split(" | ")[0].removeprefix("versions: policy "))
    assert policy is PolicyName.BOARD_V2 and SUPERSEDED[policy] is PolicyName.BOARD_V3
    assert not set(SUPERSEDED) & set(BOARD_POLICIES)  # read back, but no run decides under it


def test_the_mlb_board_s_settings_render_the_board_policy_s_own() -> None:
    flags = ["--mute", "nfl:dal", "--mute", "nba", "--league-weight", "nfl=1.5", "--no-promotions", "--nfl-delay", "30"]
    canonical = _mlb(*flags, "--no-preseason-nerf", "--no-postseason-buff").config.canonical()
    assert canonical == (
        "delay=45s;favorites=mlb:ATL,mlb:COL;league_weights=nfl=1.5;meter=on;mutes=nba,nfl:DAL;nfl_delay=30s;odds=on;"
        "policy=omni-board-policy/4;postseason_buff=off;preseason_nerf=off;profile=quad_128x64;promotions=off;"
        "scroll_speed=slow;takeover_cap=30s;timezone=America/New_York;turn=12s"
    )
    default = _mlb().config.canonical()
    assert "league_weights=none;" in default and "mutes=none;" in default
    # Each season-stage setting is on unless turned off, and said either way.
    assert "postseason_buff=on;preseason_nerf=on;" in default


def test_the_preseason_nerf_is_on_unless_turned_off_and_said_as_given() -> None:
    assert mlb_app._parse_args(MLB_BASE).settings.preseason_nerf is True
    assert mlb_app._parse_args([*MLB_BASE, "--no-preseason-nerf"]).settings.preseason_nerf is False
    assert _mlb("--preseason-nerf").config == _mlb().config  # given as its default, it's the default
    assert _mlb("--no-preseason-nerf", "--preseason-nerf").config == _mlb().config  # the last one given stands


def test_the_postseason_buff_is_on_unless_turned_off_and_said_as_given() -> None:
    assert mlb_app._parse_args(MLB_BASE).settings.postseason_buff is True
    off = mlb_app._parse_args([*MLB_BASE, "--no-postseason-buff"]).settings
    assert off.postseason_buff is False and off.preseason_nerf is True  # the twins are set apart
    assert _mlb("--postseason-buff").config == _mlb().config  # given as its default, it's the default
    assert _mlb("--no-postseason-buff", "--postseason-buff").config == _mlb().config  # the last one given stands
    assert _mlb("--no-postseason-buff").config.digest != _mlb("--no-preseason-nerf").config.digest


def test_nba_s_delay_tier_and_period_style_render_only_on_a_board_that_runs_nba() -> None:
    nba = DecisionConfig(
        profile=PanelProfile.QUAD_128X64,
        delay=timedelta(0),
        nba_delay=timedelta(seconds=20),
        nba_plan=BalldontliePlan.ALL_STAR,
    )
    assert nba.canonical() == "delay=0s;nba_delay=20s;nba_plan=all-star;profile=quad_128x64"
    assert "nba_" not in _mlb().config.canonical()
    assert "nba_" not in _mlb("--nba-delay", "20").config.canonical()  # no NBA on the board: no NBA settings
    board = _mlb("--leagues", "mlb,nba", "--nba-delay", "20", "--balldontlie-plan", "all-star").config.canonical()
    assert "nba_delay=20s;nba_period=ordinal;nba_plan=all-star;" in board  # words for the period, unless told
    pips = _mlb("--leagues", "mlb,nba", "--nba-period", "pips").config
    assert "nba_period=pips;" in pips.canonical() and pips.digest != _mlb("--leagues", "mlb,nba").config.digest


def test_a_board_policy_setting_given_as_its_default_is_the_default() -> None:
    assert _mlb("--board-policy", "4", "--league-weight", "mlb=1", "--meter").config == _mlb().config


def test_a_bare_favorite_is_the_same_setting_and_its_migration_is_recorded_with_the_entry_as_given(
    capsys: pytest.CaptureFixture[str],
) -> None:
    bare = mlb_app._versions(mlb_app._parse_args(["--profile", "quad_128x64", "--favorite", "atl"]), COMMIT)
    qualified = mlb_app._versions(mlb_app._parse_args(["--profile", "quad_128x64", "--favorite", "mlb:ATL"]), COMMIT)
    assert bare.config == qualified.config
    assert bare.migrations == (
        AppliedMigration(ConfigMigration.BARE_FAVORITE_IS_MLB, original="atl", migrated="mlb:ATL"),
    )
    assert qualified.migrations == ()
    assert bare.line().endswith(" | migrations bare_favorite_is_mlb(atl->mlb:ATL)")
    assert capsys.readouterr().out == "omni.app: --favorite atl read as mlb:ATL (a team without a league is MLB's)\n"


def test_the_nfl_runner_names_its_own_policy() -> None:
    versions = _nfl()
    assert versions.policy is PolicyName.NFL_SOLO_V1
    assert versions.config.canonical() == (
        "delay=0s;halftime_hold=780s;meter=off;meter_lag=15s;play_feed=on-change;profile=quad_128x64;"
        "scroll_speed=slow;timezone=America/New_York"
    )
    assert versions.line().endswith(" | source 7518dd6 | migrations none")


def _loaded_nfl_wp() -> ModelVersion:
    loaded = load(ModelId.NFL_WP_FASTR_2_1_0)
    assert isinstance(loaded, LoadedModel)
    return ModelVersion.of(loaded)


def test_a_replay_s_header_leaves_out_the_commit_and_the_migrations_and_names_each_model() -> None:
    shadow = _loaded_nfl_wp()
    candidate = dataclasses.replace(shadow, capability=Capability(lifecycle=ModelLifecycle.CANDIDATE))
    versions = Versions(
        policy=PolicyName.BOARD_V1,
        config=DecisionConfig(profile=PanelProfile.QUAD_128X64, delay=timedelta(0)),
        rules=RULES,
        models=(candidate, shadow),
        source=COMMIT,
    )
    digest = versions.config.digest
    assert versions.header() == (
        f"versions: policy omni-board-policy/1 | config omni-config/1 {digest} | rules omni-rules/2026.1"
        " | models NFL wp-fastr-2.1.0@f833d26ff10b [candidate] manifest cd285638f9a4,"
        " NFL wp-fastr-2.1.0@f833d26ff10b [shadow:td-ref] manifest cd285638f9a4"
    )
    assert str(SourceRevision(None)) == "unknown"


def test_a_shadow_model_is_checked_and_named_in_the_versions_line_and_changes_no_setting() -> None:
    said: list[str] = []
    args = mlb_app._parse_args([*MLB_BASE, "--shadow-model", "wp-fastr-2.1.0", "--shadow-model", "wp-fastr-2.1.0"])
    models = mlb_app._shadow_models(args.shadow_model, say=said.append)
    assert models == (_loaded_nfl_wp(),)  # named once, however often it's asked for
    assert said == [
        "omni.app: model NFL wp-fastr-2.1.0@f833d26ff10b [shadow:td-ref] manifest cd285638f9a4 checked, for shadow"
        " traces only: it changes no decision"
    ]
    versions = mlb_app._versions(args, COMMIT, models)
    shadowed = " | models NFL wp-fastr-2.1.0@f833d26ff10b [shadow:td-ref] manifest cd285638f9a4"
    assert versions.header().endswith(shadowed)
    assert versions.config == _mlb().config  # a shadow model isn't a setting that decides anything
    assert _mlb().header().endswith(" | models none")  # and without the flag, no model is named


def test_a_shadow_model_that_fails_its_checks_is_left_out_and_the_app_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    refused = LoadRefused(model=ModelId.NFL_WP_FASTR_2_1_0, reason=Refusal.DIGEST_MISMATCH, detail="x.bin altered")
    monkeypatch.setattr(mlb_app, "load", lambda model: refused)
    said: list[str] = []
    assert mlb_app._shadow_models(["wp-fastr-2.1.0"], say=said.append) == ()
    assert said == [f"omni.app: {refused}"] and "keeps its proxy" in said[0]


# --- the trace --------------------------------------------------------------------------------------------


def test_the_trace_writes_the_versions_at_startup_and_again_only_on_a_change() -> None:
    lines: list[str] = []
    tracer = DecisionTracer(lines.append)
    versions = _mlb()
    tracer.versions(versions)
    assert lines == [versions.line(), versions.config.line()]  # the rendering, so the digest reads back
    tracer.versions(_mlb())
    assert len(lines) == 2  # nothing changed
    newer = Versions(policy=versions.policy, config=versions.config, rules=versions.rules, source=SourceRevision("abc"))
    tracer.versions(newer)
    assert lines[2:] == [newer.line()]  # the commit moved, the settings didn't
    delayed = _mlb("--delay", "60")
    tracer.versions(delayed)
    assert lines[3:] == [delayed.line(), delayed.config.line()]


# --- the source revision ----------------------------------------------------------------------------------


def test_the_source_revision_is_the_checked_out_commit_or_unknown() -> None:
    asked: list[Sequence[str]] = []

    def git(command: Sequence[str]) -> str:
        asked.append(command)
        return "7518dd6\n"

    assert read_source_revision(Path("/repo"), run=git) == SourceRevision("7518dd6")
    assert asked == [["git", "-C", "/repo", "rev-parse", "--short", "HEAD"]]
    assert read_source_revision(Path("/repo"), run=lambda command: "") == SourceRevision(None)


@pytest.mark.parametrize("error", [OSError("no git"), subprocess.TimeoutExpired("git", 5)])
def test_a_source_revision_git_can_t_give_is_unknown(error: Exception) -> None:
    def git(command: Sequence[str]) -> str:
        raise error

    assert str(read_source_revision(Path("/repo"), run=git)) == "unknown"


# --- a policy in shadow -----------------------------------------------------------------------------------------

SHADOW_FLAGS = ["--shadow-model", "wp-fastr-2.1.0", "--shadow-policy", "5"]


@pytest.mark.parametrize("named", [[], ["--shadow-policy", "5"], SHADOW_FLAGS])
@pytest.mark.parametrize("board", ["4", "3"])
def test_policy_5_runs_in_shadow_over_a_ranked_board_unless_told_not_to_and_the_header_names_it_and_its_base_last(
    board: str, named: list[str]
) -> None:
    args = mlb_app._parse_args([*MLB_BASE, "--board-policy", board, *named])  # named or not, it's the same run
    said: list[str] = []
    models = mlb_app._shadow_models(args.shadow_model, say=said.append)
    assert models == (_loaded_nfl_wp(),)  # its model comes with it, once
    shadow, lens = mlb_app._shadow_policy(args, models, None, say=said.append)
    policy = PolicyName(f"omni-board-policy/{board}")
    assert shadow == v5_rules(policy) and lens is not None and lens.model is ModelId.NFL_WP_FASTR_2_1_0
    assert said[-1] == (
        f"omni.app: omni-board-policy/5 runs in shadow over {policy}, beside the board, for the trace alone: it"
        " decides nothing shown"
    )
    versions = mlb_app._versions(args, COMMIT, models, shadow)
    assert versions.policy is policy  # the board's own, unchanged
    assert versions.header().endswith(
        f"[shadow:td-ref] manifest cd285638f9a4 | shadow omni-board-policy/5 over {policy}"
    )
    off = mlb_app._parse_args([*MLB_BASE, "--board-policy", board, "--no-shadow"])
    assert off.shadow is None and off.shadow_model == []  # and no model loaded for it
    assert versions.config == mlb_app._versions(off, COMMIT).config  # a shadow isn't a setting the board decides by
    said.clear()
    assert mlb_app._shadow_policy(off, (), None, say=said.append) == (None, None)
    assert said == ["omni.app: omni-board-policy/5 isn't running in shadow: --no-shadow"]
    assert mlb_app._versions(off, COMMIT).header().endswith(" | models none")
    assert str(ShadowVersion(PolicyName.BOARD_V3)) == "omni-board-policy/3"


def test_under_policy_1_no_policy_runs_in_shadow_and_the_app_says_why() -> None:
    args = mlb_app._parse_args([*MLB_BASE, "--board-policy", "1"])
    assert args.shadow is None and args.shadow_model == []
    said: list[str] = []
    assert mlb_app._shadow_policy(args, (), None, say=said.append) == (None, None)
    assert said == [
        "omni.app: omni-board-policy/5 isn't running in shadow: it layers over policy 3 or 4, and the board runs"
        " omni-board-policy/1"
    ]


def test_policy_5_s_shadow_is_off_when_its_model_didn_t_load_and_the_app_starts_without_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refused = LoadRefused(model=ModelId.NFL_WP_FASTR_2_1_0, reason=Refusal.DIGEST_MISMATCH, detail="x.bin altered")
    monkeypatch.setattr(mlb_app, "load", lambda model: refused)
    args = mlb_app._parse_args([*MLB_BASE, "--board-policy", "4"])
    said: list[str] = []
    models = mlb_app._shadow_models(args.shadow_model, say=said.append)
    assert models == () and mlb_app._shadow_policy(args, models, None, say=said.append) == (None, None)
    assert said == [
        f"omni.app: {refused}",
        "omni.app: omni-board-policy/5 isn't running in shadow: its model didn't pass its checks",
    ]
    assert mlb_app._versions(args, COMMIT, models).header().endswith(" | models none")  # the board runs as ever


@pytest.mark.parametrize(
    "flags, error",
    [
        (["--board-policy", "5"], "invalid choice"),  # never a policy the board decides by
        (["--board-policy", "1", "--shadow-policy", "5"], "beside --board-policy 4 or 3"),
        (["--board-policy", "4", "--shadow-policy", "5", "--no-shadow"], "not allowed with argument --shadow-policy"),
        (["--board-policy", "3", "--shadow-policy", "4"], "invalid choice"),  # primetime is the board's, not a shadow
    ],
)
def test_policy_5_can_t_drive_the_board_and_runs_only_beside_policy_4_or_3(
    flags: list[str], error: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        mlb_app._parse_args([*MLB_BASE, *flags])
    assert error in capsys.readouterr().err
