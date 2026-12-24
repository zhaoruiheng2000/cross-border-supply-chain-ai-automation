"""异常工单状态机：合法迁移校验 + 幂等保护。个人项目/模拟数据验证。"""
from __future__ import annotations

from typing import Any

from common import load_master

STATE_CN = {
    "DETECTED": "已识别", "MANUAL_CONFIRM": "待人工确认", "TRIAGED": "已定级",
    "ASSIGNED": "已派单", "IN_PROGRESS": "处理中", "ESCALATED": "已升级",
    "RESOLVED": "已解决", "REOPENED": "重开", "CLOSED": "已关闭", "DEAD_LETTER": "死信",
}


class TransitionError(ValueError):
    pass


class StateMachine:
    def __init__(self):
        self.transitions: dict[str, list[str]] = load_master()["state_transitions"]

    def can_transition(self, current: str, target: str) -> bool:
        return target in self.transitions.get(current, [])

    def transition(self, ticket: dict[str, Any], target: str, actor: str,
                   reason: str, tracer: Any = None) -> dict[str, Any]:
        current = ticket["status"]
        if current == target:
            if tracer:
                tracer.log("STATE_MACHINE", actor, "INFO", f"重复状态忽略:{current}",
                           ticket["ticket_id"], {"reason": "DUPLICATE_TRANSITION"})
            return {"ok": True, "duplicate": True, "from": current, "to": target}
        if not self.can_transition(current, target):
            msg = f"非法状态迁移:{current}->{target}"
            if tracer:
                tracer.log("STATE_MACHINE", actor, "ERROR", msg, ticket["ticket_id"], {"reason": reason})
            raise TransitionError(msg)
        ticket["status"] = target
        ticket.setdefault("history", []).append({
            "from": current, "to": target, "actor": actor, "reason": reason,
            "state_cn": STATE_CN.get(target, target),
        })
        if tracer:
            tracer.log("STATE_MACHINE", actor, "INFO", f"{current}->{target}({STATE_CN.get(target, target)})",
                       ticket["ticket_id"], {"reason": reason})
        return {"ok": True, "duplicate": False, "from": current, "to": target}
