"""Small, serialisable models shared by the PerfCattle analysis agent."""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any


def safe_div(numerator: float, denominator: float) -> float:
    if not denominator:
        return math.nan
    return numerator / denominator


@dataclass(frozen=True)
class MetricStats:
    name: str
    category: str
    count: int
    avg: float
    minimum: float
    p50: float
    p95: float
    maximum: float
    unit: str | None = None
    raw_names: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["min"] = data.pop("minimum")
        data["max"] = data.pop("maximum")
        data["raw_names"] = list(self.raw_names)
        return data


@dataclass(frozen=True)
class ProfileSummary:
    source: str
    source_files: tuple[str, ...]
    row_count: int
    process_names: tuple[str, ...]
    categories: tuple[str, ...]
    duration_seconds: float | None
    metrics: dict[str, MetricStats]
    target_fps: float | None = None
    segment: dict[str, Any] | None = None

    def get(self, metric_name: str) -> MetricStats | None:
        return self.metrics.get(metric_name)

    def to_context_dict(self) -> dict[str, Any]:
        fps = self.get("FPS")
        return {
            "source": self.source,
            "source_files": list(self.source_files),
            "row_count": self.row_count,
            "process_names": list(self.process_names),
            "categories": list(self.categories),
            "duration_seconds": self.duration_seconds,
            "target_fps": self.target_fps,
            "segment": self.segment,
            "fps": fps.to_dict() if fps else None,
            "metrics": [metric.to_dict() for metric in self.metrics.values()],
        }


@dataclass(frozen=True)
class BottleneckIssue:
    title: str
    severity: str
    score: float
    metric: str
    evidence: str
    interpretation: str
    recommendation: str
    confidence: str = "medium"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def percentile(sorted_values: list[float], p: float) -> float:
    """Nearest-rank percentile, matching the original agent implementation."""
    if not sorted_values:
        return math.nan
    if len(sorted_values) == 1:
        return sorted_values[0]
    index = round((len(sorted_values) - 1) * p)
    return sorted_values[max(0, min(len(sorted_values) - 1, index))]


def build_metric_stats(
    name: str,
    category: str,
    values: list[float],
    *,
    unit: str | None = None,
    raw_names: tuple[str, ...] = (),
) -> MetricStats | None:
    finite = [float(value) for value in values if isinstance(value, (int, float)) and math.isfinite(value)]
    if not finite:
        return None
    ordered = sorted(finite)
    return MetricStats(
        name=name,
        category=category,
        count=len(finite),
        avg=sum(finite) / len(finite),
        minimum=ordered[0],
        p50=percentile(ordered, 0.5),
        p95=percentile(ordered, 0.95),
        maximum=ordered[-1],
        unit=unit,
        raw_names=raw_names,
    )


def ordered_categories(metrics: dict[str, MetricStats]) -> tuple[str, ...]:
    counts = Counter(metric.category for metric in metrics.values())
    return tuple(category for category, _ in counts.most_common())
