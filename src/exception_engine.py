"""6类订单履约与售后异常识别引擎（规则可解释、证据留痕）。个人项目/模拟数据验证。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from common import parse_dt

EXCEPTION_CN = {
    "OUT_OF_STOCK": "缺货",
    "DELAYED_SHIPMENT": "延迟发货",
    "LOGISTICS_STALL": "物流停滞",
    "CUSTOMS_HOLD": "清关异常",
    "REFUND_RETURN": "退款退货",
    "ATOZ_CLAIM": "A-to-Z索赔（A-to-Z claim）",
}


def _ev(source: str, fields: dict, threshold: str, rule_id: str) -> dict:
    return {"source": source, "fields": fields, "threshold": threshold, "rule_id": rule_id}


def detect(doc_type: str, standard_fields: dict[str, Any], snapshots: dict[str, Any],
           now: datetime) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def add(code: str, evidence: dict, context: dict | None = None):
        found.append({
            "exception_code": code,
            "exception_cn": EXCEPTION_CN[code],
            "evidence": evidence,
            "context": context or {},
        })

    # 平台订单：售后 / 索赔 / 延迟发货 / 缺货
    if doc_type == "platform_order":
        oid = standard_fields.get("platform_order_id")
        order = snapshots.get("order") or {}
        status = order.get("order_status") or standard_fields.get("order_status")
        claim = order.get("claim_type") or standard_fields.get("claim_type") or ""

        if "A-to-Z" in str(claim) or "索赔" in str(claim):
            add("ATOZ_CLAIM", _ev("平台订单/OMS", {"claim_type": claim, "platform_order_id": oid},
                                  "claim_type 含 A-to-Z 或索赔标记", "EX-06"))

        if status in ("退款中", "退货中"):
            add("REFUND_RETURN", _ev("平台订单/OMS", {"order_status": status, "platform_order_id": oid},
                                     "order_status ∈ {退款中, 退货中}", "EX-05"))

        ship_by = order.get("ship_by_date") or standard_fields.get("ship_by_date")
        if ship_by and status not in ("已发货", "已妥投", "已取消", "退款中", "退货中"):
            if now.date() > parse_dt(ship_by).date():
                add("DELAYED_SHIPMENT", _ev("OMS订单", {"ship_by_date": ship_by, "order_status": status,
                                                        "check_date": now.strftime("%Y-%m-%d")},
                                            "当前日期 > 最晚发货日 且未发货", "EX-02"))

        inv = snapshots.get("inventory") or {}
        qty = int(order.get("qty") or standard_fields.get("qty") or 0)
        avail = int(inv.get("available_qty", 0))
        if avail < qty:
            po = snapshots.get("purchase_order") or {}
            po_passed = bool(po.get("promised_date_passed"))
            add("OUT_OF_STOCK", _ev("WMS库存/ERP采购单",
                                    {"sku": standard_fields.get("sku"), "available_qty": avail,
                                     "required_qty": qty, "po_promised_date_passed": po_passed},
                                    "available_qty < 订单 qty", "EX-01"),
                {"po_promised_date_passed": po_passed})

    # 物流单：物流停滞 / 清关异常
    if doc_type == "shipping_label":
        tr = snapshots.get("tracking") or {}
        hours = float(tr.get("last_update_hours_ago", 0))
        delivered = bool(tr.get("delivered", False))
        if not delivered and hours > 72:
            add("LOGISTICS_STALL", _ev("TMS轨迹",
                                       {"tracking_no": standard_fields.get("tracking_no"),
                                        "last_update_hours_ago": hours, "delivered": delivered},
                                       "轨迹停滞 > 72 小时且未妥投", "EX-03"))
        cstatus = tr.get("customs_status") or standard_fields.get("customs_status") or ""
        chours = float(tr.get("customs_hold_hours", 0))
        if cstatus in ("扣关", "待补资料", "查验") or chours > 48:
            add("CUSTOMS_HOLD", _ev("TMS清关节点",
                                    {"customs_status": cstatus, "customs_hold_hours": chours,
                                     "tracking_no": standard_fields.get("tracking_no")},
                                    "清关状态 ∈ {扣关, 待补资料, 查验} 或停留 > 48h", "EX-04"))

    # 采购单：到货逾期单独不生成异常工单，作为缺货归因上下文
    if doc_type == "purchase_order":
        po = snapshots.get("purchase_order") or {}
        if po.get("promised_date_passed") and not po.get("received", True):
            add("OUT_OF_STOCK", _ev("ERP采购单",
                                    {"po_no": standard_fields.get("po_no"),
                                     "promised_delivery_date": standard_fields.get("promised_delivery_date"),
                                     "received": po.get("received")},
                                    "承诺到货日已过且未入库", "EX-01B"),
                {"po_promised_date_passed": True})

    return found
