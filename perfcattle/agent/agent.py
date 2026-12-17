"""Markdown report rendering and optional LLM call for the PerfCattle agent."""
from __future__ import annotations

import json
from pathlib import Path

from perfcattle.agent.config import AgentConfig
from perfcattle.agent.models import BottleneckIssue, ProfileSummary


PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


def read_prompt_text(path: str | Path | None = None) -> str:
    prompt_path = Path(path) if path is not None else PROMPT_DIR / "EvaluatePrompts"
    if not prompt_path.exists():
        return ""
    return prompt_path.read_text(encoding="utf-8")


def read_system_prompt_text(path: str | Path | None = None) -> str:
    prompt_path = Path(path) if path is not None else PROMPT_DIR / "AgentPrompt"
    if not prompt_path.exists():
        return "你是移动 GPU 性能分析助手，只基于输入的数据分析，不要编造指标。"
    text = prompt_path.read_text(encoding="utf-8").strip()
    return text or "你是移动 GPU 性能分析助手，只基于输入的数据分析，不要编造指标。"


def build_context(
    summary: ProfileSummary,
    issues: list[BottleneckIssue],
    data_gaps: list[str],
    prompt_text: str,
) -> dict:
    # Keep the LLM request small enough for local/slow OpenAI-compatible
    # servers. The metrics are sent once (not duplicated inside ``summary``)
    # and without raw_names, which are only useful for human traceability.
    summary_data = summary.to_context_dict()
    summary_data.pop("metrics", None)
    metric_stats = []
    for metric in summary.metrics.values():
        metric_stats.append(
            {
                "name": metric.name,
                "category": metric.category,
                "count": metric.count,
                "avg": round(metric.avg, 4),
                "min": round(metric.minimum, 4),
                "p50": round(metric.p50, 4),
                "p95": round(metric.p95, 4),
                "max": round(metric.maximum, 4),
                "unit": metric.unit,
            }
        )
    return {
        "summary": summary_data,
        "rule_issues": [issue.to_dict() for issue in issues],
        "data_gaps": data_gaps,
        "metric_stats": metric_stats,
        "evaluation_prompt_excerpt": prompt_text[:1500],
    }


def _metric_line(summary: ProfileSummary, name: str, suffix: str = "") -> str | None:
    metric = summary.get(name)
    if metric is None:
        return None
    return (
        f"- `{name}`: avg={metric.avg:.2f}{suffix}, "
        f"p95={metric.p95:.2f}{suffix}, min={metric.minimum:.2f}{suffix}, "
        f"max={metric.maximum:.2f}{suffix}, n={metric.count}"
    )


def render_rule_report(
    summary: ProfileSummary,
    issues: list[BottleneckIssue],
    data_gaps: list[str],
    *,
    note: str | None = None,
    top_n: int = 8,
) -> str:
    lines: list[str] = []
    lines.append("# PerfCattle 性能分析")
    lines.append("")
    if note:
        lines.append(f"> {note}")
        lines.append("")

    lines.append("## 概览")
    lines.append(f"- 数据源: `{summary.source}`")
    if summary.source_files:
        lines.append(f"- 输入日志: {', '.join(f'`{item}`' for item in summary.source_files)}")
    lines.append(f"- 指标样本数: {summary.row_count}")
    if summary.duration_seconds is not None:
        lines.append(f"- 采集时长: {summary.duration_seconds:.2f}s")
    if summary.segment:
        segment = summary.segment
        lines.append(
            f"- 分析区段: {segment.get('label')} "
            f"({segment.get('start', 0):.2f}s - {segment.get('end', 0):.2f}s)"
        )
    if summary.target_fps:
        lines.append(f"- 目标 FPS: {summary.target_fps:g}")
    else:
        lines.append("- 目标 FPS: 未提供（帧率规则按 30/45 FPS 经验阈值）")
    if summary.categories:
        lines.append(f"- 指标类别: {', '.join(summary.categories)}")
    fps = summary.get("FPS")
    if fps:
        lines.append(
            f"- FPS: avg={fps.avg:.2f}, p50={fps.p50:.2f}, "
            f"p95={fps.p95:.2f}, min={fps.minimum:.2f}, max={fps.maximum:.2f}"
        )
    fps_low1 = summary.get("FPS 1% Low")
    if fps_low1:
        lines.append(f"- FPS 1% Low: {fps_low1.avg:.2f}")
    from perfcattle.agent.segments import _per_frame_stats

    pf_metrics, pf_display = _per_frame_stats(summary)
    if pf_display:
        lines.append(
            "- 每帧指标: "
            + "; ".join(f"{name}={value}" for name, value in pf_display.items())
        )
    lines.append("")

    lines.append("## 瓶颈排序")
    if issues:
        for index, issue in enumerate(issues[:top_n], start=1):
            lines.append(
                f"{index}. **{issue.title}** "
                f"({issue.severity}, confidence={issue.confidence})"
            )
            lines.append(f"   - 指标: `{issue.metric}`")
            lines.append(f"   - 证据: {issue.evidence}")
            lines.append(f"   - 判断: {issue.interpretation}")
            lines.append(f"   - 建议: {issue.recommendation}")
    else:
        lines.append("当前规则没有命中明确的瓶颈条件，继续结合数据缺口和原始曲线判断。")
    lines.append("")

    key_metrics = [
        ("FPS", ""),
        ("FPS 1% Low", ""),
        ("GPU % Utilization", "%"),
        ("GPU % Bus Busy", "%"),
        ("GPU Usage (KGSL Busy Time %)", "%"),
        ("% Shaders Stalled", "%"),
        ("% Texture Pipes Busy", "%"),
        ("% Texture Fetch Stall", "%"),
        ("% Stalled on System Memory", "%"),
        ("% Texture L1 Miss", "%"),
        ("% Texture L2 Miss", "%"),
        ("% Vertex Fetch Stall", "%"),
        ("% Prims Trivially Rejected", "%"),
        ("% Prims Clipped", "%"),
        ("Pre-clipped Polygons / Second", ""),
        ("Submitted Triangles / Second", ""),
        ("Rasterized Triangles / Second", ""),
        ("LRZ Primitives Killed / Second", ""),
        ("% LRZ Pixel Killed", "%"),
        ("Average Polygon Area", ""),
        ("Reused Vertices / Second", ""),
        ("% Shader ALU Capacity Utilized", "%"),
        ("% Shaders Busy", "%"),
        ("GPU Frequency (MHz)", " MHz"),
        ("GPU Temperature (C)", " C"),
        ("CPU App (%)", "%"),
        ("CPU System (%)", "%"),
        ("Thermal GPU (C)", " C"),
        ("Unity CPU Frame Time (ms)", " ms"),
        ("Unity GPU Frame Time (ms)", " ms"),
        ("Unity Draw Calls", ""),
        ("Unity SetPass Calls", ""),
        ("Unity Batches", ""),
        ("Unity Triangles", ""),
        ("Unity Vertices", ""),
        ("Unity GC Alloc (KB)", " KB"),
    ]
    lines.append("## 关键指标快照")
    rendered = [line for name, suffix in key_metrics if (line := _metric_line(summary, name, suffix))]
    if rendered:
        lines.extend(rendered)
    else:
        lines.append("没有可用的关键指标。")
    lines.append("")

    lines.append("## 数据缺口")
    if data_gaps:
        for gap in data_gaps:
            lines.append(f"- {gap}")
    else:
        lines.append("- 未检测到明显的数据缺口。")
    lines.append("")
    lines.append("## 说明")
    lines.append(
        "- 本报告基于采集日志的聚合统计，不能定位到具体材质、Draw Call、GameObject 或 shader。"
    )
    lines.append(
        "- `Pre-clipped Polygons / Second` 是 GPU 硬件裁剪前的输入图元速率；"
        "`Visible Primitive Bins / Second` 受 Adreno TBDR 的 bin 计数影响。"
    )
    lines.append("")
    return "\n".join(lines)


def generate_llm_report(
    summary: ProfileSummary,
    issues: list[BottleneckIssue],
    data_gaps: list[str],
    prompt_text: str,
    *,
    system_prompt_text: str,
    config: AgentConfig,
    top_n: int = 8,
) -> tuple[str, str | None]:
    """Return ``(markdown_report, fallback_reason)``."""
    if not config.api_key:
        return (
            render_rule_report(
                summary,
                issues,
                data_gaps,
                note="未配置 DeepSeek API Key，已输出本地规则分析报告。",
                top_n=top_n,
            ),
            "未配置 DeepSeek API Key",
        )
    try:
        from langchain_core.prompts import ChatPromptTemplate
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        return (
            render_rule_report(
                summary,
                issues,
                data_gaps,
                note=f"未安装 LangChain 依赖，已输出本地规则分析报告: {exc}",
                top_n=top_n,
            ),
            f"未安装 LangChain 依赖: {exc}",
        )

    context = json.dumps(
        build_context(summary, issues, data_gaps, prompt_text),
        ensure_ascii=False,
        default=str,
    )
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt_text),
            (
                "human",
                "请分析下面的 PerfCattle 采集聚合数据。不要要求用户重新提供完整日志。\n\n{context}",
            ),
        ]
    )
    llm = ChatOpenAI(
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.model,
        temperature=config.temperature,
        # reasoning models served through a local gateway can take several
        # minutes even for a compact prompt. The analysis runs in a background
        # job, so allow it time to finish instead of failing at 60 seconds.
        timeout=300,
        max_retries=0,
        max_tokens=4096,
    )
    try:
        response = (prompt | llm).invoke({"context": context})
    except Exception as exc:  # network/API errors must not lose the local report
        return (
            render_rule_report(
                summary,
                issues,
                data_gaps,
                note=f"DeepSeek 调用失败，已输出本地规则分析报告: {exc}",
                top_n=top_n,
            ),
            f"DeepSeek 调用失败: {exc}",
        )
    content = getattr(response, "content", str(response))
    if isinstance(content, list):
        content = "\n".join(str(part) for part in content)
    text = str(content).strip()
    if not text:
        return (
            render_rule_report(
                summary,
                issues,
                data_gaps,
                note="DeepSeek 返回空内容，已输出本地规则分析报告。",
                top_n=top_n,
            ),
            "DeepSeek 返回空内容",
        )
    return text + "\n", None
