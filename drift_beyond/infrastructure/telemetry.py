"""Structured publishing events and metrics for local runs and Actions."""

from __future__ import annotations

import json
import logging
import os
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Any

logger = logging.getLogger("drift_beyond.publishing")


def events_path(root: Path) -> Path:
    override = os.getenv("PUBLISH_EVENTS_PATH")
    return Path(override) if override else root / ".runtime" / "publishing-events.jsonl"


def emit(root: Path, pipeline: str, event: str, status: str, **fields: Any) -> None:
    payload = {
        "timestamp": datetime.now(UTC).isoformat(),
        "pipeline": pipeline,
        "event": event,
        "status": status,
        **fields,
    }
    message = json.dumps(payload, ensure_ascii=True)
    # A telemetry failure must never interrupt an upload or its receipt.
    try:
        path = events_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(message + "\n")
    except OSError as exc:
        logger.warning("Publishing telemetry write failed (%s)", type(exc).__name__)


@contextmanager
def observe(root: Path, pipeline: str, event: str, **fields: Any) -> Iterator[dict[str, Any]]:
    start = perf_counter()
    outcome: dict[str, Any] = {"status": "success"}
    try:
        yield outcome
    except BaseException as exc:
        outcome.update(status="failed", error_type=type(exc).__name__)
        raise
    finally:
        status = outcome.pop("status")
        emit(root, pipeline, event, status, seconds=round(perf_counter() - start, 3), **fields, **outcome)


def metrics_lines(root: Path) -> list[str]:
    path = events_path(root)
    if not path.is_file():
        return []
    counts: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
    renders: dict[str, list[float]] = defaultdict(list)
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                event = json.loads(line)
                pipeline, kind, status = event["pipeline"], event["event"], event["status"]
                counts[pipeline][kind, status] += 1
                if kind == "render" and status == "success":
                    renders[pipeline].append(event["seconds"])
            except (ValueError, KeyError, TypeError):
                logger.warning("Skipping an invalid publishing event")
    if not counts:
        return []
    lines = ["## Publishing metrics", "",
             "| Pipeline | Slots succeeded / attempted | Recoveries succeeded / attempted | Renders | Mean render time |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for pipeline, metrics in sorted(counts.items()):
        durations = renders[pipeline]
        render_time = f"{mean(durations):.1f} s" if durations else "—"
        lines.append(f"| {pipeline} | {_rate(metrics, 'publish')} | {_rate(metrics, 'recovery')} "
                     f"| {len(durations)} | {render_time} |")
    return [*lines, ""]


def _rate(counts: Counter[tuple[str, str]], event: str) -> str:
    successes = counts[event, "success"]
    attempts = successes + counts[event, "failed"]
    return f"{successes}/{attempts} ({successes / attempts:.0%})" if attempts else "—"
