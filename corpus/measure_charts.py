"""Bounded CPU extraction trial on native single-series line charts."""

import json
import re
import statistics
from collections import defaultdict
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent
METHOD = "single-series connected PDF strokes, numeric text tick calibration"


def chart_components(page):
    groups = defaultdict(list)
    labels = []
    color = ()
    start = None
    pending = None
    position = None
    content = page.get_contents()
    if content is None:
        return groups, labels
    for values, operator in content.operations:
        if operator == b"RG":
            color = tuple(map(float, values))
        elif operator == b"m":
            start = tuple(map(float, values))
            pending = None
        elif operator == b"l" and start is not None:
            pending = (start, tuple(map(float, values)))
        elif operator == b"S" and pending is not None:
            groups[color].append(pending)
            start = pending = None
        elif operator == b"Tm":
            position = tuple(map(float, values[-2:]))
        elif operator == b"Tj" and position is not None:
            labels.append((position, str(values[0]).strip()))
    return groups, labels


def infer(page):
    groups, labels = chart_components(page)
    series_labels = [str(label) for _, label in labels if "Series " in label]
    x_label = next((label for _, label in labels if "Flow (L/min)" in label), None)
    y_label = next((label for _, label in labels if "Vibration (mm/s RMS)" in label), None)
    if len(series_labels) != 1 or not x_label or not y_label:
        raise ValueError("single labelled series with explicit flow and vibration units not recognized")
    grid = [segments for segments in groups.values() if len(segments) >= 3 and all(a[1] == b[1] for a, b in segments)]
    candidates = []
    for segments in groups.values():
        if len(segments) < 3 or not all(a[0] < b[0] for a, b in segments):
            continue
        if all(left[1] == right[0] for left, right in zip(segments, segments[1:])):
            candidates.append(segments)
    if len(grid) != 1 or len(candidates) != 1:
        raise ValueError("ambiguous/missing grid or connected line")
    bottom = min(a[1] for a, _ in grid[0])
    top = max(a[1] for a, _ in grid[0])
    start = min(a[0] for a, _ in grid[0])
    ticks = [(coords, float(label)) for coords, label in labels if re.fullmatch(r"-?\d+(?:\.\d+)?", label)]
    ys = sorted((cy, value) for ((cx, cy), value) in ticks if cx < start - 15 and bottom - 5 < cy < top + 5)
    xs = sorted((cx, value) for ((cx, cy), value) in ticks if bottom - 26 < cy < bottom - 8)
    if len(ys) != len(grid[0]) or len(xs) != len(candidates[0]) + 1 or not all(a[1] < b[1] for a, b in zip(ys, ys[1:])):
        raise ValueError("axis tick counts and monotonicity don't match the grid and line")
    points = [segment[0] for segment in candidates[0]] + [candidates[0][-1][1]]
    low, high = ys[0][1], ys[-1][1]
    if not all(0 <= x - tick[0] <= 16 and bottom <= y <= top for (x, y), tick in zip(points, xs)):
        raise ValueError("x ticks do not align to sample positions, or a point is outside the chart grid")
    return {"axes": {"x": {"label": "Flow", "unit": "L/min"}, "y": {"label": "Vibration", "unit": "mm/s RMS"}},
            "legend": re.search(r"Series [A-Z]+", series_labels[0]).group(),
            "values": [[tick[1], round(low + (y - bottom) * (high - low) / (top - bottom), 4)] for (_, y), tick in zip(points, xs)],
            "uncertainty": "Reported scale resolution ±0.1 mm/s RMS. No interpolation beyond measured chart points."}


def attempt(path, page):
    started = perf_counter()
    try:
        result = {"status": "measured", **infer(PdfReader(path).pages[page - 1])}
    except (OSError, ValueError, IndexError) as error:
        result = {"status": "unsupported_layout", "reason": str(error)}
    return {"path": path.name, "page": page, "elapsed_ms": (perf_counter() - started) * 1000, **result}


def main():
    rows = []
    fixtures = json.loads((ROOT / "charts-ground-truth.json").read_text(encoding="utf-8"))["charts"]
    for chart in fixtures:
        row = attempt(ROOT / "synthetic" / chart["document"], chart["page"])
        row["sha256"] = chart["sha256"]
        if row["status"] == "measured":
            row["axis_units_match"] = all(row["axes"][key]["unit"] == chart["axes"][key]["unit"] for key in ("x", "y"))
            row["point_errors"] = [abs(measured[1] - given[1]) if measured[0] == given[0] else None for measured, given in zip(row["values"], chart["values"], strict=True)]
            row["points_within_tolerance"] = sum(error is not None and error <= chart["point_tolerance"] for error in row["point_errors"])
        else:
            row["axis_units_match"] = False
            row["points_within_tolerance"] = 0
        row["expected_points"] = len(chart["values"])
        rows.append(row)
    public = []
    for name, page in (("ti-lm358.pdf", 15), ("ti-lm393.pdf", 15)):
        if (ROOT / "public" / name).exists():
            public.append(attempt(ROOT / "public" / name, page))
    summary = {"method": METHOD, "chart_page_selection": "known page supplied, no retrieval measured here",
               "charts": len(rows), "axis_pairs_with_correct_units": sum(row["axis_units_match"] for row in rows),
               "points_within_tolerance": sum(row["points_within_tolerance"] for row in rows), "expected_points": sum(row["expected_points"] for row in rows),
               "median_ms": statistics.median(row["elapsed_ms"] for row in rows), "measurements": rows, "public_layout_attempts": public}
    output = ROOT / "evidence" / "charts.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(summary, indent=2, ensure_ascii=True, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in summary.items() if key != "measurements"}, indent=2))


if __name__ == "__main__":
    main()
