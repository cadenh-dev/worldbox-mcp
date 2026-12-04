"""Build validated `ChartMessage` payloads from the stats reader and bridge."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from math import isfinite
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.overlay import ChartMessage, ChartSeries
from aigod.contracts.ports import BridgePort

MAX_IDS = 5
MAX_POINTS = 200
MAX_NAME_CHARS = 24
MAX_TITLE_CHARS = 60
MIN_DURATION_S = 3.0
MAX_DURATION_S = 20.0
DEFAULT_DURATION_S = 8.0

# Fixed categorical palette (validated dark steps for up to 5 adjacent lines).
SERIES_COLORS: tuple[str, ...] = (
    "#3987e5",
    "#d95926",
    "#199e70",
    "#c98500",
    "#d55181",
)


def validate_ids(ids: Sequence[int]) -> list[int]:
    """Validate 1..5 distinct non-boolean integers."""
    if isinstance(ids, (str, bytes)) or not isinstance(ids, Sequence):
        raise HubError(HubErrorCode.BAD_ARGS, "ids must be a list of 1..5 distinct integers")
    if not 1 <= len(ids) <= MAX_IDS:
        raise HubError(HubErrorCode.BAD_ARGS, f"ids must contain 1..{MAX_IDS} items")
    cleaned: list[int] = []
    seen: set[int] = set()
    for item in ids:
        if isinstance(item, bool) or not isinstance(item, int):
            raise HubError(HubErrorCode.BAD_ARGS, "each id must be an integer")
        if item in seen:
            raise HubError(HubErrorCode.BAD_ARGS, "ids must be distinct")
        seen.add(item)
        cleaned.append(item)
    return cleaned


def default_title(meta: str, field: str) -> str:
    """Format the default chart title: `<Field> of <meta>s`."""
    clean_field = field.strip().replace("_", " ").strip()
    clean_meta = meta.strip().lower().replace("_", " ").strip()
    raw = f"{clean_field} of {clean_meta}s".strip()
    if not raw:
        return "Chart"
    formatted = raw[0].upper() + raw[1:]
    return formatted[:MAX_TITLE_CHARS].rstrip()


def _resolve_title(meta: str, field: str, title: str | None) -> str:
    if title is None:
        return default_title(meta, field)
    if not isinstance(title, str):
        raise HubError(HubErrorCode.BAD_ARGS, "title must be a string")
    cleaned = title.strip()
    if not cleaned or len(cleaned) > MAX_TITLE_CHARS:
        raise HubError(HubErrorCode.BAD_ARGS, f"title must be 1..{MAX_TITLE_CHARS} characters")
    return cleaned


def _meta_label(meta: str) -> str:
    cleaned = meta.strip()
    if not cleaned:
        return "Series"
    return cleaned[0].upper() + cleaned[1:]


def _series_name(meta: str, entity_id: int, names: Mapping[int, str] | None) -> str:
    if names is not None:
        raw = names.get(entity_id)
        if isinstance(raw, str):
            stripped = raw.strip()
            if stripped:
                return stripped[:MAX_NAME_CHARS]
    return f"{_meta_label(meta)} {entity_id}"[:MAX_NAME_CHARS]


def _cap_points(
    points: Sequence[tuple[int, int | float]], max_points: int
) -> list[tuple[int, float]]:
    if len(points) <= max_points:
        return [(int(year), float(value)) for year, value in points]
    stride = -(-len(points) // max_points)
    indices = list(range(0, len(points), stride))
    if indices[-1] != len(points) - 1:
        indices[-1] = len(points) - 1
    return [(int(points[idx][0]), float(points[idx][1])) for idx in indices]


async def resolve_series_names(
    bridge: BridgePort,
    meta: str,
    ids: Sequence[int],
) -> dict[int, str]:
    """Fetch kingdom names concurrently for `Kingdom`; fallback on any error or other metas."""
    validated = validate_ids(ids)
    fallback_prefix = _meta_label(meta)
    if meta.strip().lower() != "kingdom":
        return {
            entity_id: f"{fallback_prefix} {entity_id}"[:MAX_NAME_CHARS] for entity_id in validated
        }

    async def _fetch_one(kingdom_id: int) -> tuple[int, str]:
        fallback = f"{fallback_prefix} {kingdom_id}"[:MAX_NAME_CHARS]
        try:
            detail = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": kingdom_id})
        except Exception:
            return kingdom_id, fallback
        if isinstance(detail, Mapping):
            raw_name = detail.get("name")
            if isinstance(raw_name, str) and raw_name.strip():
                return kingdom_id, raw_name.strip()[:MAX_NAME_CHARS]
        return kingdom_id, fallback

    pairs = await asyncio.gather(*(_fetch_one(entity_id) for entity_id in validated))
    return dict(pairs)


def build_chart(
    reader: Any,
    meta: str,
    ids: Sequence[int],
    field: str,
    from_year: int | None = None,
    to_year: int | None = None,
    names: Mapping[int, str] | None = None,
    *,
    title: str | None = None,
    duration_s: float = DEFAULT_DURATION_S,
    chart_id: str = "chart-1",
) -> ChartMessage:
    """Query `reader.series` for each id and build a `ChartMessage`.

    Colors are assigned strictly by position in `ids`, never by rank. Empty
    series are dropped; if all series are empty, `NOT_FOUND` is raised. Reader
    `HubError`s pass through.
    """
    if not isinstance(meta, str) or not meta.strip():
        raise HubError(HubErrorCode.BAD_ARGS, "meta must be a non-empty string")
    if not isinstance(field, str) or not field.strip():
        raise HubError(HubErrorCode.BAD_ARGS, "field must be a non-empty string")
    if (
        isinstance(duration_s, bool)
        or not isinstance(duration_s, (int, float))
        or not isfinite(duration_s)
        or not MIN_DURATION_S <= float(duration_s) <= MAX_DURATION_S
    ):
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"duration_s must be between {MIN_DURATION_S:g} and {MAX_DURATION_S:g}",
        )
    if not isinstance(chart_id, str) or not chart_id.strip():
        raise HubError(HubErrorCode.BAD_ARGS, "chart_id must be a non-empty string")

    validated_ids = validate_ids(ids)
    resolved_title = _resolve_title(meta, field, title)

    built_series: list[ChartSeries] = []
    for slot_index, entity_id in enumerate(validated_ids):
        raw_points = reader.series(
            meta,
            entity_id,
            field,
            from_year=from_year,
            to_year=to_year,
        )
        if not raw_points:
            continue
        points = _cap_points(list(raw_points), MAX_POINTS)
        built_series.append(
            ChartSeries(
                name=_series_name(meta, entity_id, names),
                color_hex=SERIES_COLORS[slot_index],
                points=points,
            )
        )

    if not built_series:
        raise HubError(HubErrorCode.NOT_FOUND, "no stats for that field and span")

    return ChartMessage(
        type="chart",
        chart_id=chart_id.strip(),
        title=resolved_title,
        series=built_series,
        duration_s=float(duration_s),
    )
