"""Pure inline SVG line chart builder and fallback table renderer.

No JS, no external assets. One hue per series, labelled axes, and an HTML
fallback table beneath every chart.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from aigod.lore.wiki.escaping import escape_text

DEFAULT_PALETTE: tuple[str, ...] = (
    "#2563eb",
    "#dc2626",
    "#16a34a",
    "#d97706",
    "#7c3aed",
)
_COLOR_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass(frozen=True)
class ChartSeriesData:
    """One named time series of `(year, value)` pairs."""

    label: str
    points: tuple[tuple[int, float], ...]
    color: str = DEFAULT_PALETTE[0]


@dataclass(frozen=True)
class ChartData:
    """One chart ready for inline SVG + fallback table rendering."""

    title: str
    x_label: str
    y_label: str
    series: tuple[ChartSeriesData, ...]


def safe_hex_color(value: str | None, default: str = DEFAULT_PALETTE[0]) -> str:
    """Return `value` if it is a valid `#RRGGBB` hex string, else `default`."""
    if isinstance(value, str) and _COLOR_HEX_RE.fullmatch(value):
        return value
    return default


def render_chart_block(
    chart: ChartData,
    *,
    width: int = 680,
    height: int = 240,
) -> str:
    """Render a `<figure>` containing an inline SVG line chart and a data table."""
    svg = render_line_chart_svg(chart, width=width, height=height)
    table = render_fallback_table(chart)
    escaped_title = escape_text(chart.title)
    return (
        '<figure class="chart-block">\n'
        f"  <figcaption>{escaped_title}</figcaption>\n"
        f"  {svg}\n"
        f"  {table}\n"
        "</figure>"
    )


def render_line_chart_svg(
    chart: ChartData,
    *,
    width: int = 680,
    height: int = 240,
) -> str:
    """Build a standalone inline `<svg>` line chart with labelled axes."""
    pad_left = 64
    pad_right = 24
    pad_top = 28
    pad_bottom = 44
    plot_w = max(40, width - pad_left - pad_right)
    plot_h = max(40, height - pad_top - pad_bottom)

    all_years = [year for s in chart.series for year, _ in s.points]
    all_vals = [val for s in chart.series for _, val in s.points if math.isfinite(val)]
    if not all_years or not all_vals:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img" '
            f'aria-label="{escape_text(chart.title)}">'
            f'<text x="{width // 2}" y="{height // 2}" text-anchor="middle" '
            'fill="#6b7280" font-size="13">No data points</text></svg>'
        )

    min_x, max_x = min(all_years), max(all_years)
    min_y, max_y = min(all_vals), max(all_vals)
    if min_y > 0:
        min_y = 0.0
    if max_y <= min_y:
        max_y = min_y + 1.0

    def map_x(year: int) -> float:
        if max_x == min_x:
            return pad_left + plot_w / 2.0
        return pad_left + ((year - min_x) / (max_x - min_x)) * plot_w

    def map_y(val: float) -> float:
        return pad_top + plot_h - ((val - min_y) / (max_y - min_y)) * plot_h

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" class="wiki-chart" role="img" '
        f'aria-label="{escape_text(chart.title)}">'
    ]

    # Horizontal gridlines and Y ticks (0%, 50%, 100%).
    for frac in (0.0, 0.5, 1.0):
        val = min_y + frac * (max_y - min_y)
        py = map_y(val)
        parts.append(
            f'<line x1="{pad_left}" y1="{py:.1f}" x2="{pad_left + plot_w}" y2="{py:.1f}" '
            'stroke="#e5e7eb" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{pad_left - 8}" y="{py + 4:.1f}" text-anchor="end" '
            f'fill="#4b5563" font-size="11">{_format_number(val)}</text>'
        )

    # X ticks (start, mid if distinct, end if distinct).
    x_ticks = [min_x]
    if max_x - min_x >= 2:
        x_ticks.append((min_x + max_x) // 2)
    if max_x != min_x:
        x_ticks.append(max_x)
    axis_y = pad_top + plot_h
    for tick_year in x_ticks:
        px = map_x(tick_year)
        parts.append(
            f'<line x1="{px:.1f}" y1="{axis_y}" x2="{px:.1f}" y2="{axis_y + 4}" '
            'stroke="#374151" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{px:.1f}" y="{axis_y + 18}" text-anchor="middle" '
            f'fill="#4b5563" font-size="11">{tick_year}</text>'
        )

    # Axes lines.
    parts.append(
        f'<line x1="{pad_left}" y1="{pad_top}" x2="{pad_left}" y2="{axis_y}" '
        'stroke="#374151" stroke-width="1.5" />'
    )
    parts.append(
        f'<line x1="{pad_left}" y1="{axis_y}" x2="{pad_left + plot_w}" y2="{axis_y}" '
        'stroke="#374151" stroke-width="1.5" />'
    )

    # Axis titles.
    parts.append(
        f'<text x="{pad_left + plot_w / 2:.1f}" y="{height - 6}" text-anchor="middle" '
        f'fill="#111827" font-size="12">{escape_text(chart.x_label)}</text>'
    )
    parts.append(
        f'<text x="14" y="{pad_top + plot_h / 2:.1f}" text-anchor="middle" '
        f'transform="rotate(-90 14 {pad_top + plot_h / 2:.1f})" '
        f'fill="#111827" font-size="12">{escape_text(chart.y_label)}</text>'
    )

    # Series polylines and endpoint markers.
    for index, series in enumerate(chart.series):
        hue = safe_hex_color(series.color, DEFAULT_PALETTE[index % len(DEFAULT_PALETTE)])
        coords = [(map_x(year), map_y(val)) for year, val in series.points if math.isfinite(val)]
        if len(coords) >= 2:
            points_attr = " ".join(f"{cx:.1f},{cy:.1f}" for cx, cy in coords)
            parts.append(
                f'<polyline fill="none" stroke="{hue}" stroke-width="2" points="{points_attr}" />'
            )
        if coords:
            last_x, last_y = coords[-1]
            parts.append(f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="3" fill="{hue}" />')
            if len(coords) == 1:
                first_x, first_y = coords[0]
                parts.append(
                    f'<circle cx="{first_x:.1f}" cy="{first_y:.1f}" r="3.5" fill="{hue}" />'
                )

    # Compact legend in top right when multiple series are plotted.
    if len(chart.series) > 1:
        legend_x = pad_left + 12
        legend_y = 16
        for index, series in enumerate(chart.series):
            hue = safe_hex_color(series.color, DEFAULT_PALETTE[index % len(DEFAULT_PALETTE)])
            offset_x = legend_x + index * 130
            parts.append(
                f'<rect x="{offset_x}" y="{legend_y - 8}" width="10" height="10" fill="{hue}" />'
            )
            parts.append(
                f'<text x="{offset_x + 14}" y="{legend_y}" fill="#111827" font-size="11">'
                f"{escape_text(series.label)}</text>"
            )

    parts.append("</svg>")
    return "".join(parts)


def render_fallback_table(chart: ChartData) -> str:
    """Render an accessible HTML table with the chart's underlying points."""
    years = sorted({year for s in chart.series for year, _ in s.points})
    lookups: list[dict[int, float]] = [dict(s.points) for s in chart.series]
    headers = [f"<th>{escape_text(chart.x_label)}</th>"] + [
        f"<th>{escape_text(s.label)}</th>" for s in chart.series
    ]
    rows: list[str] = []
    for year in years:
        cells = [f"<td>{year}</td>"]
        for lookup in lookups:
            if year in lookup:
                cells.append(f"<td>{_format_number(lookup[year])}</td>")
            else:
                cells.append("<td>-</td>")
        rows.append(f"<tr>{''.join(cells)}</tr>")
    return (
        '<table class="chart-table">\n'
        f"    <thead><tr>{''.join(headers)}</tr></thead>\n"
        f"    <tbody>{''.join(rows)}</tbody>\n"
        "  </table>"
    )


def _format_number(value: float) -> str:
    if not math.isfinite(value):
        return "-"
    if abs(value - round(value)) < 1e-6:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}"


def make_single_series_chart(
    *,
    title: str,
    y_label: str,
    series_label: str,
    points: Sequence[tuple[int, object]],
    color: str = DEFAULT_PALETTE[0],
) -> ChartData | None:
    """Build a chart from finite numeric points, or skip an empty series."""
    cleaned = tuple(
        (int(year), float(val))
        for year, val in points
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)
    )
    if not cleaned:
        return None
    return ChartData(
        title=title,
        x_label="Year",
        y_label=y_label,
        series=(ChartSeriesData(label=series_label, points=cleaned, color=safe_hex_color(color)),),
    )
