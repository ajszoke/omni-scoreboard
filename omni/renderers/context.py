"""RenderContext: the ambient render-time inputs a renderer draws against.

A renderer is a pure function of *what* to draw (the `ScoreboardCard`) and *where*
(the `Canvas`). Everything else it needs — the panel profile, the render clock, and
a logo store — is ambient context that the orchestrator owns, not the card. Bundling
it here keeps the renderer contract stable: lifecycle cards grow what they need by
adding a field here, with **no change to any renderer signature or call site that
doesn't use the new field**.

`now` is the render clock. It lets a renderer derive *live* values — a pregame
first-pitch countdown, an "ago" stamp — from an otherwise stable card snapshot, so
the displayed value advances every tick without the card being rebuilt. It's right for a
time of day or a countdown to a wall time (a first pitch, a tip), but not for a span: a step of
the wall clock moves it.

`monotonic` is the same moment on the monotonic clock, for a renderer that shows how far a span
has run (a held frame's wait), which no step of the wall clock may move. None where the caller
has no clock reading (a still preview, a test that doesn't care), and such a span reads as unknown.

`logos` is the optional tile store. When present a renderer blits the team logo;
when absent (a unit test that doesn't care, a profile too small to fit one) it falls
back to a plain color bar — so adding it broke no existing call site.

`timezone` is the zone a clock on the board reads in. The render clock itself runs in UTC, so a
renderer showing a time of day converts through this; None falls back to the render clock's own zone.

`contrast` is the hardware-tunable legibility policy (the WCAG floor a dim brand color
is value-lifted to, and the clash distance two tiles must keep). It defaults to
`DEFAULT_CONTRAST_POLICY`; a device tunes it per sink.

`period_style` is how a basketball card names the period beside its clock: in words (the
default) or as quarter pips.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo

from omni.core.clock import MonotonicTime
from omni.core.enum import PanelProfile
from omni.renderers.image import LogoStore
from omni.renderers.period_style import PeriodStyle
from omni.renderers.text_lane import Marquee
from omni.renderers.visual_treatment import DEFAULT_CONTRAST_POLICY, VisualContrastPolicy

__all__ = ["RenderContext"]


@dataclass(frozen=True, slots=True, kw_only=True)
class RenderContext:
    """Immutable render-time context handed to a renderer alongside the card and canvas."""

    profile: PanelProfile
    now: datetime  # render time; renderers derive live values (e.g. countdowns) from this
    monotonic: MonotonicTime | None = None  # the render time on the monotonic clock, to measure a span against
    logos: LogoStore | None = None  # ambient tile store; None -> renderers fall back to a color bar
    contrast: VisualContrastPolicy = DEFAULT_CONTRAST_POLICY  # hw-tunable legibility floor + clash threshold
    timezone: tzinfo | None = None  # the zone board clocks read in; None -> the render clock's own zone
    marquee: Marquee = Marquee()  # how this board's scrolling lines move, and when each went up
    period_style: PeriodStyle = PeriodStyle.ORDINAL  # a basketball card's period: in words, or as pips

    def __post_init__(self) -> None:
        if self.now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
