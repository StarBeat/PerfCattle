"""Flask API for PerfCattle's built-in performance analysis agent."""
from __future__ import annotations

from flask import Blueprint, Response, request
from logzero import logger

from perfcattle.agent.config import load_config, save_config
from perfcattle.agent.segments import build_interval_analysis, build_segment_analysis
from perfcattle.agent.service import (
    AgentService,
    get_job,
    normalize_range,
    normalize_target_fps,
    start_job,
)


agent_api = Blueprint("agent_api", __name__)


def _payload() -> dict:
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    if request.form:
        return request.form.to_dict()
    return request.args.to_dict()


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _top_n(value) -> int:
    if value is None or value == "":
        return 8
    try:
        numeric = int(value)
    except (TypeError, ValueError):
        raise ValueError("top must be an integer")
    return max(1, min(50, numeric))


def _error(exc: Exception, *, log: bool = False) -> dict:
    if log:
        logger.exception(exc)
    return {"status": 0, "msg": str(exc)}


@agent_api.route("/apm/agent/config", methods=["post", "get"])
def agentConfig():
    if request.method == "GET":
        return {"status": 1, "config": load_config().public_dict()}
    try:
        payload = _payload()
        temperature = payload.get("temperature")
        if temperature == "":
            temperature = None
        config = save_config(
            api_key=payload.get("api_key"),
            clear_api_key=_bool(payload.get("clear_api_key")),
            base_url=payload.get("base_url"),
            model=payload.get("model"),
            temperature=temperature,
        )
        return {"status": 1, "config": config.public_dict(), "msg": "saved"}
    except Exception as exc:
        return _error(exc, log=True)


@agent_api.route("/apm/agent/analyze", methods=["post", "get"])
def agentAnalyze():
    try:
        payload = _payload()
        scene = str(payload.get("scene") or "").strip()
        mode = str(payload.get("mode") or "rules").strip().lower()
        if mode not in ("rules", "llm"):
            raise ValueError("mode must be rules or llm")
        target_fps = normalize_target_fps(payload.get("target_fps"))
        start, end = normalize_range(payload.get("start"), payload.get("end"))
        segment_label = payload.get("segment_label")
        segment_label = str(segment_label).strip() if segment_label else None
        if start is None and end is None:
            segment_label = None
        force = _bool(payload.get("force"))
        top_n = _top_n(payload.get("top"))
        service = AgentService()

        if mode == "rules":
            return service.analyze(
                scene,
                mode="rules",
                target_fps=target_fps,
                start=start,
                end=end,
                segment_label=segment_label,
                force=force,
                top_n=top_n,
            )

        if not force:
            cached = service.cached_result(
                scene,
                mode,
                target_fps,
                start=start,
                end=end,
                segment_label=segment_label,
            )
            if cached:
                return cached
        return start_job(
            scene,
            mode="llm",
            target_fps=target_fps,
            start=start,
            end=end,
            segment_label=segment_label,
            force=force,
            top_n=top_n,
        )
    except Exception as exc:
        return _error(exc, log=True)


@agent_api.route("/apm/agent/segments", methods=["post", "get"])
def agentSegments():
    """Return user tags and metric summaries between consecutive tags."""
    try:
        payload = _payload()
        scene = str(payload.get("scene") or "").strip()
        target_fps = normalize_target_fps(payload.get("target_fps"))
        AgentService().validate_scene(scene)
        return {
            "status": 1,
            **build_segment_analysis(scene, target_fps=target_fps),
        }
    except Exception as exc:
        return _error(exc, log=True)


@agent_api.route("/apm/agent/interval", methods=["post", "get"])
def agentInterval():
    """Return compact statistics for an arbitrary selected x-axis range."""
    try:
        payload = _payload()
        scene = str(payload.get("scene") or "").strip()
        start, end = normalize_range(payload.get("start"), payload.get("end"))
        if start is None or end is None:
            raise ValueError("start and end are required")
        label = payload.get("segment_label") or payload.get("label")
        label = str(label).strip() if label else None
        target_fps = normalize_target_fps(payload.get("target_fps"))
        AgentService().validate_scene(scene)
        return {
            "status": 1,
            **build_interval_analysis(
                scene, start, end, label=label, target_fps=target_fps
            ),
        }
    except Exception as exc:
        return _error(exc, log=True)


@agent_api.route("/apm/agent/jobs/<job_id>", methods=["get"])
def agentJob(job_id):
    try:
        job = get_job(job_id)
        if job is None:
            return {"status": 0, "msg": "job not found"}
        return {"status": 1, "job": job}
    except Exception as exc:
        return _error(exc, log=True)


@agent_api.route("/apm/agent/result", methods=["post", "get"])
def agentResult():
    try:
        payload = _payload()
        scene = str(payload.get("scene") or "").strip()
        result = AgentService().load_latest(scene)
        if not result:
            return {"status": 1, "available": False}
        result["available"] = True
        return result
    except Exception as exc:
        return _error(exc, log=True)


@agent_api.route("/apm/agent/download", methods=["post", "get"])
def agentDownload():
    try:
        payload = _payload()
        scene = str(payload.get("scene") or "").strip()
        result = AgentService().load_latest(scene)
        if not result:
            return {"status": 0, "msg": "no cached analysis for this scene"}
        filename = "{}_agent_analysis.md".format(scene.replace('"', ""))
        response = Response(
            result.get("report") or "", mimetype="text/markdown; charset=utf-8"
        )
        response.headers["Content-Disposition"] = (
            'attachment; filename="{}"'.format(filename)
        )
        return response
    except Exception as exc:
        return _error(exc, log=True)
