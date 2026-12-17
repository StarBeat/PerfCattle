"""End-to-end tests for the built-in PerfCattle analysis agent."""
from __future__ import annotations

import json
from dataclasses import replace

from flask import Flask

from perfcattle.agent import config as agent_config
from perfcattle.agent.adapter import PerfCattleAdapter
from perfcattle.agent.agent import build_context
from perfcattle.agent.models import ProfileSummary, build_metric_stats
from perfcattle.agent.rules import detect_data_gaps, evaluate_rules
from perfcattle.agent.service import AgentService
from perfcattle.report.log_io import LogIO
from perfcattle.view.apm_api import apm_api as capture_api
from perfcattle.view.apm_api import f as capture_store
from perfcattle.view.agent_api import agent_api


def _write_scene(root, name="scene1"):
    scene = root / "report" / name
    scene.mkdir(parents=True)
    (scene / "fps.log").write_text(
        "10:00:00=58\n10:00:01=60\n", encoding="utf-8"
    )
    (scene / "cpu_sys.log").write_text(
        "10:00:00=20\n10:00:01=30\n", encoding="utf-8"
    )
    (scene / "gpu_stats.log").write_text(
        '10:00:00={"gpu_util_pct":{"value":40.0,"status":"ok"},'
        '"gpu_bw_read":{"value":120.0,"status":"ok"},'
        '"pre_clipped_polygons_per_sec":{"value":1000.0,"status":"ok"},'
        '"prims_clipped_pct":{"value":5.0,"status":"ok"},'
        '"submitted_prims_per_sec":{"value":1000.0,"status":"ok"},'
        '"rasterized_prims_per_sec":{"value":600.0,"status":"ok"},'
        '"lrz_prims_killed_per_sec":{"value":4000.0,"status":"ok"},'
        '"lrz_pixel_killed_pct":{"value":12.5,"status":"ok"},'
        '"linear_filtered_pct":{"value":90.0,"status":"ok"},'
        '"nearest_filtered_pct":{"value":30.0,"status":"ok"},'
        '"time_shading_fragments_pct":{"value":80.0,"status":"ok"},'
        '"time_shading_vertices_pct":{"value":20.0,"status":"ok"},'
        '"gpu_max_freq_mhz":{"value":1200.0,"status":"ok"},'
        '"shaders_stalled_pct":{"value":null,"status":"permission_denied"}}\n'
        '10:00:01={"gpu_util_pct":{"value":60.0,"status":"ok"},'
        '"gpu_bw_read":{"value":100.0,"status":"ok"},'
        '"pre_clipped_polygons_per_sec":{"value":2000.0,"status":"ok"},'
        '"prims_clipped_pct":{"value":15.0,"status":"ok"},'
        '"submitted_prims_per_sec":{"value":2000.0,"status":"ok"},'
        '"rasterized_prims_per_sec":{"value":1200.0,"status":"ok"},'
        '"lrz_prims_killed_per_sec":{"value":8000.0,"status":"ok"},'
        '"lrz_pixel_killed_pct":{"value":25.0,"status":"ok"},'
        '"linear_filtered_pct":{"value":80.0,"status":"ok"},'
        '"nearest_filtered_pct":{"value":40.0,"status":"ok"},'
        '"time_shading_fragments_pct":{"value":90.0,"status":"ok"},'
        '"time_shading_vertices_pct":{"value":10.0,"status":"ok"},'
        '"gpu_max_freq_mhz":{"value":1200.0,"status":"ok"},'
        '"shaders_stalled_pct":{"value":22.0,"status":"ok"}}\n',
        encoding="utf-8",
    )
    (scene / "thermal_gpu.log").write_text(
        "10:00:00=81\n10:00:01=83\n", encoding="utf-8"
    )
    (scene / "unity_stats.log").write_text(
        '10:00:00={"draw_calls":100,"setpass_calls":20,"batches":50,'
        '"triangles":5000,"vertices":6000,"gc_alloc_kb":4.0,'
        '"cpu_frame_ms":20,"gpu_frame_ms":10}\n'
        '10:00:01={"draw_calls":110,"setpass_calls":24,"batches":54,'
        '"triangles":5200,"vertices":6200,"gc_alloc_kb":6.0,'
        '"cpu_frame_ms":21,"gpu_frame_ms":11}\n',
        encoding="utf-8",
    )
    return scene


def test_adapter_builds_summary_from_perfcattle_logs(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    monkeypatch.chdir(tmp_path)

    summary = PerfCattleAdapter().build("scene1", target_fps=60)

    assert summary.target_fps == 60
    assert summary.duration_seconds == 1.0
    assert summary.get("FPS").avg == 59.0
    assert summary.get("FPS 1% Low").avg == 58.0
    assert summary.get("GPU % Utilization").avg == 50.0
    assert summary.get("GPU % Utilization").unit == "percent"
    # MB/s from gpu_stats is converted to bytes/sec for the agent context.
    assert summary.get("Read Total (Bytes/sec)").avg == 110_000_000.0
    assert summary.get("Pre-clipped Polygons / Second").avg == 1500.0
    assert summary.get("Submitted Triangles / Second").avg == 1500.0
    assert summary.get("Rasterized Triangles / Second").avg == 900.0
    assert summary.get("LRZ Primitives Killed / Second").avg == 6000.0
    assert summary.get("% LRZ Pixel Killed").avg == 18.75
    assert summary.get("% Prims Clipped").avg == 10.0
    assert summary.get("% Linear Filtered").avg == 85.0
    assert summary.get("% Nearest Filtered").avg == 35.0
    assert summary.get("% Time Shading Fragments").avg == 85.0
    assert summary.get("% Time Shading Vertices").avg == 15.0
    assert summary.get("GPU Max Frequency (MHz)").avg == 1200.0
    # permission_denied / null samples do not become zero.
    stalled = summary.get("% Shaders Stalled")
    assert stalled is not None
    assert stalled.count == 1
    assert stalled.avg == 22.0
    assert summary.get("Thermal GPU (C)").avg == 82.0
    assert summary.get("Unity Draw Calls").avg == 105.0
    assert summary.get("Unity SetPass Calls").avg == 22.0
    assert summary.get("Unity Batches").avg == 52.0
    assert summary.get("Unity Triangles").avg == 5100.0
    assert summary.get("Unity Vertices").avg == 6100.0
    assert summary.get("Unity GC Alloc (KB)").avg == 5.0


def test_adapter_filters_metrics_to_segment(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    monkeypatch.chdir(tmp_path)

    summary = PerfCattleAdapter().build(
        "scene1",
        target_fps=60,
        start=0.5,
        end=1.0,
        segment_label="A → B",
    )

    assert summary.segment == {"start": 0.5, "end": 1.0, "label": "A → B"}
    assert summary.duration_seconds == 0.5
    assert summary.get("FPS").avg == 60.0
    assert summary.get("FPS 1% Low").avg == 60.0
    assert summary.get("GPU % Utilization").avg == 60.0
    assert summary.get("Read Total (Bytes/sec)").avg == 100_000_000.0
    assert summary.get("% Shaders Stalled").avg == 22.0
    assert summary.get("% Linear Filtered").avg == 80.0
    assert summary.get("% Nearest Filtered").avg == 40.0


def test_tags_and_segments_use_scene_clock(tmp_path, monkeypatch):
    scene = tmp_path / "report" / "scene1"
    scene.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    log_io = LogIO()
    log_io.report_dir = str(scene)
    log_io.begin_session(clock="10:00:00.000000")
    log_io.add_tag("Load", clock="10:00:05.000000")
    log_io.add_tag("Boss", clock="10:00:10.000000")
    log_io.report_dir = str(tmp_path / "report")

    tags = log_io.get_tags("scene1")

    assert [tag["label"] for tag in tags] == ["Load", "Boss"]
    assert [tag["x"] for tag in tags] == [5.0, 10.0]
    segments = log_io.get_segments("scene1")
    assert len(segments) == 1
    assert segments[0]["label"] == "Load → Boss"
    assert segments[0]["start"] == 5.0
    assert segments[0]["end"] == 10.0
    assert segments[0]["duration"] == 5.0


def test_chinese_tag_labels_do_not_break_log_scanning(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    scene = tmp_path / "report" / "scene1"
    (scene / "tags.log").write_text(
        '10:00:00.500000={"label":"开始阶段","type":"start","tag_id":"chinese",'
        '"clock":"10:00:00.500000"}\n'
        '10:00:01.000000={"label":"开始阶段","type":"end","tag_id":"chinese",'
        '"clock":"10:00:01.000000"}\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    log_io = LogIO()

    # Previously scene_bounds() opened tags.log with the Windows GBK default
    # and raised UnicodeDecodeError before the tag list could be returned.
    origin, duration = log_io.scene_bounds("scene1")
    tags = log_io.get_tags("scene1")

    assert origin is not None
    assert duration == 1.0
    assert tags[0]["label"] == "开始阶段"
    assert tags[0]["type"] == "range"


def test_range_tags_pair_start_and_end(tmp_path, monkeypatch):
    scene = tmp_path / "report" / "scene1"
    scene.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    log_io = LogIO()
    log_io.report_dir = str(scene)
    log_io.begin_session(clock="10:00:00.000000")
    started = log_io.start_tag("Boss", clock="10:00:05.000000")
    ended = log_io.end_tag(tag_id=started["tag_id"], clock="10:00:10.000000")
    log_io.report_dir = str(tmp_path / "report")

    tags = log_io.get_tags("scene1")

    assert ended["label"] == "Boss"
    assert len(tags) == 1
    assert tags[0]["type"] == "range"
    assert tags[0]["label"] == "Boss"
    assert tags[0]["start"] == 5.0
    assert tags[0]["end"] == 10.0
    assert tags[0]["duration"] == 5.0
    assert tags[0]["open"] is False
    segments = log_io.get_segments("scene1")
    assert len(segments) == 1
    assert segments[0]["label"] == "Boss"
    assert segments[0]["start"] == 5.0
    assert segments[0]["end"] == 10.0


def test_open_range_tag_ends_at_scene_end(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    scene = tmp_path / "report" / "scene1"
    monkeypatch.chdir(tmp_path)
    log_io = LogIO()
    log_io.report_dir = str(scene)
    log_io.start_tag("Open", clock="10:00:00.500000")
    log_io.report_dir = str(tmp_path / "report")

    tags = log_io.get_tags("scene1")

    assert tags[0]["type"] == "range"
    assert tags[0]["open"] is True
    assert tags[0]["start"] == 0.5
    assert tags[0]["end"] == 1.0
    segments = log_io.get_segments("scene1")
    assert segments[0]["label"] == "Open"


def test_agent_segments_api_and_segment_analysis(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    scene = tmp_path / "report" / "scene1"
    (scene / "tags.log").write_text(
        '10:00:00.500000={"label":"A","clock":"10:00:00.500000"}\n'
        '10:00:01={"label":"B","clock":"10:00:01"}\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    app = Flask(__name__)
    app.register_blueprint(agent_api)
    client = app.test_client()

    segments = client.get(
        "/apm/agent/segments?scene=scene1&target_fps=60"
    ).get_json()
    assert segments["status"] == 1
    assert [tag["label"] for tag in segments["tags"]] == ["A", "B"]
    assert len(segments["segments"]) == 1
    segment = segments["segments"][0]
    assert segment["label"] == "A → B"
    assert segment["display"]["FPS"] == "60.00"
    assert segment["display"]["FPS 1% Low"] == "60.0"
    assert segment["display"]["Pre-clipped Polygons / Second"] == "2.0K tri/s"
    assert segment["display"]["Submitted Triangles / Second"] == "2.0K tri/s"
    assert segment["display"]["Rasterized Triangles / Second"] == "1.2K tri/s"
    assert segment["display"]["LRZ Primitives Killed / Second"] == "8.0K tri/s"
    assert segment["display"]["% LRZ Pixel Killed"] == "25.0%"
    assert segment["display"]["Read Total (Bytes/sec)"] == "100.00MB/s"
    assert segment["display"]["% Nearest Filtered"] == "40.0%"
    assert segment["display"]["% Time Shading Fragments"] == "90.0%"
    assert segment["display"]["% Time Shading Vertices"] == "10.0%"
    assert segment["display"]["Unity Draw Calls"] == "110.0"
    assert segment["display"]["Unity SetPass Calls"] == "24.0"
    assert segment["display"]["Unity Batches"] == "54.0"
    assert segment["display"]["Unity Triangles"] == "5,200.0"
    assert segment["display"]["Unity Vertices"] == "6,200.0"
    assert segment["display"]["Unity GC Alloc (KB)"] == "6.00 KB"
    assert segment["metrics"]["GPU % Utilization"]["avg"] == 60.0

    interval = client.get(
        "/apm/agent/interval?scene=scene1&start=0.5&end=1.0"
    ).get_json()
    assert interval["status"] == 1
    assert interval["duration"] == 0.5
    assert interval["display"]["FPS"] == "60.00"
    assert interval["display"]["Pre-clipped Polygons / Second"] == "2.0K tri/s"
    assert interval["display"]["Submitted Triangles / Second"] == "2.0K tri/s"
    # Rate metrics are also derived per frame (avg / FPS).
    assert interval["display"]["Pre-clipped Polygons / Frame"] == "33.3 tri/frame"
    assert interval["display"]["Submitted Triangles / Frame"] == "33.3 tri/frame"
    assert interval["display"]["Unity Draw Calls"] == "110.0"
    assert interval["display"]["Rasterized Triangles / Frame"] == "20.0 tri/frame"
    assert interval["display"]["LRZ Primitives Killed / Frame"] == "133.3 tri/frame"
    assert interval["display"]["Read Total (Bytes/Frame)"] == "1.67MB/frame"
    assert any(column["metric"] == "Submitted Triangles / Frame" for column in interval["columns"])
    assert not any(column.get("per_frame") and column["metric"] == "FPS" for column in interval["columns"])

    analysis = client.post(
        "/apm/agent/analyze",
        json={
            "scene": "scene1",
            "mode": "rules",
            "start": 0.5,
            "end": 1,
            "segment_label": "A → B",
        },
    ).get_json()
    assert analysis["status"] == 1
    assert analysis["start"] == 0.5
    assert analysis["end"] == 1.0
    assert "分析区段" in analysis["report"]
    assert "A → B" in analysis["report"]


def test_capture_tag_api_appends_tag_log(tmp_path, monkeypatch):
    report_dir = tmp_path / "report"
    report_dir.mkdir()
    (report_dir / "apm_session.json").write_text(
        '{"clock":"10:00:00.000000","epoch":1}', encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(capture_store, "report_dir", str(report_dir))
    monkeypatch.setattr(capture_store._log_io, "report_dir", str(report_dir))
    app = Flask(__name__)
    app.register_blueprint(capture_api)
    client = app.test_client()

    response = client.post("/apm/tag", data={"label": "Boss fight"}).get_json()

    assert response["status"] == 1
    assert response["tag"]["label"] == "Boss fight"
    tags_log = (report_dir / "tags.log").read_text(encoding="utf-8")
    assert "Boss fight" in tags_log

    started = client.post(
        "/apm/tag", data={"action": "start", "label": "Boss range"}
    ).get_json()
    ended = client.post(
        "/apm/tag",
        data={"action": "end", "tag_id": started["tag"]["tag_id"]},
    ).get_json()
    assert started["status"] == 1
    assert ended["status"] == 1
    tags_log = (report_dir / "tags.log").read_text(encoding="utf-8")
    assert '"type":"start"' in tags_log
    assert '"type":"end"' in tags_log


def test_target_fps_changes_fps_rule(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    monkeypatch.chdir(tmp_path)
    summary = ProfileSummary(
        source="scene1",
        source_files=("fps.log",),
        row_count=1,
        process_names=("PerfCattle",),
        categories=("Frame",),
        duration_seconds=1.0,
        metrics={
            "FPS": build_metric_stats("FPS", "Frame", [58.0], unit="fps"),
        },
        target_fps=60,
    )

    issues = evaluate_rules(summary)

    assert any("未达到目标帧率 60" in issue.title for issue in issues)

    assert evaluate_rules(replace(summary, target_fps=50)) == []


def test_data_gaps_accept_sysfs_gpu_temperature_and_busy_metrics():
    summary = ProfileSummary(
        source="scene1",
        source_files=(),
        row_count=2,
        process_names=("PerfCattle",),
        categories=("GPU General",),
        duration_seconds=1.0,
        metrics={
            "GPU Temperature (C)": build_metric_stats(
                "GPU Temperature (C)", "GPU General", [48.0], unit="celsius"
            ),
            "GPU Busy (sysfs %)": build_metric_stats(
                "GPU Busy (sysfs %)", "GPU General", [75.0], unit="percent"
            ),
        },
        target_fps=60,
    )

    gaps = detect_data_gaps(summary)

    assert "缺少 GPU 温度" not in gaps
    assert not any(gap.startswith("缺少 GPU 利用率指标") for gap in gaps)
    assert any("max_gpuclk" in gap for gap in gaps)


def test_llm_context_is_compact_and_not_duplicated(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    monkeypatch.chdir(tmp_path)
    summary = PerfCattleAdapter().build("scene1", target_fps=60)
    context = build_context(summary, [], [], "x" * 5000)

    assert "metrics" not in context["summary"]
    assert len(context["metric_stats"]) == len(summary.metrics)
    assert all("raw_names" not in metric for metric in context["metric_stats"])
    assert len(context["evaluation_prompt_excerpt"]) == 1500


def test_agent_service_caches_and_falls_back_without_key(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agent_config, "CONFIG_PATH", tmp_path / "agent.json")
    monkeypatch.setattr(agent_config, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    service = AgentService()
    first = service.analyze("scene1", mode="llm", target_fps=60)

    assert first["fallback"] is True
    assert "未配置 DeepSeek API Key" in first["report"]
    assert (tmp_path / "report" / "scene1" / "agent_analysis.json").exists()
    assert (tmp_path / "report" / "scene1" / "agent_analysis.md").exists()

    second = service.analyze("scene1", mode="llm", target_fps=60)
    assert second["cached"] is True
    latest = service.load_latest("scene1")
    assert latest is not None
    assert "PerfCattle" in latest["report"]


def test_agent_config_is_saved_in_user_directory_without_exposing_key(
    tmp_path, monkeypatch
):
    config_path = tmp_path / "agent.json"
    monkeypatch.setattr(agent_config, "CONFIG_PATH", config_path)
    monkeypatch.setattr(agent_config, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    saved = agent_config.save_config(
        api_key="sk-test-secret",
        base_url="https://example.com/",
        model="test-model",
    )

    assert saved.api_key == "sk-test-secret"
    assert saved.base_url == "https://example.com"
    stored = json.loads(config_path.read_text(encoding="utf-8"))
    assert stored["api_key"] == "sk-test-secret"
    public = json.dumps(saved.public_dict(), ensure_ascii=False)
    assert "sk-test-secret" not in public
    assert saved.public_dict()["has_key"] is True

    agent_config.save_config(clear_api_key=True)
    assert agent_config.load_config().api_key is None


def test_agent_api_rules_and_cache(tmp_path, monkeypatch):
    _write_scene(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agent_config, "CONFIG_PATH", tmp_path / "agent.json")
    monkeypatch.setattr(agent_config, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    app = Flask(__name__)
    app.register_blueprint(agent_api)
    client = app.test_client()

    response = client.post(
        "/apm/agent/analyze",
        json={"scene": "scene1", "mode": "rules", "target_fps": 60},
    )
    data = response.get_json()
    assert data["status"] == 1
    assert data["mode"] == "rules"
    assert "PerfCattle" in data["report"]

    result = client.get("/apm/agent/result?scene=scene1").get_json()
    assert result["status"] == 1
    assert result["available"] is True
    assert result["report_html"]

    saved = client.post(
        "/apm/agent/config",
        json={"api_key": "sk-api-test", "model": "test-model"},
    ).get_json()
    assert saved["status"] == 1
    assert saved["config"]["has_key"] is True
    assert "sk-api-test" not in json.dumps(saved, ensure_ascii=False)
