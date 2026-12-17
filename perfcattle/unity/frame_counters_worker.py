"""Standalone worker that builds the Unity frame-counter cache.

Parsing a multi-GB ``profiler.raw`` is CPU-bound and would starve the Flask
process if done in a Python thread (the GIL).  Running it in a subprocess
keeps the web UI responsive while the cache is generated.
"""
from __future__ import annotations

import sys

from perfcattle.unity import frame_counters


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 3:
        print(
            "usage: python -m perfcattle.unity.frame_counters_worker "
            "<raw_path> <meta_path> <cache_path>",
            file=sys.stderr,
        )
        return 2
    raw_path, meta_path, cache_path = args
    payload = frame_counters.build_payload(raw_path, meta_path)
    if frame_counters.write_cache(payload, cache_path) is None:
        print("perfcattle: failed to write Unity frame counter cache", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
