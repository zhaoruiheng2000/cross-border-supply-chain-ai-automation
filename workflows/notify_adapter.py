"""飞书通知卡片适配器：生成中文卡片 JSON 并本地留痕，默认不外发。个人项目/模拟数据验证。"""
from __future__ import annotations

from common import DISCLAIMER, LOGS_DIR, append_jsonl


def build_feishu_card(ticket: dict) -> dict:
    ev = ticket.get("evidence", {})
    sla = ticket.get("sla", {})
    return {
        "msg_type": "interactive",
        "card": {
            "header": {"title": {"tag": "plain_text",
                                 "content": f"[{ticket['severity']}] {ticket['exception_cn']} 异常工单"},
                       "template": "red" if ticket["severity"] == "P0" else "orange"},
            "elements": [
                {"tag": "div", "text": {"tag": "lark_md",
                 "content": f"**工单号**：{ticket['ticket_id']}\n**责任组**：{ticket['team']}｜**处理人**：{ticket['assignee']}"}},
                {"tag": "div", "text": {"tag": "lark_md",
                 "content": f"**证据**：{ev.get('source','')} / {ev.get('rule_id','')}\n**解决时限**：{sla.get('resolve_due','')}"}},
                {"tag": "note", "elements": [{"tag": "plain_text",
                 "content": f"trace_id: {ticket['trace_id']}｜{DISCLAIMER}"}]},
            ],
        },
    }


def save_card(ticket: dict) -> dict:
    card = build_feishu_card(ticket)
    append_jsonl(LOGS_DIR / "feishu_cards.jsonl", {
        "ticket_id": ticket["ticket_id"], "card": card, "data_disclaimer": DISCLAIMER,
    })
    return card
