"""Per-tag segment aggregation for the analysis page and reports."""
from __future__ import annotations

import math

from logzero import logger

from perfcattle.agent.adapter import PerfCattleAdapter
from perfcattle.report.log_io import LogIO


# metric name, short column label, decimals, unit
SEGMENT_METRICS = (
    ("FPS", "FPS", 2, ""),
    ("FPS 1% Low", "FPS 1% Low", 1, ""),
    ("GPU % Utilization", "GPU Util", 1, "%"),
    ("GPU % Bus Busy", "Bus Busy", 1, "%"),
    ("GPU Usage (KGSL Busy Time %)", "GPU Usage", 1, "%"),
    ("GPU Frequency (MHz)", "GPU Freq", 0, " MHz"),
    ("CPU App (%)", "CPU App", 1, "%"),
    ("CPU System (%)", "CPU Sys", 1, "%"),
    ("GPU Temperature (C)", "GPU Temp", 1, "°C"),
    ("GPU Memory App (MB)", "GPU Mem", 0, " MB"),
    ("% Shaders Busy", "Shaders Busy", 1, "%"),
    ("% Shaders Stalled", "Shader Stall", 1, "%"),
    ("% Linear Filtered", "Linear Filter", 1, "%"),
    ("% Nearest Filtered", "Nearest Filter", 1, "%"),
    ("% Time Shading Fragments", "Frag Shading", 1, "%"),
    ("% Time Shading Vertices", "Vert Shading", 1, "%"),
    ("% Texture Pipes Busy", "Tex Pipes", 1, "%"),
    ("% Stalled on System Memory", "SysMem Stall", 1, "%"),
    ("% Vertex Fetch Stall", "Vertex Stall", 1, "%"),
    ("Pre-clipped Polygons / Second", "Pre-clipped", 2, "tri/s"),
    ("% Prims Clipped", "Prims Clipped", 1, "%"),
    ("% Prims Trivially Rejected", "Prims Trivial", 1, "%"),
    ("Submitted Triangles / Second", "Submitted Tri", 2, "tri/s"),
    ("Rasterized Triangles / Second", "Rasterized Tri", 2, "tri/s"),
    ("LRZ Primitives Killed / Second", "LRZ Killed", 2, "tri/s"),
    ("% LRZ Pixel Killed", "LRZ Pixel Kill", 1, "%"),
    ("Average Vertices / Polygon", "Verts/Poly", 2, ""),
    ("Average Polygon Area", "Poly Area", 1, " px"),
    ("Reused Vertices / Second", "Reused Verts", 2, "vtx/s"),
    ("Read Total (Bytes/sec)", "Read", 2, "B/s"),
    ("Write Total (Bytes/sec)", "Write", 2, "B/s"),
    ("Unity Draw Calls", "Draw Calls", 1, ""),
    ("Unity SetPass Calls", "SetPass", 1, ""),
    ("Unity Batches", "Batches", 1, ""),
    ("Unity Triangles", "Tri/Frame", 1, ""),
    ("Unity Vertices", "Verts/Frame", 1, ""),
    ("Unity GC Alloc (KB)", "GC Alloc", 2, " KB"),
    ("Unity CPU Frame Time (ms)", "Unity CPU", 2, " ms"),
    ("Unity GPU Frame Time (ms)", "Unity GPU", 2, " ms"),
)

# source metric -> (per-frame metric name, column label, count unit)
PER_FRAME_METRICS = (
    ("Pre-clipped Polygons / Second", "Pre-clipped Polygons / Frame", "Pre-clip/Frame", "tri"),
    ("Submitted Triangles / Second", "Submitted Triangles / Frame", "Submitted/Frame", "tri"),
    ("Rasterized Triangles / Second", "Rasterized Triangles / Frame", "Rasterized/Frame", "tri"),
    ("LRZ Primitives Killed / Second", "LRZ Primitives Killed / Frame", "LRZ Kill/Frame", "tri"),
    ("Reused Vertices / Second", "Reused Vertices / Frame", "Reused Vtx/Frame", "vtx"),
    ("Read Total (Bytes/sec)", "Read Total (Bytes/Frame)", "Read/Frame", "byte"),
    ("Write Total (Bytes/sec)", "Write Total (Bytes/Frame)", "Write/Frame", "byte"),
)

def _format_avg(stat, decimals: int, unit: str) -> str:
    if stat is None:
        return "-"
    value = stat.avg
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "-"
    value = float(value)
    if unit in ("B/s", "tri/s", "vtx/s", "prims/s"):
        if abs(value) >= 1_000_000_000:
            scaled, prefix = value / 1_000_000_000, "G"
        elif abs(value) >= 1_000_000:
            scaled, prefix = value / 1_000_000, "M"
        else:
            scaled, prefix = value / 1_000, "K"
        if unit == "B/s":
            return f"{scaled:.2f}{prefix}B/s"
        return f"{scaled:.1f}{prefix} {unit}"
    if decimals == 0:
        return f"{value:,.0f}{unit}"
    return f"{value:,.{decimals}f}{unit}"


def _format_per_frame(value: float, unit: str) -> str:
    if unit == "byte":
        if abs(value) >= 1_000_000:
            return f"{value / 1_000_000:.2f}MB/frame"
        if abs(value) >= 1_000:
            return f"{value / 1_000:.1f}KB/frame"
        return f"{value:.0f}B/frame"
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.2f}M {unit}/frame"
    if abs(value) >= 1_000:
        return f"{value / 1_000:.1f}K {unit}/frame"
    return f"{value:.1f} {unit}/frame"


def _metrics_for_summary(summary) -> tuple[dict, dict]:
    metrics = {}
    display = {}
    for name, label, decimals, unit in SEGMENT_METRICS:
        stat = summary.get(name)
        if stat is not None:
            metrics[name] = {
                "avg": stat.avg,
                "p95": stat.p95,
                "min": stat.minimum,
                "max": stat.maximum,
                "count": stat.count,
                "unit": stat.unit,
            }
        display[name] = _format_avg(stat, decimals, unit)
    return metrics, display


def _per_frame_stats(summary) -> tuple[dict, dict]:
    """Derive per-frame values by dividing rate metrics by the FPS average."""
    metrics = {}
    display = {}
    fps_stat = summary.get("FPS")
    fps = fps_stat.avg if fps_stat else None
    if not isinstance(fps, (int, float)) or not math.isfinite(fps) or fps <= 0:
        return metrics, display
    for source, name, _label, unit in PER_FRAME_METRICS:
        stat = summary.get(source)
        if (
            stat is None
            or not isinstance(stat.avg, (int, float))
            or not math.isfinite(stat.avg)
        ):
            continue
        value = float(stat.avg) / fps
        metrics[name] = {
            "avg": round(value, 3),
            "unit": f"{unit}/frame",
            "per_frame": True,
        }
        display[name] = _format_per_frame(value, unit)
    return metrics, display


def _columns() -> list[dict]:
    return [
        {
            "metric": name,
            "label": label,
            "decimals": decimals,
            "unit": unit,
        }
        for name, label, decimals, unit in SEGMENT_METRICS
    ]


def _per_frame_columns() -> list[dict]:
    return [
        {"metric": name, "label": label, "per_frame": True}
        for _source, name, label, _unit in PER_FRAME_METRICS
    ]


def _build_range(
    scene: str,
    start: float,
    end: float,
    *,
    label: str | None = None,
    target_fps: float | None = None,
    adapter: PerfCattleAdapter,
) -> dict:
    resolved_label = label or f"{start:.2f}s–{end:.2f}s"
    summary = adapter.build(
        scene,
        target_fps=target_fps,
        start=start,
        end=end,
        segment_label=resolved_label,
    )
    metrics, display = _metrics_for_summary(summary)
    pf_metrics, pf_display = _per_frame_stats(summary)
    metrics.update(pf_metrics)
    display.update(pf_display)
    return {
        "label": resolved_label,
        "start": start,
        "end": end,
        "duration": round(max(0.0, end - start), 3),
        "metrics": metrics,
        "display": display,
    }


def build_segment_analysis(
    scene: str,
    *,
    target_fps: float | None = None,
    log_io: LogIO | None = None,
) -> dict:
    """Return tag list, segment list, and a compact set of per-segment metrics."""
    log_io = log_io or LogIO()
    tags = log_io.get_tags(scene)
    raw_segments = log_io.get_segments(scene)
    adapter = PerfCattleAdapter(log_io)
    segments = []
    for segment in raw_segments:
        analysis = _build_range(
            scene,
            segment["start"],
            segment["end"],
            label=segment["label"],
            target_fps=target_fps,
            adapter=adapter,
        )
        segments.append(
            {
                **segment,
                "metrics": analysis["metrics"],
                "display": analysis["display"],
            }
        )
    return {
        "scene": scene,
        "tags": tags,
        "segments": segments,
        "columns": _columns() + _per_frame_columns(),
    }


def build_interval_analysis(
    scene: str,
    start: float,
    end: float,
    *,
    label: str | None = None,
    target_fps: float | None = None,
    log_io: LogIO | None = None,
) -> dict:
    """Analyze an arbitrary selected time range, not only predefined tags."""
    log_io = log_io or LogIO()
    analysis = _build_range(
        scene,
        start,
        end,
        label=label,
        target_fps=target_fps,
        adapter=PerfCattleAdapter(log_io),
    )
    return {
        "scene": scene,
        **analysis,
        "columns": _columns() + _per_frame_columns(),
    }


def load_segment_analysis(scene: str, target_fps: float | None = None) -> dict | None:
    try:
        return build_segment_analysis(scene, target_fps=target_fps)
    except Exception as exc:
        logger.debug("agent: cannot build segment analysis for %s: %s", scene, exc)
        return None
