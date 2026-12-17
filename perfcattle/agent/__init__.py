"""PerfCattle scene analysis agent.

The agent turns collected PerfCattle logs into a compact metric summary,
applies deterministic GPU/CPU/thermal rules, and can optionally ask a
DeepSeek-compatible model for a prioritised explanation.
"""

__all__ = ["AgentService"]


def __getattr__(name):
    if name == "AgentService":
        from perfcattle.agent.service import AgentService

        return AgentService
    raise AttributeError(name)
