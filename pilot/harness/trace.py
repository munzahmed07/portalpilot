"""Append-only JSON-lines trace. One file per run; one line per event.

Traces are the first thing to open when a run misbehaves: every tool call,
LLM call (with token counts), decision and fault-relevant observation lands here.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any


class Tracer:
    def __init__(self, trace_dir: str | Path | None, run_id: str | None = None) -> None:
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.events: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self.path: Path | None = None
        if trace_dir:
            Path(trace_dir).mkdir(parents=True, exist_ok=True)
            self.path = Path(trace_dir) / f"{self.run_id}.jsonl"

    def event(self, kind: str, **fields: Any) -> None:
        record = {"ts": round(time.time(), 3), "run_id": self.run_id, "kind": kind, **fields}
        with self._lock:
            self.events.append(record)
            if self.path:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(record, default=str) + "\n")


class NullTracer(Tracer):
    def __init__(self) -> None:
        super().__init__(None, run_id="null")
