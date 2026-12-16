#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["matplotlib>=3.8"]
# ///

"""Plot API-equivalent USD from the Vorssaint 3.4.6 usage cache."""

import argparse
import math
import re
import struct
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from os import fstat
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from matplotlib import pyplot as plt
from matplotlib.axes import Axes
from matplotlib.backend_bases import LocationEvent, MouseEvent
from matplotlib.colors import to_hex
from matplotlib.figure import Figure
from matplotlib.offsetbox import AnnotationBbox, DrawingArea, HPacker, TextArea, VPacker
from matplotlib.patches import Patch, Rectangle
from matplotlib.ticker import StrMethodFormatter


BAR_WIDTH = 0.8
MAX_BUCKETS = 10_000
UNIT_NAMES = {"s": "second", "m": "minute", "h": "hour", "d": "day", "w": "week"}
SECONDS_PER_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
PROVIDER_NAMES = {
    "claude": "Claude", "codex": "Codex", "copilot": "GitHub Copilot", "cursor": "Cursor",
}
TOKEN_HATCH = "///"
REQUEST_HATCH = "..."


@dataclass(frozen=True, slots=True)
class _Record:
    provider: str
    timestamp: float
    session: int
    requests: int
    tokens: int
    cost: float | None
    aggregate: bool


class _Archive:
    """Read the records section of a version 8 VAUA cache."""

    def __init__(self, data: bytes) -> None:
        if data[:4] != b"VAUA" or len(data) < 13:
            raise ValueError("Expected a Vorssaint VAUA usage cache")
        self._data = memoryview(data)[4:-8]
        self._offset = 0
        version = self._varint()
        if version != 16:  # Zigzag encoding of version 8.
            raise ValueError("Unsupported usage cache format. This script reads version 8")
        self._strings = [self._take(self._varint()) for _ in self._count()]
        self._varint()  # App build string index.
        self.providers = {self._string() for _ in self._count()}

    def _take(self, size: int) -> memoryview:
        stop = self._offset + size
        if stop > len(self._data):
            raise ValueError("Truncated usage cache")
        part = self._data[self._offset:stop]
        self._offset = stop
        return part

    def _varint(self) -> int:
        value = 0
        for shift in range(0, 64, 7):
            if self._offset == len(self._data):
                break
            byte = self._data[self._offset]
            self._offset += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80 and value < 1 << 64:
                return value
        raise ValueError("Invalid integer in usage cache")

    def _count(self) -> range:
        count = self._varint()
        if count > len(self._data) - self._offset:
            raise ValueError("Invalid count in usage cache")
        return range(count)

    def _flag(self) -> bool:
        flag = self._take(1)[0]
        if flag not in (0, 1):
            raise ValueError("Invalid flag in usage cache")
        return bool(flag)

    def _string(self) -> str:
        return bytes(self._strings[self._varint()]).decode("utf-8")

    def _float(self) -> float:
        (value,) = struct.unpack("<d", self._take(8))
        if not math.isfinite(value):
            raise ValueError("Invalid floating-point value in usage cache")
        return value

    def _skip_integers(self, count: int) -> None:
        for _ in range(count):
            self._varint()

    def _amount(self) -> int:
        raw = self._varint()
        if raw & 1:
            raise ValueError("Negative token or request count in usage cache")
        return raw >> 1

    def records(self) -> Iterator[_Record]:
        """Yield the usage and cost stored with each timestamp."""
        mac_epoch = datetime(2001, 1, 1, tzinfo=ZoneInfo("UTC")).timestamp()
        for _ in self._count():
            self._varint()  # Deduplication key.
            provider = self._string()
            timestamp = mac_epoch + self._float()
            self._skip_integers(2)  # Model and project.
            session = self._varint()
            requests = self._amount()
            tokens = sum(self._amount() for _ in range(4))
            self._varint()  # Reasoning tokens are already part of output.
            cost = self._float() if self._flag() else None
            if cost is not None and cost < 0:
                raise ValueError("Negative cost in usage cache")
            self._take(8)  # Cache savings.
            if not self._flag():
                self._skip_integers(5)  # Separate billable counters.
            aggregate = self._flag()
            self._varint()  # Long cache writes.
            self._take(4)  # Service tier and three pricing flags.
            self._varint()  # Web searches.
            self._skip_integers(len(self._count()))  # Source file references.
            yield _Record(provider, timestamp, session, requests, tokens, cost, aggregate)


@dataclass(frozen=True)
class _Duration:
    amount: int
    unit: str

    @property
    def step(self) -> timedelta:
        return timedelta(seconds=self.amount * SECONDS_PER_UNIT[self.unit])

    @property
    def is_calendar(self) -> bool:
        return self.unit in ("d", "w")

    def lookback_start(self, end: datetime) -> datetime:
        if not self.is_calendar:
            return datetime.fromtimestamp(end.timestamp() - self.step.total_seconds(), end.tzinfo)
        day = end.date()
        if self.unit == "w":
            day -= timedelta(days=day.weekday(), weeks=self.amount - 1)
        else:
            day -= timedelta(days=self.amount - 1)
        return datetime.combine(day, time.min, end.tzinfo)


def _parse_duration(text: str) -> _Duration:
    aliases = {"hour": "1h", "day": "1d", "week": "1w"}
    match = re.fullmatch(r"([1-9][0-9]*)([smhdw])", aliases.get(text, text))
    if match is None:
        raise argparse.ArgumentTypeError("use a positive duration such as 45m, 6h, 7d, or 2w")
    try:
        duration = _Duration(int(match[1]), match[2])
        _ = duration.step
    except (ValueError, OverflowError) as exc:
        raise argparse.ArgumentTypeError("duration is too large") from exc
    return duration


@dataclass(frozen=True)
class _Window:
    starts: list[datetime]
    end: datetime
    bucket: _Duration
    clipped_start: bool


def _make_window(lookback: _Duration, bucket: _Duration, end: datetime) -> _Window:
    start = lookback.lookback_start(end)
    if not bucket.is_calendar and bucket.step % timedelta(days=1) == timedelta(0):
        bucket = _Duration(bucket.step.days, "d")
    ticks = _bucket_starts(start, end, bucket)
    start_stamp = start.timestamp()
    clipped_start = start_stamp not in ticks
    timestamps = sorted(ticks | {start_stamp})
    if len(timestamps) > MAX_BUCKETS:
        raise ValueError(f"More than {MAX_BUCKETS:,} bars. Choose a larger --bucket or shorter --range")
    return _Window([datetime.fromtimestamp(t, end.tzinfo) for t in timestamps], end, bucket,
                   clipped_start)


def _bucket_starts(start: datetime, end: datetime, bucket: _Duration) -> set[float]:
    zone = end.tzinfo
    wall_start, wall_end = (stamp.replace(tzinfo=None) for stamp in (start, end))
    anchor = datetime.combine(wall_start.date(), time.min)
    if bucket.unit == "w":
        anchor -= timedelta(days=anchor.weekday())
    step = bucket.step
    # A fall-back interval may reach wall times outside the two endpoint labels.
    padding = max(abs(stamp.replace(fold=0).utcoffset() - stamp.replace(fold=1).utcoffset())
                  for stamp in (start, end))
    first = (min(wall_start, wall_end) - padding - anchor) // step
    last = (max(wall_start, wall_end) + padding - anchor) // step
    if last - first > MAX_BUCKETS + 2 * (padding // step) + 2:
        raise ValueError(f"More than {MAX_BUCKETS:,} bars. Choose a larger --bucket or shorter --range")
    first_stamp, last_stamp = start.timestamp(), end.timestamp()
    ticks = set()
    for i in range(first, last + 1):
        wall = anchor + i * step
        for fold in (0, 1):
            stamp = wall.replace(tzinfo=zone, fold=fold).timestamp()
            if (first_stamp <= stamp <= last_stamp and
                    datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) == wall):
                ticks.add(stamp)
    return ticks


@dataclass
class _DayUsage:
    requests: int = 0
    tokens: int = 0
    priced_tokens: int = 0
    usd: float = 0.0
    token_usd: float = 0.0

    def add(self, record: _Record) -> None:
        self.requests += record.requests
        self.tokens += record.tokens
        if record.cost is not None:
            self.usd += record.cost
            if record.tokens:
                self.priced_tokens += record.tokens
                self.token_usd += record.cost


@dataclass
class _BarUsage:
    requests: int = 0
    tokens: int = 0
    usd: float = 0.0
    unpriced: int = 0
    tokens_without_cost: int = 0
    requests_without_tokens: int = 0
    token_estimate: float | None = None
    request_estimate: float | None = None
    tokens_without_estimate: int = 0
    requests_without_estimate: int = 0

    def add(self, record: _Record) -> None:
        self.requests += record.requests
        self.tokens += record.tokens
        if record.cost is None:
            self.unpriced += 1
            self.tokens_without_cost += record.tokens
        else:
            self.usd += record.cost


@dataclass
class _MissingUsage:
    tokens: int = 0
    requests: int = 0


@dataclass
class _CopilotSession:
    requests: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    usd: float = 0.0
    last_checkpoint: int = 0
    has_unpriced_tokens: bool = False

    def add(self, day: int, record: _Record) -> None:
        self.requests[day] += record.requests
        if record.tokens:
            if record.cost is None:
                self.has_unpriced_tokens = True
            else:
                self.usd += record.cost
                self.last_checkpoint = max(day, self.last_checkpoint)


def _copilot_request_rates(sessions: dict[int, _CopilotSession]) -> dict[int, float]:
    # Shutdown totals describe sessions. Compare them only with those sessions' requests.
    dollars: dict[int, float] = defaultdict(float)
    requests: dict[int, int] = defaultdict(int)
    for session in sessions.values():
        if not session.last_checkpoint or session.has_unpriced_tokens:
            continue
        counts = {day: count for day, count in session.requests.items()
                  if count and day <= session.last_checkpoint}
        if not counts:
            continue
        rate = session.usd / sum(counts.values())
        for day, count in counts.items():
            dollars[day] += rate * count
            requests[day] += count
    return {day: dollars[day] / count for day, count in requests.items()}


@dataclass
class _Values:
    providers: dict[str, list[_BarUsage]] = field(default_factory=dict)
    aggregate: int = 0
    records: int = 0


def _sum_window(archive: _Archive, window: _Window, providers: set[str]) -> _Values:
    values = _Values()
    end = window.end.timestamp()
    starts = [boundary.timestamp() for boundary in window.starts]
    days: dict[str, dict[int, _DayUsage]] = defaultdict(lambda: defaultdict(_DayUsage))
    missing: dict[str, dict[tuple[int, int], _MissingUsage]] = defaultdict(
        lambda: defaultdict(_MissingUsage),
    )
    amounts: dict[str, list[_BarUsage]] = defaultdict(lambda: [_BarUsage() for _ in starts])
    copilot_sessions: dict[int, _CopilotSession] = defaultdict(_CopilotSession)
    for record in archive.records():
        if record.provider not in providers or record.timestamp > end:
            continue
        day = datetime.fromtimestamp(record.timestamp, window.end.tzinfo).date().toordinal()
        days[record.provider][day].add(record)
        if record.provider == "copilot":
            copilot_sessions[record.session].add(day, record)
        if record.timestamp < starts[0]:
            continue
        index = bisect_right(starts, record.timestamp) - 1
        amounts[record.provider][index].add(record)
        values.records += 1
        values.aggregate += record.aggregate
        if record.cost is None and record.tokens:
            missing[record.provider][day, index].tokens += record.tokens
        if record.requests and not record.tokens and not record.cost:
            missing[record.provider][day, index].requests += record.requests
    values.providers = dict(amounts)
    for provider, gaps in missing.items():
        daily = days[provider]
        if provider == "copilot":
            request_rates = _copilot_request_rates(copilot_sessions)
        else:
            request_rates = {day: use.usd / use.requests for day, use in daily.items()
                             if use.priced_tokens and use.requests}
        _estimate_missing(daily, gaps, amounts[provider], _NeighborRates(request_rates))
    return values


class _NeighborRates:
    def __init__(self, rates: dict[int, float]) -> None:
        self.rates = rates
        self.days = sorted(rates)

    def estimate(self, day: int) -> float | None:
        before = bisect_left(self.days, day)
        after = bisect_right(self.days, day)
        if before and after < len(self.days):
            left, right = self.days[before - 1], self.days[after]
            weight = (day - left) / (right - left)
            return self.rates[left] * (1 - weight) + self.rates[right] * weight
        if before:
            return self.rates[self.days[before - 1]]
        if after < len(self.days):
            return self.rates[self.days[after]]
        return None


def _estimate_missing(days: dict[int, _DayUsage], gaps: dict[tuple[int, int], _MissingUsage],
                      series: list[_BarUsage], request_rates: _NeighborRates) -> None:
    token_rates = _NeighborRates({day: use.token_usd / use.priced_tokens
                                  for day, use in days.items() if use.priced_tokens})
    for (day, index), missing in gaps.items():
        bar = series[index]
        if missing.tokens:
            rate = token_rates.estimate(day)
            if rate is None:
                bar.tokens_without_estimate += missing.tokens
            else:
                bar.token_estimate = (bar.token_estimate or 0) + missing.tokens * rate
        if not missing.requests:
            continue
        # Keep whole-day gaps in wider bars and detect gaps within shorter bars.
        day_use = days[day]
        if (day_use.tokens or day_use.usd) and (bar.tokens or bar.usd):
            continue
        bar.requests_without_tokens += missing.requests
        rate = request_rates.estimate(day)
        if rate is None:
            bar.requests_without_estimate += missing.requests
        else:
            bar.request_estimate = (bar.request_estimate or 0) + missing.requests * rate


def _plot(values: _Values, window: _Window, *, interactive: bool) -> Figure:
    colors = {"claude": "#c16d2c", "codex": "#296a9a", "copilot": "#8057a2",
              "cursor": "#23886e"}
    figure, axis = plt.subplots(
        num="Vorssaint API-equivalent cost", figsize=(11, 5.6),
        facecolor="white", layout="constrained",
    )
    providers = sorted(values.providers, key=lambda p: (-sum(b.usd for b in values.providers[p]), p))
    periods = range(len(window.starts))
    total = [0.0] * len(periods)
    for provider in providers:
        amounts = [b.usd for b in values.providers[provider]]
        label = f"{PROVIDER_NAMES.get(provider, provider)}  ${sum(amounts):,.2f}"
        bars = axis.bar(periods, amounts, width=BAR_WIDTH, bottom=total,
                        label=label, color=colors.get(provider))
        colors[provider] = to_hex(bars.patches[0].get_facecolor())
        total = [previous + cost for previous, cost in zip(total, amounts)]
    tops, keys = _draw_estimates(axis, values, providers, colors, total)
    _format_plot(axis, values, window, total, tops, keys)
    if interactive and providers:
        _enable_hover(figure, axis, window, values, providers, colors, tops)
    return figure


def _draw_estimates(axis: Axes, values: _Values, providers: list[str], colors: dict[str, str],
                    total: list[float]) -> tuple[list[float], list[Patch]]:
    stack = total.copy()
    keys = []
    for attr, hatch, label in (
        ("token_estimate", TOKEN_HATCH, "Estimated from tokens"),
        ("request_estimate", REQUEST_HATCH, "Estimated from requests"),
    ):
        shown = False
        for provider in providers:
            amounts = [(i, amount) for i, bar in enumerate(values.providers[provider])
                       if (amount := getattr(bar, attr))]
            if not amounts:
                continue
            axis.bar([i for i, _ in amounts], [usd for _, usd in amounts], width=BAR_WIDTH,
                     bottom=[stack[i] for i, _ in amounts], facecolor="white",
                     edgecolor=colors[provider], linewidth=0.9, hatch=hatch)
            for i, usd in amounts:
                stack[i] += usd
            shown = True
        if shown:
            keys.append(Patch(facecolor="white", edgecolor="#475569", hatch=hatch, label=label))
    return stack, keys


def _hover_heading(window: _Window, index: int) -> tuple[str, str, bool]:
    start = window.starts[index]
    last = index == len(window.starts) - 1
    end = window.end if last else window.starts[index + 1]
    partial = last or (index == 0 and window.clipped_start)
    last_date = end.date()
    if window.bucket.is_calendar and end.time() == time.min and end.date() > start.date():
        last_date -= timedelta(days=1)
    fmt = "%a, %b %d" if start.year == last_date.year else "%b %d, %Y"
    title = start.strftime(fmt)
    if start.date() != last_date:
        title += " – " + last_date.strftime(fmt)
    times = ""
    if not window.bucket.is_calendar:
        clock = "%H:%M:%S" if window.bucket.unit == "s" else "%H:%M"
        if start.utcoffset() != end.utcoffset() or start.fold or end.fold:
            clock += " %Z"
        times = f"{start:{clock}} – {end:{clock}}"
    return title, times, partial


def _hover_box(window: _Window, index: int, values: _Values, providers: list[str],
               colors: dict[str, str]) -> VPacker:
    title, times, partial = _hover_heading(window, index)
    text_style = {"color": "#182333", "size": 9}
    heading = [TextArea(title, textprops={**text_style, "weight": "bold", "size": 10})]
    detail = "  ·  ".join(part for part in (times, "Partial period" if partial else "") if part)
    muted = {**text_style, "color": "#475569"}
    if detail:
        heading.append(TextArea(detail, textprops=muted))
    entries = [(provider, values.providers[provider][index]) for provider in providers]
    rows = [_usage_row(TextArea("Provider", textprops=muted), "Saved USD",
                       "Estimate", muted)]
    for provider, usage in entries:
        swatch = DrawingArea(9, 9)
        swatch.add_artist(Rectangle((0, 1), 8, 8, color=colors[provider], linewidth=0))
        name = TextArea(PROVIDER_NAMES.get(provider, provider), textprops=text_style)
        label = HPacker(children=[swatch, name], align="center", pad=0, sep=5)
        rows.append(_usage_row(label, f"${usage.usd:,.2f}",
                               _estimate_cell(usage, colors[provider], text_style), text_style))
    bold = {**text_style, "weight": "bold"}
    recorded = sum(usage.usd for _, usage in entries)
    rows.append(_usage_row(TextArea("Recorded total", textprops=bold), f"${recorded:,.2f}",
                           "-", bold))
    sections = [VPacker(children=heading, align="left", pad=0, sep=3),
                VPacker(children=rows, align="left", pad=0, sep=4)]
    notes = _usage_notes(entries, muted)
    if notes:
        sections.append(VPacker(children=notes, align="left", pad=0, sep=3))
    return VPacker(children=sections, align="left", pad=0, sep=9)


def _usage_row(label: HPacker | TextArea, usd: str, estimate: str | VPacker,
               style: dict[str, str | int]) -> HPacker:
    estimate_box = TextArea(estimate, textprops=style) if isinstance(estimate, str) else estimate
    columns = [VPacker(children=[box], width=width, align=align, pad=0, sep=0)
               for box, width, align in (
                   (label, 125, "left"),
                   (TextArea(usd, textprops=style), 72, "right"),
                   (estimate_box, 128, "right"),
               )]
    return HPacker(children=columns, align="center", pad=0, sep=16)


def _estimate_cell(usage: _BarUsage, color: str, style: dict[str, str | int]) -> str | VPacker:
    rows = []
    for usd, hatch in ((usage.token_estimate, TOKEN_HATCH),
                       (usage.request_estimate, REQUEST_HATCH)):
        if usd is None:
            continue
        icon = DrawingArea(13, 10)
        icon.add_artist(Rectangle((0, 1), 12, 8, facecolor="white", edgecolor=color,
                                  hatch=hatch, linewidth=0.8))
        amount = TextArea(f"~${usd:,.2f}", textprops=style)
        rows.append(HPacker(children=[amount, icon], align="center", pad=0, sep=5))
    if rows:
        return VPacker(children=rows, align="right", pad=0, sep=3)
    return "Unavailable" if usage.unpriced or usage.requests_without_tokens else "-"


def _usage_notes(entries: list[tuple[str, _BarUsage]],
                 muted: dict[str, str | int]) -> list[TextArea]:
    notes = []
    tokens = sum(b.tokens_without_cost for _, b in entries)
    requests = sum(b.requests_without_tokens for _, b in entries)
    unpriced = sum(b.unpriced for _, b in entries)
    missing_tokens = sum(b.tokens_without_estimate for _, b in entries)
    missing_requests = sum(b.requests_without_estimate for _, b in entries)
    for amount, label in ((tokens, "tokens without saved prices"),
                          (requests, "requests without token totals"),
                          (unpriced if not tokens else 0, "unpriced records"),
                          (missing_tokens, "tokens without an estimate"),
                          (missing_requests, "requests without an estimate")):
        if amount:
            notes.append(TextArea(f"{amount:,} {label}", textprops=muted))
    return notes


def _enable_hover(figure: Figure, axis: Axes, window: _Window, values: _Values,
                  providers: list[str], colors: dict[str, str], total: list[float]) -> None:
    hint = None
    displayed = None

    def hide(_event: LocationEvent) -> None:
        if hint is not None and hint.get_visible():
            hint.set_visible(False)
            figure.canvas.draw_idle()

    def move(event: MouseEvent) -> None:
        nonlocal hint, displayed
        if event.inaxes is not axis or event.xdata is None or event.ydata is None:
            hide(event)
            return
        index = round(event.xdata)
        if not 0 <= index < len(total) or abs(event.xdata - index) > BAR_WIDTH / 2:
            hide(event)
            return
        top = axis.transData.transform((index, total[index]))[1]
        bottom = axis.transData.transform((index, 0))[1]
        if not bottom - 5 <= event.y <= top + 5:
            hide(event)
            return
        left = event.x > figure.bbox.xmax / 2
        below = event.y > figure.bbox.ymax / 2
        key = (index, left, below)
        if hint is None or key != displayed:
            if hint is not None:
                hint.remove()
            content = _hover_box(window, index, values, providers, colors)
            hint = AnnotationBbox(
                content, (event.xdata, event.ydata),
                xybox=(-10 if left else 10, -10 if below else 10),
                boxcoords="offset points", box_alignment=(int(left), int(below)),
                bboxprops={"boxstyle": "round,pad=0.55", "fc": "white", "ec": "#77818a"},
                zorder=10,
            )
            hint.set_in_layout(False)
            axis.add_artist(hint)
            displayed = key
        hint.xy = (event.xdata, event.ydata)
        hint.set_visible(True)
        figure.canvas.draw_idle()

    figure.canvas.mpl_connect("motion_notify_event", move)
    figure.canvas.mpl_connect("axes_leave_event", hide)


def _format_plot(axis: Axes, values: _Values, window: _Window, total: list[float],
                 tops: list[float], keys: list[Patch]) -> None:
    ticks, labels = _axis_ticks(window)
    axis.set_xticks(ticks, labels)
    axis.set_xlim(-0.6, len(window.starts) - 0.4)
    axis.set_ylim(0, max(tops) * 1.15 or 1)
    axis.yaxis.set_major_formatter(StrMethodFormatter("${x:,.2f}"))
    axis.set_axisbelow(True)
    axis.grid(axis="y", color="#e3e8ed")
    axis.spines[["top", "right", "left"]].set_visible(False)
    _mark_missing(axis, values, tops)
    handles, labels = axis.get_legend_handles_labels()
    if values.records:
        axis.legend(handles + keys, labels + [key.get_label() for key in keys],
                    loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False)
    else:
        axis.text(0.5, 0.5, "No cached usage in this window", transform=axis.transAxes,
                  ha="center", va="center")
    unit = UNIT_NAMES[window.bucket.unit]
    time_label = f"{window.bucket.amount}-{unit} block"
    if window.bucket.amount == 1:
        time_label = "week starting Monday" if window.bucket.unit == "w" else unit
    axis.set_title(f"API-equivalent cost by {time_label}  |  ${sum(total):,.2f} priced",
                   loc="left", fontsize=14, fontweight="bold", pad=12)
    axis.set_xlabel(f"{window.end.tzinfo}  •  Cache through {window.end:%Y-%m-%d %H:%M}"
                    "  •  Latest period is partial", labelpad=12)


def _mark_missing(axis: Axes, values: _Values, tops: list[float]) -> None:
    if not values.providers:
        return
    groups = list(zip(*values.providers.values()))
    unpriced = {i for i, group in enumerate(groups) if any(b.unpriced for b in group)}
    requests_only = {i for i, group in enumerate(groups) if any(b.requests_without_tokens for b in group)}
    overlap = {i for i in unpriced & requests_only if tops[i] == 0}
    marker_shift = BAR_WIDTH / 6
    if unpriced:
        indices = sorted(unpriced)
        axis.scatter([i - marker_shift if i in overlap else i for i in indices],
                     [tops[i] for i in indices],
                     marker="x", color="#202a33", zorder=3, clip_on=False, label="Missing saved prices")


def _axis_ticks(window: _Window) -> tuple[list[int], list[str]]:
    starts = window.starts
    midnight = [i for i, start in enumerate(starts) if start.time() == time.min]
    if not window.bucket.is_calendar and 3 <= len(midnight) <= 10:
        return midnight, [starts[i].strftime("%b %d") for i in midnight]
    stride = math.ceil(len(starts) / 10)
    ticks = list(range(0, len(starts), stride))
    if len(ticks) > 1:
        ticks[-1] = len(starts) - 1
    fmt = "%b %d"
    if not window.bucket.is_calendar:
        fmt += "\n%H:%M:%S" if window.bucket.unit == "s" else "\n%H:%M"
    return ticks, [starts[i].strftime(fmt) for i in ticks]


def main() -> None:
    """Show per-provider spend or export the plot to a PNG."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.epilog = "Duration units: s (seconds), m (minutes), h (hours), d (days), w (weeks)."
    cache = Path.home() / "Library/Caches/com.vorssaint.utils/AgentUsage/agent-usage.bin"
    parser.add_argument("--archive", type=Path, default=cache, help="Vorssaint usage cache")
    parser.add_argument("--range", dest="lookback", type=_parse_duration, default="30d",
                        help="How far back to show, e.g. 7d or 36h (default: 30d)")
    parser.add_argument("--bucket", type=_parse_duration, default="1d",
                        help="Time per bar, e.g. 45m, 6h, or 2d (default: 1d)")
    parser.add_argument("--provider", action="append", help="Filter by provider ID. Repeat to compare")
    parser.add_argument("--timezone", default="Europe/Kyiv", help="IANA time zone")
    parser.add_argument("--output", type=Path, help="Save a PNG instead of opening a window")
    args = parser.parse_args()
    if args.output is not None:
        if args.output.suffix.lower() != ".png" or args.output.resolve() == args.archive.resolve():
            parser.error("--output must be a PNG path distinct from the usage cache")
        plt.switch_backend("Agg")
    try:
        zone = ZoneInfo(args.timezone)
        with args.archive.open("rb") as source:
            saved = datetime.fromtimestamp(fstat(source.fileno()).st_mtime, zone)
            window = _make_window(args.lookback, args.bucket, saved)
            archive = _Archive(source.read())
        providers = archive.providers - {"opencode"}
        if args.provider:
            unknown = set(args.provider) - providers
            if unknown:
                raise ValueError(f"Unavailable providers: {', '.join(sorted(unknown))}. "
                                 f"Cached providers: {', '.join(sorted(providers)) or 'none'}")
            providers = set(args.provider)
        values = _sum_window(archive, window, providers)
        figure = _plot(values, window, interactive=args.output is None)
        if args.output is not None:
            figure.savefig(args.output, dpi=160)
    except FileNotFoundError as exc:
        parser.error(f"{exc}. Enable AI Agents in Vorssaint and let it save usage")
    except (OSError, ValueError, IndexError, OverflowError, ZoneInfoNotFoundError) as exc:
        parser.error(str(exc))
    destination = args.output if args.output is not None else "Plot window"
    unpriced = sum(bar.unpriced for series in values.providers.values() for bar in series)
    print(f"{destination} | {values.records:,} cached records | {unpriced:,} unpriced")
    if values.aggregate:
        print(f"{values.aggregate:,} aggregate records use Vorssaint's recorded timestamps")
    if "opencode" in archive.providers:
        print("OpenCode usage is excluded because Vorssaint keeps it out of the cache")
    if args.output is None:
        plt.show()


if __name__ == "__main__":
    main()
