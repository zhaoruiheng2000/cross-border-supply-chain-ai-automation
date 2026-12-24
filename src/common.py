"""通用工具：配置加载、trace_id、时间注入、JSONL 落盘。个人项目/模拟数据验证。"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
LOGS_DIR = ROOT / "logs"
DISCLAIMER = "个人项目/模拟数据验证"


def load_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_master() -> dict:
    return load_json(DATA_DIR / "master_data.json")


def load_mapping() -> dict:
    return load_json(DATA_DIR / "field_mapping.json")


def new_trace_id(seed: str = "") -> str:
    if seed:
        h = hashlib.md5(seed.encode("utf-8")).hexdigest()[:12]
        return f"TRC-{h}"
    return "TRC-" + uuid.uuid4().hex[:12]


def parse_dt(value: str) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)


def fmt_dt(dt: datetime | str | None) -> str:
    if dt is None:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(dt, str):
        return dt
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def clear_logs() -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("trace.jsonl", "run_summary.log", "api_calls.jsonl", "notifications.jsonl"):
        p = LOGS_DIR / name
        if p.exists():
            p.write_text("", encoding="utf-8")


def hours_from_now(now: datetime, hours: float) -> str:
    return fmt_dt(now - timedelta(hours=hours))
