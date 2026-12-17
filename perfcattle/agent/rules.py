"""Deterministic bottleneck rules for PerfCattle scene summaries."""
from __future__ import annotations

from perfcattle.agent.models import BottleneckIssue, MetricStats, ProfileSummary


SEVERITY_SCORE = {
    "high": 90,
    "medium": 60,
    "low": 30,
    "info": 10,
}


def _fmt(value: float, suffix: str = "") -> str:
    if abs(value) >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B{suffix}"
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.2f}M{suffix}"
    if abs(value) >= 1_000:
        return f"{value:,.0f}{suffix}"
    return f"{value:.2f}{suffix}"


def _issue(
    *,
    title: str,
    severity: str,
    metric: MetricStats,
    evidence: str,
    interpretation: str,
    recommendation: str,
    confidence: str = "medium",
    extra_score: float = 0,
) -> BottleneckIssue:
    return BottleneckIssue(
        title=title,
        severity=severity,
        score=SEVERITY_SCORE[severity] + extra_score,
        metric=metric.name,
        evidence=evidence,
        interpretation=interpretation,
        recommendation=recommendation,
        confidence=confidence,
    )


def _metric(summary: ProfileSummary, name: str) -> MetricStats | None:
    return summary.get(name)


def _fps_target_message(summary: ProfileSummary, fps: MetricStats):
    """Return (severity, title, interpretation) for the target FPS rules."""
    target = summary.target_fps
    if target:
        if fps.avg < target * 0.9:
            return (
                "high",
                f"FPS 低于目标帧率 {target:g} 的 90%",
                f"平均 FPS 低于目标 {target:g} 的 90%，帧率已明显不达标，需要优先缩小 CPU/GPU/同步等待范围。",
            )
        if fps.avg < target:
            return (
                "medium",
                f"FPS 未达到目标帧率 {target:g}",
                f"平均 FPS 达到目标 {target:g} 的 90%，但尚未达到目标，需要结合 P95/min 与 GPU/CPU 指标判断边界。",
            )
        return None
    if fps.avg < 30:
        return (
            "high",
            "FPS 低于 30（未提供目标 FPS，按常见档位判断）",
            "帧率已经跌破常见 30 FPS 档位，需要优先缩小 CPU/GPU/同步等待范围。",
        )
    if fps.avg < 45:
        return (
            "medium",
            "FPS 处在 30 FPS 附近（未提供目标 FPS）",
            "帧率在 30-45 FPS 区间，可能是性能边界、VSync/目标帧率或设备功耗策略共同作用。",
        )
    return None


def evaluate_rules(summary: ProfileSummary) -> list[BottleneckIssue]:
    issues: list[BottleneckIssue] = []
    target = summary.target_fps

    fps = _metric(summary, "FPS")
    if fps:
        message = _fps_target_message(summary, fps)
        if message:
            severity, title, interpretation = message
            issues.append(
                _issue(
                    title=title,
                    severity=severity,
                    metric=fps,
                    evidence=f"avg={_fmt(fps.avg)} FPS, p50={_fmt(fps.p50)}, min={_fmt(fps.minimum)}",
                    interpretation=interpretation,
                    recommendation=(
                        "先结合 GPU 利用率和 shader/texture stall 判断是否 GPU 侧饱和；"
                        "如果 GPU 利用率不高，继续检查 CPU 主线程、VSync、温控或帧率上限。"
                    ),
                    confidence="high",
                    extra_score=5,
                )
            )

    fps_low1 = _metric(summary, "FPS 1% Low")
    if fps_low1 and fps:
        severity = None
        threshold_text = ""
        if target:
            if fps_low1.avg < target * 0.5:
                severity = "high"
            elif fps_low1.avg < target * 0.8:
                severity = "medium"
            threshold_text = f"目标 {target:g} FPS 的 80%"
        elif fps_low1.avg < 30:
            severity = "medium"
            threshold_text = "30 FPS"
        if severity:
            issues.append(
                _issue(
                    title="1% Low FPS 偏低",
                    severity=severity,
                    metric=fps_low1,
                    evidence=f"1% Low={_fmt(fps_low1.avg)} FPS, FPS avg={_fmt(fps.avg)}, 阈值参考={threshold_text}",
                    interpretation=(
                        "平均帧率可能正常，但最慢 1% 样本的平均帧率明显偏低，"
                        "说明存在间歇性帧尖峰、卡顿或负载波动，不能只看平均 FPS。"
                    ),
                    recommendation=(
                        "结合 jank、Unity 慢帧/热点、GC、shader 编译、资源加载和温控排查尖峰来源；"
                        "用 1% Low 而不是仅用平均 FPS 验证优化是否改善稳定性。"
                    ),
                    confidence="medium",
                    extra_score=6,
                )
            )

    linear = _metric(summary, "% Linear Filtered")
    if linear and linear.avg > 80:
        issues.append(
            _issue(
                title="线性纹理过滤占比过高",
                severity="high",
                metric=linear,
                evidence=f"avg={_fmt(linear.avg, '%')}, p95={_fmt(linear.p95, '%')}",
                interpretation="采样几乎全部走 linear filtering，容易把瓶颈推向 texture pipe 和带宽。",
                recommendation="检查高频采样材质、后处理和全屏 pass；能接受画质差异的纹理改 nearest/降低采样次数/降低分辨率，移动端优先压缩和合并采样。",
                confidence="high",
                extra_score=min(9, (linear.avg - 80) / 2),
            )
        )

    stalled = _metric(summary, "% Shaders Stalled")
    if stalled and stalled.avg > 10:
        issues.append(
            _issue(
                title="Shader stall 超过建议阈值",
                severity="high",
                metric=stalled,
                evidence=f"avg={_fmt(stalled.avg, '%')}, p95={_fmt(stalled.p95, '%')}, max={_fmt(stalled.maximum, '%')}",
                interpretation="shader 等待比例偏高，通常与纹理 fetch、缓存未命中、内存访问或长 shader 路径有关。",
                recommendation="从最贵材质和后处理开始减采样、减分支、减纹理读取；优先查看与 Texture Fetch Stall、Texture L1 Miss、Texture Pipes Busy 的相关性。",
                confidence="high",
                extra_score=min(12, stalled.avg - 10),
            )
        )

    texture_pipes = _metric(summary, "% Texture Pipes Busy")
    if texture_pipes and texture_pipes.avg >= 60:
        issues.append(
            _issue(
                title="Texture pipe 压力偏高",
                severity="medium",
                metric=texture_pipes,
                evidence=f"avg={_fmt(texture_pipes.avg, '%')}, p95={_fmt(texture_pipes.p95, '%')}",
                interpretation="纹理单元持续繁忙，结合高 linear filtering 时更像纹理采样成本主导。",
                recommendation="减少每片元纹理采样、降低 RenderTexture/后处理分辨率、压缩纹理并检查 mipmap；URP 中重点检查 Renderer Feature 和全屏 blit 链。",
                confidence="high",
                extra_score=min(15, (texture_pipes.avg - 60) / 2),
            )
        )

    texture_fetch = _metric(summary, "% Texture Fetch Stall")
    if texture_fetch and texture_fetch.avg > 2:
        severity = "medium" if texture_fetch.avg < 16 else "high"
        issues.append(
            _issue(
                title="Texture fetch stall 高于理想值",
                severity=severity,
                metric=texture_fetch,
                evidence=f"avg={_fmt(texture_fetch.avg, '%')}, p95={_fmt(texture_fetch.p95, '%')}, max={_fmt(texture_fetch.maximum, '%')}",
                interpretation="纹理读取等待超过理想 2%，说明 shader 有一定纹理取数等待。",
                recommendation="检查大纹理、无 mipmap、采样 cache locality 差和过多全屏采样；优先优化被频繁采样的材质和后处理 pass。",
                confidence="medium",
                extra_score=min(10, texture_fetch.avg),
            )
        )

    system_memory = _metric(summary, "% Stalled on System Memory")
    if system_memory and system_memory.avg > 2:
        issues.append(
            _issue(
                title="Shader 等待系统内存",
                severity="high" if system_memory.avg > 10 else "medium",
                metric=system_memory,
                evidence=f"avg={_fmt(system_memory.avg, '%')}, p95={_fmt(system_memory.p95, '%')}",
                interpretation="shader 有较高比例停等在系统内存访问上，更接近带宽、缓存未命中或资源 eviction 问题。",
                recommendation="检查大纹理/大 buffer、RenderTexture 反复读写、缺少 mipmap 和全屏 pass；降低分辨率和资源位宽，改善 cache locality。",
                confidence="medium",
                extra_score=min(12, system_memory.avg),
            )
        )

    texture_l1 = _metric(summary, "% Texture L1 Miss")
    if texture_l1 and texture_l1.avg > 50:
        issues.append(
            _issue(
                title="Texture L1 miss 偏高",
                severity="medium",
                metric=texture_l1,
                evidence=f"avg={_fmt(texture_l1.avg, '%')}, p95={_fmt(texture_l1.p95, '%')}",
                interpretation="纹理 L1 未命中率高于经验区间，采样局部性可能较差。",
                recommendation="检查 mipmap、纹理压缩、atlas 排布和采样器使用；减少随机 UV 采样和高分辨率纹理采样。",
                confidence="medium",
                extra_score=min(8, (texture_l1.avg - 50) / 5),
            )
        )

    texture_l2 = _metric(summary, "% Texture L2 Miss")
    if texture_l2 and texture_l2.avg > 40:
        issues.append(
            _issue(
                title="Texture L2 miss 偏高",
                severity="medium",
                metric=texture_l2,
                evidence=f"avg={_fmt(texture_l2.avg, '%')}, p95={_fmt(texture_l2.p95, '%')}",
                interpretation="纹理 L2 未命中率高于经验值，可能进一步落到系统内存读取。",
                recommendation="检查大纹理和临时 RenderTexture 占用、纹理压缩与 mipmap；减少不必要的全屏采样和资源切换。",
                confidence="medium",
                extra_score=min(8, (texture_l2.avg - 40) / 5),
            )
        )

    prim_rejected = _metric(summary, "% Prims Trivially Rejected")
    if prim_rejected and prim_rejected.avg > 2:
        issues.append(
            _issue(
                title="图元 trivially rejected 比例异常高",
                severity="high" if prim_rejected.avg > 30 else "medium",
                metric=prim_rejected,
                evidence=f"avg={_fmt(prim_rejected.avg, '%')}, p95={_fmt(prim_rejected.p95, '%')}",
                interpretation="大量图元被快速剔除，可能存在不可见网格提交、裁剪/遮挡前仍发起 draw 或场景包围盒异常。",
                recommendation="检查摄像机外物体、LOD/occlusion culling、粒子/特效包围盒和批处理后的大包围盒；减少无效 draw 提交。",
                confidence="medium",
                extra_score=min(15, prim_rejected.avg / 8),
            )
        )

    prim_clipped = _metric(summary, "% Prims Clipped")
    if prim_clipped and prim_clipped.avg > 2:
        issues.append(
            _issue(
                title="图元硬件裁剪比例偏高",
                severity="high" if prim_clipped.avg > 10 else "medium",
                metric=prim_clipped,
                evidence=f"avg={_fmt(prim_clipped.avg, '%')}, p95={_fmt(prim_clipped.p95, '%')}",
                interpretation="GPU 需要为较多图元生成裁剪后的新图元，通常意味着大量几何跨过 viewport/guardband 边界。",
                recommendation="评估 UI、粒子和大尺寸网格是否过度跨越视口；结合 Average Polygon Area 和 Pre-clipped Polygons 判断几何提交质量。",
                confidence="medium",
                extra_score=min(12, prim_clipped.avg / 2),
            )
        )

    reused = _metric(summary, "Reused Vertices / Second")
    if reused and reused.avg <= 0:
        issues.append(
            _issue(
                title="顶点复用计数为 0",
                severity="medium",
                metric=reused,
                evidence=f"avg={_fmt(reused.avg)}, max={_fmt(reused.maximum)}",
                interpretation="指标显示没有顶点复用，可能是未使用 indexed mesh、动态网格路径不可复用，或该 counter 在当前捕获下不可用。",
                recommendation="确认 Unity Mesh 使用 index buffer，避免逐帧重建无法复用的网格；若项目确实使用索引，标记为数据可用性问题并结合 Vertices Shaded 判断。",
                confidence="medium",
                extra_score=8,
            )
        )

    polygon_area = _metric(summary, "Average Polygon Area")
    if polygon_area and polygon_area.avg > 4096:
        issues.append(
            _issue(
                title="平均多边形面积过大",
                severity="medium",
                metric=polygon_area,
                evidence=f"avg={_fmt(polygon_area.avg)}, p95={_fmt(polygon_area.p95)}",
                interpretation="平均图元面积远大于常规小三角场景，可能由全屏三角形、超大 UI/后处理 pass 或异常网格主导。注意 Adreno TBDR 的 bin 计数会放大该指标。",
                recommendation="如果是后处理全屏 pass，应继续关注纹理/带宽；如果是场景网格，检查过大三角形、UI overdraw 和不合理 mesh 拆分。",
                confidence="low",
                extra_score=min(10, polygon_area.avg / 20000),
            )
        )

    efu = _metric(summary, "% Time EFUs Working")
    if efu and efu.avg < 20:
        issues.append(
            _issue(
                title="EFU 利用偏低",
                severity="low",
                metric=efu,
                evidence=f"avg={_fmt(efu.avg, '%')}, p95={_fmt(efu.p95, '%')}",
                interpretation="特殊函数单元利用低，不一定是坏事；与 shader busy/stall 组合看，当前更像纹理等待而不是 EFU 饱和。",
                recommendation="不要单独围绕 EFU 优化；先处理 texture filtering、texture pipe 和 shader stall。",
                confidence="medium",
            )
        )

    alu_capacity = _metric(summary, "% Shader ALU Capacity Utilized")
    shader_busy = _metric(summary, "% Shaders Busy")
    if alu_capacity and shader_busy and alu_capacity.avg < 50 and shader_busy.avg > 70:
        issues.append(
            _issue(
                title="Shader 忙但 ALU 利用不高",
                severity="medium",
                metric=alu_capacity,
                evidence=f"ALU capacity avg={_fmt(alu_capacity.avg, '%')}, Shaders Busy avg={_fmt(shader_busy.avg, '%')}",
                interpretation="shader 管线很忙，但 ALU 没被充分吃满，常见原因是纹理、内存或同步等待。",
                recommendation="优先按非 ALU 瓶颈处理：减少纹理读取、改善 mipmap/cache locality、检查 render target 读写和后处理链。",
                confidence="high",
                extra_score=6,
            )
        )

    wave = _metric(summary, "% Wave Context Occupancy")
    if wave and wave.avg < 50:
        issues.append(
            _issue(
                title="Wave context 占用偏低",
                severity="low",
                metric=wave,
                evidence=f"avg={_fmt(wave.avg, '%')}, p95={_fmt(wave.p95, '%')}",
                interpretation="平均 wave context 占用低于经验值，可能限制 shader 的延迟隐藏能力。",
                recommendation="检查 shader 寄存器/共享内存占用、小 draw 过多和低分辨率/低负载场景；确认是否有足够的并行 shader 工作。",
                confidence="low",
            )
        )

    gpu_util = _metric(summary, "GPU % Utilization")
    fps_limit = target if target else 45
    if gpu_util and fps and gpu_util.avg < 40 and fps.avg < fps_limit:
        issues.append(
            _issue(
                title="GPU 总利用率不高但 FPS 不高",
                severity="info",
                metric=gpu_util,
                evidence=f"GPU Util avg={_fmt(gpu_util.avg, '%')}, FPS avg={_fmt(fps.avg)}",
                interpretation="整体 GPU 利用率不高，说明瓶颈可能不是简单 GPU 满载；也可能被目标帧率上限、VSync、CPU、温控或采集口径限制。",
                recommendation="同步检查 Unity Profiler CPU 主线程/RenderThread、目标帧率、设备温控和系统 CPU 指标。",
                confidence="medium",
            )
        )

    if gpu_util and fps and gpu_util.avg >= 80 and fps.avg < fps_limit:
        issues.append(
            _issue(
                title="GPU 利用率高且帧率不达标",
                severity="medium",
                metric=gpu_util,
                evidence=f"GPU Util avg={_fmt(gpu_util.avg, '%')}, FPS avg={_fmt(fps.avg)}",
                interpretation="GPU 利用率较高，当前证据更偏向 GPU 侧饱和；但单靠该指标仍不足以排除 CPU/同步限制。",
                recommendation="结合 shader stall、texture fetch、带宽和频率一起判断；优先降低 render scale、后处理与纹理采样做 A/B 验证。",
                confidence="medium",
                extra_score=4,
            )
        )

    bus_busy = _metric(summary, "GPU % Bus Busy")
    if bus_busy and bus_busy.avg > 90 and fps and fps.avg < fps_limit:
        issues.append(
            _issue(
                title="GPU 总线繁忙度接近饱和",
                severity="medium",
                metric=bus_busy,
                evidence=f"GPU Bus Busy avg={_fmt(bus_busy.avg, '%')}, FPS avg={_fmt(fps.avg)}",
                interpretation="GPU 总线下行/上行压力较高，可能和纹理、render target 读写或顶点读取有关。",
                recommendation="结合 Read/Write Total、SP/Texture/Vertex Memory Read 和 cache miss 判断；优先减少 render target 读写、压缩纹理和降低分辨率。",
                confidence="medium",
            )
        )

    cpu_sys = _metric(summary, "CPU System (%)")
    cpu_app = _metric(summary, "CPU App (%)")
    cpu_metric = cpu_sys or cpu_app
    if (cpu_sys and cpu_sys.avg > 85) or (cpu_app and cpu_app.avg > 85):
        if fps and fps.avg < fps_limit:
            issues.append(
                _issue(
                    title="CPU 占用偏高且帧率不达标",
                    severity="medium",
                    metric=cpu_metric,
                    evidence=(
                        f"CPU Sys avg={_fmt(cpu_sys.avg, '%') if cpu_sys else 'N/A'}, "
                        f"CPU App avg={_fmt(cpu_app.avg, '%') if cpu_app else 'N/A'}, "
                        f"FPS avg={_fmt(fps.avg)}"
                    ),
                    interpretation="CPU 占用较高，不能把问题只归因到 GPU；需要确认主线程、RenderThread 或系统调度是否成为限制。",
                    recommendation="用 Unity Profiler 检查 CPU 主线程/RenderThread，确认是否存在脚本、GC、同步等待或 VSync 限制。",
                    confidence="medium",
                )
            )

    unity_cpu = _metric(summary, "Unity CPU Frame Time (ms)")
    unity_gpu = _metric(summary, "Unity GPU Frame Time (ms)")
    if unity_cpu and unity_gpu and unity_cpu.avg > unity_gpu.avg * 1.2:
        if fps and fps.avg < fps_limit:
            issues.append(
                _issue(
                    title="Unity CPU 帧时间高于 GPU",
                    severity="medium",
                    metric=unity_cpu,
                    evidence=f"CPU avg={_fmt(unity_cpu.avg, ' ms')}, GPU avg={_fmt(unity_gpu.avg, ' ms')}",
                    interpretation="Unity 帧时间拆分显示 CPU 侧高于 GPU，当前更偏 CPU/RenderThread 或同步等待方向。",
                    recommendation="对照 Unity Profiler 主线程与 RenderThread 热点，检查脚本、GC、物理、UI 和提交线程等待。",
                    confidence="medium",
                )
            )

    thermal_gpu = _metric(summary, "Thermal GPU (C)")
    if thermal_gpu and thermal_gpu.avg > 80 and fps and fps.avg < fps_limit:
        issues.append(
            _issue(
                title="GPU 温度偏高且帧率不达标",
                severity="info",
                metric=thermal_gpu,
                evidence=f"avg={_fmt(thermal_gpu.avg, '°C')}, max={_fmt(thermal_gpu.maximum, '°C')}, FPS avg={_fmt(fps.avg)}",
                interpretation="GPU 温度较高，存在热降频风险；但仅凭当前聚合 counter 不能确认温度与帧率之间的因果关系。",
                recommendation="补采温度、GPU 频率和帧率时间序列，比较降频前后的 FPS，再做长稳压测确认。",
                confidence="low",
            )
        )

    return sorted(issues, key=lambda issue: issue.score, reverse=True)


def detect_data_gaps(summary: ProfileSummary) -> list[str]:
    """List data gaps that materially limit the local/LLM diagnosis."""
    gaps: list[str] = []
    checks = (
        ("FPS", "缺少 FPS 时间序列"),
        ("% Shaders Stalled", "缺少 shader stall 指标"),
        ("% Texture L1 Miss", "缺少纹理 cache miss 指标"),
        ("Pre-clipped Polygons / Second", "缺少 Adreno TSE primitive counters"),
        ("CPU App (%)", "缺少 CPU 指标"),
        ("Unity CPU Frame Time (ms)", "缺少 Unity Profiler 逐帧指标（如需检查 CPU/GPU 帧耗时，请在采集页启用 Unity 采集）"),
        ("% Linear Filtered", "缺少 `% Linear Filtered`（旧版采集或未采集 TP 过滤计数）"),
        ("% Nearest Filtered", "缺少 `% Nearest Filtered`（旧版采集或未采集 TP 过滤计数）"),
        (
            "% Time Shading Fragments",
            "缺少 `% Time Shading Fragments`（旧版采集或未采集 SP stage 计数）",
        ),
        (
            "% Time Shading Vertices",
            "缺少 `% Time Shading Vertices`（旧版采集或未采集 SP stage 计数）",
        ),
        (
            "Submitted Triangles / Second",
            "缺少 `Submitted Triangles / Second`（旧版采集或未采集 TSE 计数）",
        ),
        (
            "Rasterized Triangles / Second",
            "缺少 `Rasterized Triangles / Second`（旧版采集或未采集 LRZ/TSE 计数）",
        ),
    )
    for metric, message in checks:
        if summary.get(metric) is None:
            gaps.append(message)
    if summary.get("GPU % Utilization") is None:
        if (
            summary.get("GPU Busy (sysfs %)") is not None
            or summary.get("GPU Usage (KGSL Busy Time %)") is not None
        ):
            gaps.append(
                "缺少 GPU % Utilization（Snapdragon 最大频率归一化口径；"
                "当前只有 KGSL/系统忙时间指标，可能因 max_gpuclk 不可读而无法归一化）"
            )
        else:
            gaps.append("缺少 GPU 利用率指标（需要 Adreno 硬件计数器或 KGSL busy 指标）")
    if (
        summary.get("Thermal GPU (C)") is None
        and summary.get("GPU Temperature (C)") is None
    ):
        gaps.append("缺少 GPU 温度")
    if summary.duration_seconds is None:
        gaps.append("无法从日志时间戳计算采集时长")
    if not summary.target_fps:
        gaps.append("未提供目标 FPS（可在分析页填写；当前帧率规则按 30/45 FPS 经验档位）")
    return gaps
