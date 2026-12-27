"""Helpers de gráficos SVG (curva suave Catmull-Rom → Bézier)."""
from __future__ import annotations


def smooth_line_path(
    points: list[tuple[float, float]],
    *,
    y_min: float | None = None,
    y_max: float | None = None,
) -> str:
    """Converte pontos em path SVG com curvas arredondadas."""
    if not points:
        return ""
    if len(points) == 1:
        x, y = points[0]
        return f"M {x:.2f},{y:.2f}"

    def clamp_y(y: float) -> float:
        if y_min is not None:
            y = max(y_min, y)
        if y_max is not None:
            y = min(y_max, y)
        return y

    # Espelha extremos para Catmull-Rom
    pts = [points[0], *points, points[-1]]
    d = [f"M {points[0][0]:.2f},{points[0][1]:.2f}"]
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        c1x = p1[0] + (p2[0] - p0[0]) / 6
        c1y = clamp_y(p1[1] + (p2[1] - p0[1]) / 6)
        c2x = p2[0] - (p3[0] - p1[0]) / 6
        c2y = clamp_y(p2[1] - (p3[1] - p1[1]) / 6)
        d.append(
            f"C {c1x:.2f},{c1y:.2f} {c2x:.2f},{c2y:.2f} {p2[0]:.2f},{p2[1]:.2f}"
        )
    return " ".join(d)


def monotone_path(points: list[tuple[float, float]]) -> str:
    """Curva suave que passa pelos pontos sem inventar picos ou vales entre eles."""
    if not points:
        return ""
    slopes = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(points, points[1:])]
    tangents = [0.0] * len(points)
    if slopes:
        tangents[0], tangents[-1] = slopes[0], slopes[-1]
    for i, (a, b) in enumerate(zip(slopes, slopes[1:]), start=1):
        tangents[i] = 2 * a * b / (a + b) if a * b > 0 else 0.0
    path = [f"M {points[0][0]:.2f},{points[0][1]:.2f}"]
    for i, (a, b) in enumerate(zip(points, points[1:])):
        third = (b[0] - a[0]) / 3
        path.append(
            f"C {a[0] + third:.2f},{a[1] + tangents[i] * third:.2f} "
            f"{b[0] - third:.2f},{b[1] - tangents[i + 1] * third:.2f} {b[0]:.2f},{b[1]:.2f}"
        )
    return " ".join(path)


def attach_area_paths(
    chart: list[dict],
    values: list[float],
    *,
    low: float,
    top: float,
    width: float = 700,
    max_h: float = 150,
    base_y: float = 195,
) -> tuple[str, str]:
    """Põe x/y em cada ponto e devolve (linha, área) na escala low→top."""
    if not chart:
        return "", ""
    step = width / max(1, len(chart) - 1)
    span = (top - low) or 1
    points = []
    for i, (pt, value) in enumerate(zip(chart, values)):
        x, y = i * step, base_y - (value - low) / span * max_h
        pt["x"], pt["y"] = round(x, 2), round(y, 2)
        points.append((x, y))
    line = monotone_path(points)
    return line, f"{line} L {points[-1][0]:.2f},{base_y:.2f} L 0.00,{base_y:.2f} Z"


def attach_chart_paths(
    chart: list[dict],
    *,
    value_key: str = "success",
    width: float = 700,
    max_h: float = 150,
    base_y: float = 195,
    scale_max: float | None = None,
) -> tuple[list[dict], str, str, float]:
    """Adiciona x/y em cada ponto e devolve (chart, line_path, area_path, max_val)."""
    n = len(chart)
    step = width / (n - 1) if n > 1 else width
    raw_max = max((float(pt.get(value_key) or 0) for pt in chart), default=0)
    max_val = float(scale_max) if scale_max else (raw_max or 1.0)
    if max_val <= 0:
        max_val = 1.0
    points: list[tuple[float, float]] = []
    for i, pt in enumerate(chart):
        x = i * step
        y = base_y - (float(pt.get(value_key) or 0) / max_val * max_h)
        pt["x"] = round(x, 2)
        pt["y"] = round(y, 2)
        points.append((x, y))

    line = smooth_line_path(points, y_min=base_y - max_h, y_max=base_y)
    if not points:
        return chart, "", "", max_val
    area = (
        f"{line} L {points[-1][0]:.2f},{base_y:.2f} "
        f"L {points[0][0]:.2f},{base_y:.2f} Z"
    )
    return chart, line, area, max_val
