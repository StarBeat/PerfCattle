"""Scene analysis orchestration, on-disk cache, and background LLM jobs."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from logzero import logger

from perfcattle.agent.adapter import PerfCattleAdapter
from perfcattle.agent.agent import (
    generate_llm_report,
    read_prompt_text,
    read_system_prompt_text,
    render_rule_report,
)
from perfcattle.agent.config import load_config
from perfcattle.agent.render import markdown_to_safe_html
from perfcattle.agent.rules import detect_data_gaps, evaluate_rules
from perfcattle.report.log_io import LogIO


ANALYSIS_CACHE_FILE = "agent_analysis.json"
ANALYSIS_MARKDOWN_FILE = "agent_analysis.md"
ANALYSIS_CACHE_VERSION = 2
VALID_MODES = ("rules", "llm")


def normalize_target_fps(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        raise ValueError("target_fps must be a number")
    if numeric <= 0 or numeric > 1000:
        raise ValueError("target_fps must be between 0 and 1000")
    return numeric


def normalize_range(start=None, end=None) -> tuple[float | None, float | None]:
    if start is None and end is None:
        return None, None
    if start is None or end is None:
        raise ValueError("start and end must be provided together")
    try:
        start_value = float(start)
        end_value = float(end)
    except (TypeError, ValueError):
        raise ValueError("start and end must be numbers")
    if start_value < 0 or end_value <= start_value:
        raise ValueError("segment must satisfy 0 <= start < end")
    return round(start_value, 3), round(end_value, 3)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_text_atomic(path: str, content: str) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix="agent.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


class AgentService:
    """Analyze one PerfCattle scene and persist the resulting report."""

    def __init__(self, log_io: LogIO | None = None):
        self.log_io = log_io or LogIO()
        self.report_dir = self.log_io.report_dir

    # ------------------------------------------------------------------
    # Scene/cache helpers
    # ------------------------------------------------------------------
    def validate_scene(self, scene: str) -> str:
        if not scene or os.path.basename(scene) != scene:
            raise ValueError("scene is required and must be a single directory name")
        scene_dir = os.path.realpath(os.path.join(self.report_dir, scene))
        report_dir = os.path.realpath(self.report_dir)
        if os.path.dirname(scene_dir) != report_dir or not os.path.isdir(scene_dir):
            raise ValueError("scene not found: {}".format(scene))
        return scene

    def cache_paths(self, scene: str) -> tuple[str, str, str]:
        scene_dir = os.path.join(self.report_dir, scene)
        return (
            os.path.join(scene_dir, ANALYSIS_CACHE_FILE),
            os.path.join(scene_dir, ANALYSIS_MARKDOWN_FILE),
            scene_dir,
        )

    def scene_signature(self, scene: str) -> str:
        try:
            raw = repr(self.log_io._scene_signature(scene))
        except Exception as exc:
            logger.debug("agent: cannot compute scene signature for %s: %s", scene, exc)
            raw = scene
        return _sha256(raw)

    def _prompt_fingerprint(self) -> str:
        prompt_text = read_prompt_text()
        system_prompt = read_system_prompt_text()
        return _sha256(system_prompt + "\0" + prompt_text) if prompt_text else ""

    def _analysis_key(
        self,
        scene: str,
        mode: str,
        target_fps: float | None,
        scene_signature: str,
        start: float | None = None,
        end: float | None = None,
        segment_label: str | None = None,
    ) -> str:
        config = load_config()
        payload = {
            "scene_signature": scene_signature,
            "mode": mode,
            "target_fps": target_fps,
            "prompt": self._prompt_fingerprint(),
            "start": start,
            "end": end,
            "segment_label": segment_label,
            "cache_version": ANALYSIS_CACHE_VERSION,
        }
        if mode == "llm":
            payload.update(
                {
                    "model": config.model,
                    "base_url": config.base_url,
                    "temperature": config.temperature,
                    "has_key": bool(config.api_key),
                }
            )
        return _sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False))

    @staticmethod
    def _read_cache(path: str) -> dict | None:
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError, TypeError) as exc:
            logger.debug("agent: cannot read cache %s: %s", path, exc)
            return None
        return payload if isinstance(payload, dict) else None

    def _public_result(self, payload: dict, *, cached: bool) -> dict:
        result = copy.deepcopy(payload)
        result["status"] = 1
        result["cached"] = bool(cached)
        if not result.get("report_html"):
            result["report_html"] = markdown_to_safe_html(result.get("report") or "")
        return result

    def load_latest(self, scene: str) -> dict | None:
        """Return the latest report only if the scene logs have not changed."""
        self.validate_scene(scene)
        cache_path, _, _ = self.cache_paths(scene)
        payload = self._read_cache(cache_path)
        if not payload:
            return None
        if payload.get("cache_version") != ANALYSIS_CACHE_VERSION:
            return None
        try:
            signature = self.scene_signature(scene)
        except ValueError:
            return None
        if payload.get("scene_signature") != signature:
            return None
        return self._public_result(payload, cached=True)

    def cached_result(
        self,
        scene: str,
        mode: str,
        target_fps: float | None,
        *,
        start=None,
        end=None,
        segment_label: str | None = None,
    ) -> dict | None:
        if mode not in VALID_MODES:
            raise ValueError("mode must be rules or llm")
        target_fps = normalize_target_fps(target_fps)
        start, end = normalize_range(start, end)
        self.validate_scene(scene)
        cache_path, _, _ = self.cache_paths(scene)
        payload = self._read_cache(cache_path)
        if not payload:
            return None
        signature = self.scene_signature(scene)
        if payload.get("scene_signature") != signature:
            return None
        key = self._analysis_key(
            scene,
            mode,
            target_fps,
            signature,
            start=start,
            end=end,
            segment_label=segment_label,
        )
        if payload.get("analysis_key") != key:
            return None
        return self._public_result(payload, cached=True)

    # ------------------------------------------------------------------
    # Analysis
    # ------------------------------------------------------------------
    def analyze(
        self,
        scene: str,
        *,
        mode: str = "rules",
        target_fps=None,
        start=None,
        end=None,
        segment_label: str | None = None,
        force: bool = False,
        top_n: int = 8,
    ) -> dict:
        if mode not in VALID_MODES:
            raise ValueError("mode must be rules or llm")
        scene = self.validate_scene(scene)
        target = normalize_target_fps(target_fps)
        start, end = normalize_range(start, end)
        signature = self.scene_signature(scene)
        analysis_key = self._analysis_key(
            scene,
            mode,
            target,
            signature,
            start=start,
            end=end,
            segment_label=segment_label,
        )
        cache_path, markdown_path, _ = self.cache_paths(scene)

        if not force:
            cached = self._read_cache(cache_path)
            if cached and cached.get("analysis_key") == analysis_key:
                return self._public_result(cached, cached=True)

        summary = PerfCattleAdapter(self.log_io).build(
            scene,
            target_fps=target,
            start=start,
            end=end,
            segment_label=segment_label,
        )
        issues = evaluate_rules(summary)
        data_gaps = detect_data_gaps(summary)
        config = load_config()
        prompt_text = read_prompt_text()
        system_prompt_text = read_system_prompt_text()

        fallback_reason = None
        if mode == "llm":
            report, fallback_reason = generate_llm_report(
                summary,
                issues,
                data_gaps,
                prompt_text,
                system_prompt_text=system_prompt_text,
                config=config,
                top_n=top_n,
            )
        else:
            report = render_rule_report(
                summary, issues, data_gaps, top_n=top_n
            )

        report_html = markdown_to_safe_html(report)
        created_at = datetime.now().isoformat(timespec="seconds")
        payload = {
            "scene": scene,
            "mode": mode,
            "target_fps": target,
            "start": start,
            "end": end,
            "segment_label": segment_label,
            "analysis_key": analysis_key,
            "cache_version": ANALYSIS_CACHE_VERSION,
            "scene_signature": signature,
            "model": config.model if mode == "llm" else None,
            "base_url": config.base_url if mode == "llm" else None,
            "fallback": bool(fallback_reason),
            "fallback_reason": fallback_reason,
            "created_at": created_at,
            "report": report,
            "report_html": report_html,
            "issues": [issue.to_dict() for issue in issues],
            "data_gaps": data_gaps,
            "metrics_count": len(summary.metrics),
            "duration_seconds": summary.duration_seconds,
        }
        _write_text_atomic(cache_path, json.dumps(payload, ensure_ascii=False, indent=2))
        _write_text_atomic(markdown_path, report)
        return self._public_result(payload, cached=False)


def load_cached_analysis(scene: str) -> dict | None:
    """Convenience helper for the page/report renderers."""
    try:
        return AgentService().load_latest(scene)
    except Exception as exc:
        logger.debug("agent: cannot load cached analysis for %s: %s", scene, exc)
        return None


# ----------------------------------------------------------------------
# Background LLM jobs
# ----------------------------------------------------------------------
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.RLock()
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="perfcattle-agent")


def start_job(
    scene: str,
    *,
    mode: str = "llm",
    target_fps=None,
    start=None,
    end=None,
    segment_label: str | None = None,
    force: bool = False,
    top_n: int = 8,
) -> dict:
    if mode not in VALID_MODES:
        raise ValueError("mode must be rules or llm")
    # Validate early so the UI gets a useful error before polling.
    AgentService().validate_scene(scene)
    normalize_target_fps(target_fps)
    start, end = normalize_range(start, end)
    job_id = uuid.uuid4().hex
    with _JOBS_LOCK:
        _prune_jobs()
        _JOBS[job_id] = {
            "job_id": job_id,
            "scene": scene,
            "mode": mode,
            "target_fps": target_fps,
            "start": start,
            "end": end,
            "segment_label": segment_label,
            "state": "queued",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "result": None,
            "error": None,
        }
    _EXECUTOR.submit(
        _run_job,
        job_id,
        scene,
        mode,
        target_fps,
        start,
        end,
        segment_label,
        force,
        top_n,
    )
    return {"status": 1, "job_id": job_id, "state": "queued"}


def _run_job(
    job_id: str,
    scene: str,
    mode: str,
    target_fps,
    start,
    end,
    segment_label,
    force: bool,
    top_n: int,
) -> None:
    with _JOBS_LOCK:
        if job_id in _JOBS:
            _JOBS[job_id]["state"] = "running"
    try:
        result = AgentService().analyze(
            scene,
            mode=mode,
            target_fps=target_fps,
            start=start,
            end=end,
            segment_label=segment_label,
            force=force,
            top_n=top_n,
        )
    except Exception as exc:
        logger.exception("agent job failed: %s", exc)
        with _JOBS_LOCK:
            if job_id in _JOBS:
                _JOBS[job_id].update({"state": "error", "error": str(exc)})
        return
    with _JOBS_LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update({"state": "done", "result": result})


def get_job(job_id: str) -> dict | None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return copy.deepcopy(job) if job else None


def _prune_jobs() -> None:
    if len(_JOBS) < 64:
        return
    finished = [
        (job_id, job)
        for job_id, job in _JOBS.items()
        if job.get("state") in ("done", "error")
    ]
    finished.sort(key=lambda item: item[1].get("created_at") or "")
    for job_id, _ in finished[: max(0, len(_JOBS) - 32)]:
        _JOBS.pop(job_id, None)
