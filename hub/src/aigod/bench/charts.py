"""Static, self-contained benchmark charts and their text tables."""

from decimal import Decimal
from html import escape

_STYLE = """
body { font: 16px system-ui, sans-serif; color: #172635; margin: 2rem auto;
       max-width: 72rem; padding: 0 1rem; }
figure { margin: 2rem 0; }
svg { display: block; width: 100%; height: auto; background: #f2f6f9; }
table { border-collapse: collapse; margin-top: .6rem; width: 100%; }
th, td { text-align: left; padding: .4rem .6rem; border-bottom: 1px solid #ccd7e0; }
"""


def _table(columns: tuple[str, ...], rows: list[tuple]) -> str:
    head = "".join(f'<th scope="col">{escape(name)}</th>' for name in columns)
    body = []
    for label, *values in rows:
        cells = "".join(f"<td>{escape(str(value))}</td>" for value in values)
        body.append(f'<tr><th scope="row">{escape(label)}</th>{cells}</tr>')
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def _chart(
    title: str,
    columns: tuple[str, ...],
    rows: list[tuple],
) -> str:
    values = [Decimal(str(row[1])) if row[1] is not None else None for row in rows]
    numeric = [value for value in values if value is not None] + [Decimal(0)]
    low, high = min(numeric), max(numeric)
    scale = high - low or Decimal(1)
    left = 320
    zero = left + float(-low / scale) * 435
    height = len(rows) * 32 + 20
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 {height}" role="img">',
        f"<title>{escape(title)}</title>",
        f'<line x1="{zero:.2f}" y1="10" x2="{zero:.2f}" y2="{height - 10}" stroke="#61778a"/>',
    ]
    for i, ((label, *_), value) in enumerate(zip(rows, values, strict=True)):
        y = 28 + i * 32
        short = label if len(label) <= 40 else label[:39] + "…"
        svg.append(
            f'<text x="14" y="{y}" font-size="13">'
            f"<title>{escape(label)}</title>{escape(short)}</text>"
        )
        endpoint = zero
        display = "—"
        if value is not None:
            endpoint = left + float((value - low) / scale) * 435
            width = abs(endpoint - zero)
            svg.append(
                f'<rect x="{min(zero, endpoint):.2f}" y="{y - 14}" width="{width:.2f}" '
                'height="17" fill="#176b88"/>'
            )
            display = f"{value:.5g}"
        svg.append(
            f'<text x="{max(zero, endpoint) + 8:.2f}" y="{y}" font-size="13">{display}</text>'
        )
    svg.append("</svg>")
    display_rows = [tuple("—" if value is None else value for value in row) for row in rows]
    return f"<figure><h3>{escape(title)}</h3>{''.join(svg)}{_table(columns, display_rows)}</figure>"


def _section(title: str, entries: dict) -> str:
    parts = [f"<section><h2>{title}</h2>"]
    for key, heading in (("points", "Objective points"), ("rank", "Rank")):
        fields = ("mean", "min", "max", "stddev", "n")
        parts.append(
            _chart(
                heading + " (mean)",
                ("Entry", "Mean", "Min", "Max", "Standard deviation", "n"),
                [
                    (label, *(entry[key][field] for field in fields))
                    for label, entry in entries.items()
                ],
            )
        )
    parts.append(
        _chart(
            "Spend (USD)",
            ("Entry", "USD"),
            [(label, entry["usd"]) for label, entry in entries.items()],
        )
    )
    for key, title in (("tool_calls", "Runner tool calls"), ("errors", "Runner tool errors")):
        parts.append(
            _chart(
                title, ("Entry", "Count"), [(label, entry[key]) for label, entry in entries.items()]
            )
        )
    prophecy_rows = []
    for label, entry in entries.items():
        prophecy = entry["prophecy"]
        rate = round(100 * prophecy["hit_rate"], 2) if prophecy["n"] else None
        prophecy_rows.append((label, rate, prophecy["fulfilled"], prophecy["n"]))
    parts.append(
        _chart(
            "Prophecy hit rate (%)",
            ("Entry", "Hit rate (%)", "Fulfilled", "Resolved (n)"),
            prophecy_rows,
        )
    )
    for key, heading in (
        ("errors_by_code", "Errors by code"),
        ("actions_by_tier", "Actions by tier"),
        ("runner_stopped", "Runner stop reasons"),
    ):
        rows = [
            (label, name, count)
            for label, entry in entries.items()
            for name, count in sorted(entry[key].items())
        ]
        if rows:
            parts.append(f"<h3>{heading}</h3>" + _table(("Entry", "Category", "Count"), rows))
    return "".join(parts) + "</section>"


def render_html(bench_id: str, summary: dict) -> str:
    title = f"Benchmark {escape(bench_id)}"
    out = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{title}</title><style>{_STYLE}</style></head><body>",
        f"<h1>{title}</h1><p>Recorded runs: {summary['runs']}</p>",
    ]
    if summary["excluded_runs"]:
        out.append(
            "<h2>Runs excluded from points and rank</h2>"
            + _table(
                ("Run", "Episode slug", "Exit reason"),
                [
                    (str(run["n"]), run["slug"], run["exit_reason"])
                    for run in summary["excluded_runs"]
                ],
            )
        )
    out.append(_section("All seats", summary["models"]))
    seats = {
        f"{label} ({god})": entry
        for label, entries in summary["by_seat"].items()
        for god, entry in entries.items()
    }
    out.append(_section("By seat", seats))
    return "".join(out) + "</body></html>\n"
