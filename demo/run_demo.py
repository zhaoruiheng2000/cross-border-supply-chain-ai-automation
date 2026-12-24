"""一键端到端演示：模拟API + 单据解析 + 异常派单 + SLA + 人工确认 + 重试。个人项目/模拟数据验证。"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from common import DISCLAIMER, clear_logs, load_json, parse_dt  # noqa: E402
from mock_api_client import MockApiClient  # noqa: E402
from mock_server import start_mock_server  # noqa: E402
from pipeline import escalate_ticket, run_document  # noqa: E402
from sample_data import NOW_STR, generate_all  # noqa: E402
sys.path.insert(0, str(ROOT / "workflows"))
from notify_adapter import save_card  # noqa: E402
from rpa_actions import run_rpa_demo  # noqa: E402

OUT = ROOT / "demo" / "demo_output"


def main() -> int:
    clear_logs()
    generate_all()
    OUT.mkdir(parents=True, exist_ok=True)
    now = parse_dt(NOW_STR)
    docs = [load_json(p) for p in sorted((ROOT / "data" / "documents").glob("*.json"))]
    docs.sort(key=lambda d: d["doc_id"])

    srv = start_mock_server()
    client = MockApiClient(tracer=None, sleep_fn=lambda _s: None)  # 演示跳过真实等待，退避间隔记入日志
    active_load: dict[str, int] = {}
    seen_docs: set[str] = set()
    seen_ex: set[str] = set()
    runs = []

    try:
        for doc in docs:
            simulate_fail = "1" if doc["doc_id"] == "DOC-ORD-003" else None
            res = run_document(doc, client, now, active_load, seen_docs, seen_ex,
                               simulate_fail=simulate_fail)
            runs.append(res)

        # 人工确认闭环演示：修正低置信字段/补齐漏行后重跑
        manual_cases = [
            ("DOC-SHP-BAD-001", {"tracking_no": "YT2026120099"}),
            ("DOC-INV-BAD-001", {"seller_name": "模拟出口商_深圳"}),
        ]
        confirm_runs = []
        for doc_id, patch in manual_cases:
            doc = next(d for d in docs if d["doc_id"] == doc_id)
            # 首次运行停在人工确认、未写入下游，因此放行后应重新进入主流程
            seen_docs.discard(f"{doc_id}|{doc['doc_type']}")
            res = run_document(doc, client, now, active_load, seen_docs, seen_ex, manual_patch=patch)
            confirm_runs.append({"doc_id": doc_id, "patch": patch,
                                 "status": res["status"], "trace_id": res["trace_id"],
                                 "tickets": len(res["tickets"])})

        # SLA 升级演示：取 P0 工单，注入 +9 小时时钟
        p0 = next((t for r in runs for t in r["tickets"] if t["severity"] == "P0"), None)
        sla_demo = {"skipped": True}
        if p0:
            late = now + timedelta(hours=9)
            sla_demo = escalate_ticket(p0, "L3", late, client)
            sla_demo["simulated_now"] = late.strftime("%Y-%m-%d %H:%M:%S")
            sla_demo["ticket_id"] = p0["ticket_id"]
            sla_demo["exception_cn"] = p0["exception_cn"]

        # 幂等重复投递演示
        dup = run_document(docs[0], client, now, active_load, seen_docs, seen_ex)

        tickets = [t for r in runs for t in r["tickets"]]
        parsed_docs = {
            r["doc_id"]: {
                "doc_type": r["doc_type"],
                "standard_fields": (r.get("mapped") or {}).get("standard_fields", {}),
                "status": r["status"],
            } for r in runs
        }
        notifications = [n for r in runs for n in r["notifications"]]
        report = {
            "meta": {"data_disclaimer": DISCLAIMER, "as_of": NOW_STR,
                     "note": "个人项目模拟演示，所有单据/接口/工单均为模拟构造"},
            "doc_count": len(docs),
            "doc_status": {r["doc_id"]: r["status"] for r in runs},
            "parsed_docs": parsed_docs,
            "notifications": notifications,
            "ticket_count": len(tickets),
            "tickets": tickets,
            "manual_confirm_runs": confirm_runs,
            "sla_escalation_demo": sla_demo,
            "idempotency_demo": {"doc_id": dup["doc_id"], "status": dup["status"]},
            "retry_demo": {"doc_id": "DOC-ORD-003", "simulate_fail": "1",
                           "note": "退避计算1s/2s并记录于logs/trace.jsonl，演示跳过真实等待"},
            "exceptions_by_code": _count([t["exception_code"] for t in tickets]),
            "tickets_by_team": _count([t["team"] for t in tickets]),
            "trace_ids": [r["trace_id"] for r in runs],
        }
        (OUT / "demo_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (ROOT / "prototype" / "prototype_data.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        for t in tickets:
            save_card(t)
        rpa_log = run_rpa_demo(tickets[0]) if tickets else []
        report["feishu_card_count"] = len(tickets)
        report["rpa_actions"] = len(rpa_log)
        (OUT / "demo_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (ROOT / "prototype" / "prototype_data.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        _render_prototype(report)
        _render_snapshot_svg(report)
    finally:
        srv.shutdown()

    print(f"[PASS] 单据 {report['doc_count']} 份｜工单 {report['ticket_count']} 张｜"
          f"人工确认闭环 {len(confirm_runs)} 例｜SLA升级 {'完成' if sla_demo.get('ok') else '跳过'}")
    print(f"[PASS] 报告: demo/demo_output/demo_report.json")
    print(f"[PASS] 原型: prototype/index.html ｜ 界面快照: prototype/界面快照.svg")
    return 0


def _count(items: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out


def _render_prototype(report: dict) -> None:
    tpl = (ROOT / "prototype" / "template.html").read_text(encoding="utf-8")
    html = tpl.replace("__DEMO_DATA__", json.dumps(report, ensure_ascii=False))
    (ROOT / "prototype" / "index.html").write_text(html, encoding="utf-8")


def _render_snapshot_svg(report: dict) -> None:
    """生成确定性界面留痕快照（SVG），用于无浏览器环境的截图留痕。"""
    rows = []
    y = 150
    for t in report["tickets"][:12]:
        rows.append(
            f'<text x="34" y="{y}" class="mono">{t["ticket_id"]}</text>'
            f'<text x="180" y="{y}">{t["exception_cn"]}</text>'
            f'<text x="330" y="{y}">{t["severity"]}</text>'
            f'<text x="400" y="{y}">{t["team"]}</text>'
            f'<text x="540" y="{y}">{t["assignee"]}</text>'
            f'<text x="680" y="{y}">{t["status"]}</text>'
        )
        y += 34
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 {max(420, y+40)}" width="900">
<style>
body{{font-family:Microsoft YaHei,sans-serif}}
.t{{font-size:20px;font-weight:700}}
.s{{font-size:13px}}
.h{{font-size:13px;font-weight:700;fill:#374151}}
.mono{{font-size:12px;fill:#1f2937;font-family:Consolas,monospace}}
text{{font-family:Microsoft YaHei,Consolas,sans-serif;font-size:12px;fill:#1f2937}}
</style>
<rect width="100%" height="100%" fill="#f8fafc"/>
<rect x="0" y="0" width="900" height="72" fill="#1e3a5f"/>
<text x="34" y="32" class="t" fill="#ffffff">跨境供应链单据解析与履约售后自动化 · 异常工单看板</text>
<text x="34" y="55" class="s" fill="#cbd5e1">个人项目/模拟数据验证｜模拟时间 {NOW_STR}｜单据 {report["doc_count"]} 份 / 工单 {report["ticket_count"]} 张</text>
<rect x="34" y="92" width="832" height="38" fill="#ffffff" stroke="#e2e8f0"/>
<text x="34" y="{118}" class="h">工单号</text>
<text x="180" y="{118}" class="h">异常类型</text>
<text x="330" y="{118}" class="h">级别</text>
<text x="400" y="{118}" class="h">责任组</text>
<text x="540" y="{118}" class="h">处理人</text>
<text x="680" y="{118}" class="h">状态</text>
<rect x="34" y="130" width="832" height="{y-130}" fill="#ffffff" stroke="#e2e8f0"/>
{''.join(rows)}
</svg>'''
    (ROOT / "prototype" / "界面快照.svg").write_text(svg, encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
