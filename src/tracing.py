"""全链路 trace_id 日志追踪。个人项目/模拟数据验证。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from common import DISCLAIMER, LOGS_DIR, append_jsonl, fmt_dt


class Tracer:
    def __init__(self, trace_id: str, now: datetime | None = None):
        self.trace_id = trace_id
        self.now = now or datetime.now()
        self.events: list[dict] = []

    def log(self, step: str, actor: str, level: str, message: str,
            entity_id: str = "", payload: Any = None) -> dict:
        ev = {
            "ts": fmt_dt(self.now),
            "trace_id": self.trace_id,
            "step": step,
            "actor": actor,
            "level": level,
            "message": message,
            "entity_id": entity_id,
            "payload": payload or {},
            "data_disclaimer": DISCLAIMER,
        }
        self.events.append(ev)
        append_jsonl(LOGS_DIR / "trace.jsonl", ev)
        line = f"[{ev['ts']}] [{self.trace_id}] [{level}] {step} | {actor} | {message}"
        with open(LOGS_DIR / "run_summary.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
        return ev

    def summary(self) -> dict:
        return {
            "trace_id": self.trace_id,
            "event_count": len(self.events),
            "steps": [e["step"] for e in self.events],
            "errors": [e["message"] for e in self.events if e["level"] == "ERROR"],
            "warnings": [e["message"] for e in self.events if e["level"] == "WARN"],
        }
