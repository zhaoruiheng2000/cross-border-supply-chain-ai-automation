"""工单规则分配与 SLA 计划。个人项目/模拟数据验证。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from common import fmt_dt, load_master


def dispatch(exception_code: str, context: dict[str, Any],
             active_load: dict[str, int]) -> dict[str, Any]:
    master = load_master()
    matched = None
    for rule in sorted(master["dispatch_rules"], key=lambda r: r["priority"]):
        if rule["exception_code"] not in ("*", exception_code):
            continue
        cond = rule["condition"]
        if cond == "po_promised_date_passed" and not context.get("po_promised_date_passed", False):
            continue
        matched = rule
        break
    if matched is None:
        matched = master["dispatch_rules"][-1]

    team = matched["team"]
    tcfg = master["teams"].get(team, {})
    members = tcfg.get("members", [])
    if not members:
        return {"severity": matched["severity"], "rule_priority": matched["priority"],
                "team": team, "assignee": None, "needs_manual_confirm": True,
                "reason": "NO_AVAILABLE_OWNER"}

    assignee = min(members, key=lambda m: (active_load.get(m, 0), members.index(m)))
    return {"severity": matched["severity"], "rule_priority": matched["priority"],
            "team": team, "assignee": assignee, "lead": tcfg.get("lead"),
            "needs_manual_confirm": False, "reason": "RULE_MATCH"}


def build_sla(severity: str, created_at: datetime) -> dict[str, Any]:
    p = load_master()["sla_policies"][severity]
    return {
        "severity": severity,
        "created_at": fmt_dt(created_at),
        "first_response_due": fmt_dt(created_at + timedelta(minutes=p["first_response_min"])),
        "l1_remind_at": fmt_dt(created_at + timedelta(hours=p["resolve_hours"] * p["l1_ratio"])),
        "resolve_due": fmt_dt(created_at + timedelta(hours=p["resolve_hours"])),
        "l3_escalate_at": fmt_dt(created_at + timedelta(hours=p["l3_hours"])),
        "policy": p,
        "level": "L0",
    }


def evaluate_sla(ticket: dict[str, Any], now: datetime) -> list[str]:
    """按注入时钟评估 SLA 提醒/升级，返回动作列表并修改工单 SLA 级别。"""
    if ticket["status"] in ("CLOSED", "MANUAL_CONFIRM", "DEAD_LETTER"):
        return []
    sla = ticket["sla"]
    actions: list[str] = []
    cur = fmt_dt(now)
    if cur >= sla["l3_escalate_at"] and sla["level"] != "L3":
        sla["level"] = "L3"
        actions.append("SLA_L3_ESCALATE")
    elif cur >= sla["resolve_due"] and sla["level"] not in ("L2", "L3"):
        sla["level"] = "L2"
        actions.append("SLA_L2_ESCALATE")
    elif cur >= sla["l1_remind_at"] and sla["level"] == "L0":
        sla["level"] = "L1"
        actions.append("SLA_L1_REMIND")
    ticket["sla"] = sla
    return actions
