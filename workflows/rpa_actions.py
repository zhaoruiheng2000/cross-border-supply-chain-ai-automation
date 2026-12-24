"""模拟 RPA 操作脚本：只在本机留痕，不操作任何真实后台。个人项目/模拟数据验证。"""
from __future__ import annotations

from common import DISCLAIMER, LOGS_DIR, append_jsonl, fmt_dt


def run_rpa_demo(ticket: dict) -> list[dict]:
    actions = [
        {"step": "打开模拟OMS后台", "target": "http://127.0.0.1:8765/api/health", "result": "OK"},
        {"step": "定位异常工单", "target": ticket["ticket_id"], "result": "OK"},
        {"step": "录入中文处置备注", "target": f"{ticket['exception_cn']}｜{ticket['evidence']['rule_id']}", "result": "OK"},
        {"step": "截图留痕", "target": "prototype/界面快照.svg", "result": "OK"},
    ]
    for a in actions:
        append_jsonl(LOGS_DIR / "rpa_actions.jsonl", {
            "ts": fmt_dt(None), "ticket_id": ticket["ticket_id"], "trace_id": ticket["trace_id"],
            **a, "data_disclaimer": DISCLAIMER,
        })
    return actions


if __name__ == "__main__":
    import json
    from pathlib import Path
    report = json.loads((Path(__file__).resolve().parent.parent / "demo" / "demo_output" / "demo_report.json").read_text(encoding="utf-8"))
    if report["tickets"]:
        print(run_rpa_demo(report["tickets"][0]))
