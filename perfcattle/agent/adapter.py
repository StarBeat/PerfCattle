"""Adapt PerfCattle scene logs to the analysis agent's metric summary."""
from __future__ import annotations

import math
from dataclasses import dataclass

from logzero import logger

from perfcattle.agent.models import (
    ProfileSummary,
    build_metric_stats,
    ordered_categories,
)
from perfcattle.report.log_io import LogIO


@dataclass(frozen=True)
class MetricSpec:
    metric: str
    category: str
    unit: str | None = None
    multiplier: float = 1.0


NORMAL_LOG_SPECS = (
    ("fps.log", "FPS", "Frame", "fps"),
    ("jank.log", "Jank Count", "Frame", "count"),
    ("cpu_app.log", "CPU App (%)", "CPU", "percent"),
    ("cpu_sys.log", "CPU System (%)", "CPU", "percent"),
    ("mem_total.log", "Memory Total (MB)", "Memory", "MB"),
    ("mem_swap.log", "Memory Swap (MB)", "Memory", "MB"),
    ("gpu.log", "GPU Usage (KGSL Busy Time %)", "GPU General", "percent"),
    ("thermal_cpu.log", "Thermal CPU (C)", "Thermal", "celsius"),
    ("thermal_gpu.log", "Thermal GPU (C)", "Thermal", "celsius"),
    ("thermal_memory.log", "Thermal Memory (C)", "Thermal", "celsius"),
    ("thermal_battery.log", "Thermal Battery (C)", "Thermal", "celsius"),
    ("battery_tem.log", "Battery Temperature (C)", "Thermal", "celsius"),
    ("upflow.log", "Network Upload (KB/s)", "Network", "KB/s"),
    ("downflow.log", "Network Download (KB/s)", "Network", "KB/s"),
    ("file_read.log", "File Read (KB/s)", "File IO", "KB/s"),
    ("file_write.log", "File Write (KB/s)", "File IO", "KB/s"),
)


GPU_STATS_SPECS: dict[str, MetricSpec] = {
    "gpu_util_pct": MetricSpec("GPU % Utilization", "GPU General", "percent"),
    "gpu_max_freq_mhz": MetricSpec(
        "GPU Max Frequency (MHz)", "GPU General", "MHz"
    ),
    "gpu_util": MetricSpec("GPU Busy (sysfs %)", "GPU General", "percent"),
    "gpu_clock": MetricSpec("GPU Clock (MHz)", "GPU General", "MHz"),
    "gpu_freq_mhz": MetricSpec("GPU Frequency (MHz)", "GPU General", "MHz"),
    "gpu_bus": MetricSpec("GPU Bus Vote (MHz)", "GPU General", "MHz"),
    "gpu_bus_busy_pct": MetricSpec("GPU % Bus Busy", "GPU General", "percent"),
    "gpu_temp": MetricSpec("GPU Temperature (C)", "GPU General", "celsius"),
    "gpu_mem_total": MetricSpec("GPU Memory Global (MB)", "GPU Memory", "MB"),
    "gpu_mem_app": MetricSpec("GPU Memory App (MB)", "GPU Memory", "MB"),
    "gpu_bw_read": MetricSpec(
        "Read Total (Bytes/sec)", "GPU Memory Stats", "bytes/sec", 1_000_000
    ),
    "gpu_bw_write": MetricSpec(
        "Write Total (Bytes/sec)", "GPU Memory Stats", "bytes/sec", 1_000_000
    ),
    "sp_mem_read_mbps": MetricSpec(
        "SP Memory Read (Bytes/Second)", "GPU Memory Stats", "bytes/sec", 1_000_000
    ),
    "texture_mem_read_mbps": MetricSpec(
        "Texture Memory Read BW (Bytes/Second)",
        "GPU Memory Stats",
        "bytes/sec",
        1_000_000,
    ),
    "vertex_mem_read_mbps": MetricSpec(
        "Vertex Memory Read (Bytes/Second)",
        "GPU Memory Stats",
        "bytes/sec",
        1_000_000,
    ),
    "avg_bytes_per_fragment": MetricSpec("Avg Bytes / Fragment", "GPU Memory Stats", "bytes"),
    "avg_bytes_per_vertex": MetricSpec("Avg Bytes / Vertex", "GPU Memory Stats", "bytes"),
    "shaders_busy_pct": MetricSpec("% Shaders Busy", "GPU Shader Processing", "percent"),
    "shaders_stalled_pct": MetricSpec("% Shaders Stalled", "GPU Shader Processing", "percent"),
    "linear_filtered_pct": MetricSpec(
        "% Linear Filtered", "GPU Shader Processing", "percent"
    ),
    "nearest_filtered_pct": MetricSpec(
        "% Nearest Filtered", "GPU Shader Processing", "percent"
    ),
    "time_shading_fragments_pct": MetricSpec(
        "% Time Shading Fragments", "GPU Shader Processing", "percent"
    ),
    "time_shading_vertices_pct": MetricSpec(
        "% Time Shading Vertices", "GPU Shader Processing", "percent"
    ),
    "stalled_on_system_memory_pct": MetricSpec(
        "% Stalled on System Memory", "GPU Stalls", "percent"
    ),
    "shader_alu_capacity_pct": MetricSpec(
        "% Shader ALU Capacity Utilized", "GPU Shader Processing", "percent"
    ),
    "time_compute_pct": MetricSpec("% Time Compute", "GPU Shader Processing", "percent"),
    "time_alus_working_pct": MetricSpec(
        "% Time ALUs Working", "GPU Shader Processing", "percent"
    ),
    "load_store_utilization_pct": MetricSpec(
        "Load-Store Utilization", "GPU Shader Processing", "percent"
    ),
    "texture_pipes_busy_pct": MetricSpec(
        "% Texture Pipes Busy", "GPU Shader Processing", "percent"
    ),
    "wave_context_occupancy_pct": MetricSpec(
        "% Wave Context Occupancy", "GPU Shader Processing", "percent"
    ),
    "kernel_load_cycles_pct": MetricSpec(
        "% Kernel Load Cycles", "GPU Shader Processing", "percent"
    ),
    "image_read_l2_hit_pct": MetricSpec(
        "% Image Read L2 Hit", "GPU Stalls", "percent"
    ),
    "l1_hit_pct": MetricSpec("% L1 Hit", "GPU Stalls", "percent"),
    "texture_l1_miss_pct": MetricSpec("% Texture L1 Miss", "GPU Stalls", "percent"),
    "texture_l2_miss_pct": MetricSpec("% Texture L2 Miss", "GPU Stalls", "percent"),
    "texture_fetch_stall_pct": MetricSpec(
        "% Texture Fetch Stall", "GPU Stalls", "percent"
    ),
    "vertex_fetch_stall_pct": MetricSpec("% Vertex Fetch Stall", "GPU Stalls", "percent"),
    "instruction_cache_miss_pct": MetricSpec(
        "% Instruction Cache Miss", "GPU Stalls", "percent"
    ),
    # Primitive-processing counters added to the helper in the same release.
    "pre_clipped_polygons_per_sec": MetricSpec(
        "Pre-clipped Polygons / Second", "GPU Primitive Processing", "polygons/s"
    ),
    "prims_trivially_rejected_pct": MetricSpec(
        "% Prims Trivially Rejected", "GPU Primitive Processing", "percent"
    ),
    "prims_clipped_pct": MetricSpec(
        "% Prims Clipped", "GPU Primitive Processing", "percent"
    ),
    "average_vertices_per_polygon": MetricSpec(
        "Average Vertices / Polygon", "GPU Primitive Processing", "vertices/polygon"
    ),
    "average_polygon_area": MetricSpec(
        "Average Polygon Area", "GPU Primitive Processing", "pixels/polygon"
    ),
    "reused_vertices_per_sec": MetricSpec(
        "Reused Vertices / Second", "GPU Primitive Processing", "vertices/s"
    ),
    "visible_primitive_bins_per_sec": MetricSpec(
        "Visible Primitive Bins / Second", "GPU Primitive Processing", "bins/s"
    ),
    "submitted_prims_per_sec": MetricSpec(
        "Submitted Triangles / Second", "GPU Primitive Processing", "triangles/s"
    ),
    "bv_prims_per_sec": MetricSpec(
        "Binning Pass Triangles / Second", "GPU Primitive Processing", "triangles/s"
    ),
    "render_pass_prims_per_sec": MetricSpec(
        "Render Pass Triangles / Second", "GPU Primitive Processing", "triangles/s"
    ),
    "rasterized_prims_per_sec": MetricSpec(
        "Rasterized Triangles / Second", "GPU Primitive Processing", "triangles/s"
    ),
    "lrz_prims_killed_per_sec": MetricSpec(
        "LRZ Primitives Killed / Second", "GPU Primitive Processing", "prims/s"
    ),
    "lrz_pixel_killed_pct": MetricSpec(
        "% LRZ Pixel Killed", "GPU Primitive Processing", "percent"
    ),
}


UNITY_METRIC_SPECS: dict[str, MetricSpec] = {
    "cpu_frame_ms": MetricSpec("Unity CPU Frame Time (ms)", "Unity", "ms"),
    "gpu_frame_ms": MetricSpec("Unity GPU Frame Time (ms)", "Unity", "ms"),
    "render_frame_ms": MetricSpec("Unity Render Thread Frame Time (ms)", "Unity", "ms"),
    "cpu_total_ms": MetricSpec("Unity CPU Total Frame Time (ms)", "Unity", "ms"),
    "draw_calls": MetricSpec("Unity Draw Calls", "Unity", "count"),
    "setpass_calls": MetricSpec("Unity SetPass Calls", "Unity", "count"),
    "batches": MetricSpec("Unity Batches", "Unity", "count"),
    "static_batches": MetricSpec("Unity Static Batches", "Unity", "count"),
    "dynamic_batches": MetricSpec("Unity Dynamic Batches", "Unity", "count"),
    "instanced_batches": MetricSpec("Unity Instanced Batches", "Unity", "count"),
    "static_batched_draws": MetricSpec("Unity Static Batched Draws", "Unity", "count"),
    "dynamic_batched_draws": MetricSpec("Unity Dynamic Batched Draws", "Unity", "count"),
    "instanced_batched_draws": MetricSpec("Unity Instanced Batched Draws", "Unity", "count"),
    "triangles": MetricSpec("Unity Triangles", "Unity", "count"),
    "vertices": MetricSpec("Unity Vertices", "Unity", "count"),
    "gc_alloc_kb": MetricSpec("Unity GC Alloc (KB)", "Unity", "KB"),
    "used_memory_mb": MetricSpec("Unity Used Memory (MB)", "Unity", "MB"),
    "render_textures": MetricSpec("Unity Render Textures", "Unity", "count"),
    "render_textures_mb": MetricSpec("Unity Render Textures (MB)", "Unity", "MB"),
    "used_buffers": MetricSpec("Unity Used Buffers", "Unity", "count"),
    "used_buffers_mb": MetricSpec("Unity Used Buffers (MB)", "Unity", "MB"),
    "vertex_upload": MetricSpec("Unity Vertex Uploads", "Unity", "count"),
    "vertex_upload_kb": MetricSpec("Unity Vertex Upload (KB)", "Unity", "KB"),
    "index_upload": MetricSpec("Unity Index Uploads", "Unity", "count"),
    "index_upload_kb": MetricSpec("Unity Index Upload (KB)", "Unity", "KB"),
}


class PerfCattleAdapter:
    """Build a ProfileSummary from a scene directory's PerfCattle logs."""

    def __init__(self, log_io: LogIO | None = None):
        self.log_io = log_io or LogIO()
        self._start: float | None = None
        self._end: float | None = None
        self._json_cache: dict[tuple[str, str], tuple[dict, dict]] = {}
        self._points_cache: dict[tuple[str, str], list] = {}

    def _read_json_lines(self, scene: str, filename: str):
        """Read a JSON-lines log once per adapter (segment analysis calls
        build() repeatedly for the same scene; re-parsing the multi-MB
        gpu_stats/unity_stats logs for every segment is needlessly slow)."""
        key = (scene, filename)
        cached = self._json_cache.get(key)
        if cached is None:
            cached = self.log_io.read_json_lines(scene, filename)
            self._json_cache[key] = cached
        return cached

    def _in_range(self, x: float) -> bool:
        if self._start is not None and x < self._start:
            return False
        if self._end is not None and x > self._end:
            return False
        return True

    def _read_normal_log(self, scene: str, filename: str) -> list[float]:
        cache_key = (scene, filename)
        points = self._points_cache.get(cache_key)
        if points is None:
            try:
                points, _ = self.log_io.readLog(scene, filename)
            except Exception as exc:  # missing/corrupt logs are normal for older captures
                logger.debug("agent adapter: cannot read %s/%s: %s", scene, filename, exc)
                return []
            self._points_cache[cache_key] = points
        return [
            float(point["y"])
            for point in points
            if self._in_range(point.get("x", 0.0))
            and isinstance(point.get("y"), (int, float))
            and math.isfinite(point["y"])
        ]

    def _add_metric(self, metrics, spec: MetricSpec, values, raw_name: str):
        if not values:
            return
        if spec.multiplier != 1.0:
            values = [value * spec.multiplier for value in values]
        stats = build_metric_stats(
            spec.metric,
            spec.category,
            values,
            unit=spec.unit,
            raw_names=(raw_name,),
        )
        if stats is not None:
            metrics[spec.metric] = stats

    def _add_gpu_stats(self, scene: str, metrics, used_files: set[str]):
        try:
            charts, values_by_key = self._read_json_lines(scene, "gpu_stats.log")
        except Exception as exc:
            logger.debug("agent adapter: cannot read %s/gpu_stats.log: %s", scene, exc)
            return
        if not values_by_key:
            return
        used_files.add("gpu_stats.log")
        for key in values_by_key:
            points = charts.get(key) or []
            clean = [
                float(point["y"])
                for point in points
                if self._in_range(point.get("x", 0.0))
                and isinstance(point.get("y"), (int, float))
                and math.isfinite(point["y"])
            ]
            if not clean:
                continue
            spec = GPU_STATS_SPECS.get(key)
            if spec is None:
                spec = MetricSpec("GPU Counter: {}".format(key), "GPU Counters", None)
            self._add_metric(metrics, spec, clean, key)

    def _add_unity_stats(self, scene: str, metrics, used_files: set[str]):
        try:
            charts, values_by_key = self._read_json_lines(scene, "unity_stats.log")
        except Exception as exc:
            logger.debug("agent adapter: cannot read %s/unity_stats.log: %s", scene, exc)
            return
        if not values_by_key:
            return
        used_files.add("unity_stats.log")
        for key, spec in UNITY_METRIC_SPECS.items():
            points = charts.get(key) or []
            clean = [
                float(point["y"])
                for point in points
                if self._in_range(point.get("x", 0.0))
                and isinstance(point.get("y"), (int, float))
                and math.isfinite(point["y"])
            ]
            if clean:
                self._add_metric(metrics, spec, clean, key)

    def build(
        self,
        scene: str,
        target_fps: float | None = None,
        *,
        start: float | None = None,
        end: float | None = None,
        segment_label: str | None = None,
    ) -> ProfileSummary:
        self._start = start
        self._end = end
        metrics = {}
        used_files: set[str] = set()
        fps_values = []

        for filename, metric, category, unit in NORMAL_LOG_SPECS:
            values = self._read_normal_log(scene, filename)
            if values:
                used_files.add(filename)
                spec = MetricSpec(metric, category, unit)
                self._add_metric(metrics, spec, values, filename)
                if filename == "fps.log":
                    fps_values = values

        if fps_values:
            ordered = sorted(fps_values)
            count = max(1, int(round(len(ordered) * 0.01)))
            low1 = sum(ordered[:count]) / float(count)
            metric = build_metric_stats(
                "FPS 1% Low",
                "Frame",
                [low1],
                unit="fps",
                raw_names=("fps.log",),
            )
            if metric is not None:
                metrics["FPS 1% Low"] = metric

        self._add_gpu_stats(scene, metrics, used_files)
        self._add_unity_stats(scene, metrics, used_files)

        segment = None
        duration = None
        if start is not None and end is not None:
            duration = round(max(0.0, float(end) - float(start)), 3)
            segment = {
                "start": start,
                "end": end,
                "label": segment_label
                or f"{start:.2f}s - {end:.2f}s",
            }
        else:
            try:
                origin, max_relative = self.log_io.scene_bounds(scene)
                if origin is not None:
                    duration = round(float(max_relative or 0.0), 3)
            except Exception as exc:
                logger.debug("agent adapter: cannot compute duration for %s: %s", scene, exc)

        return ProfileSummary(
            source=scene,
            source_files=tuple(sorted(used_files)),
            row_count=sum(metric.count for metric in metrics.values()),
            process_names=("PerfCattle",),
            categories=ordered_categories(metrics),
            duration_seconds=duration,
            metrics=dict(sorted(metrics.items())),
            target_fps=target_fps,
            segment=segment,
        )


def build_summary(
    scene: str,
    *,
    target_fps: float | None = None,
    log_io: LogIO | None = None,
    start: float | None = None,
    end: float | None = None,
    segment_label: str | None = None,
) -> ProfileSummary:
    return PerfCattleAdapter(log_io=log_io).build(
        scene,
        target_fps=target_fps,
        start=start,
        end=end,
        segment_label=segment_label,
    )
