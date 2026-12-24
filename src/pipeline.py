"""端到端编排主控：OCR→解析→映射→异常→状态机→派单→SLA→通知→日志。个人项目/模拟数据验证。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from common import DISCLAIMER, fmt_dt, load_json, new_trace_id
from dispatcher import build_sla, dispatch, evaluate_sla
from exception_engine import detect
from llm_adapter import extract
from mapper import map_document
from mock_api_client import MockApiClient
from state_machine import StateMachine
from tracing import Tracer


def _fetch_snapshots(doc_type: str, sf: dict, client: MockApiClient,
                     tracer: Tracer, simulate_fail: str | None) -> tuple[dict, list[dict]]:
    snaps: dict[str, Any] = {}
    dead_letters: list[dict] = []
    first = True

    def get(path: str, key: str, entity_id: str):
        nonlocal first
        fail = simulate_fail if first else None
        first = False
        res = client.call("GET", path, simulate_fail=fail, entity_id=entity_id)
        if res.get("dead_letter"):
            dead_letters.append({"path": path, "result": res})
            return None
        return res.get("data")

    if doc_type == "platform_order":
        oid = sf.get("platform_order_id", "")
        snaps["order"] = get(f"/api/oms/orders/{oid}", "order", oid)
        sku = sf.get("sku", "")
        snaps["inventory"] = get(f"/api/wms/inventory/{sku}", "inventory", sku)
        po_no = load_json(_snapshot_path()).get("sku_po", {}).get(sku, "")
        if po_no:
            snaps["purchase_order"] = get(f"/api/erp/purchase_orders/{po_no}", "purchase_order", po_no)
    elif doc_type == "shipping_label":
        tn = sf.get("tracking_no", "")
        snaps["tracking"] = get(f"/api/tms/tracking/{tn}", "tracking", tn)
    elif doc_type == "purchase_order":
        po_no = sf.get("po_no", "")
        snaps["purchase_order"] = get(f"/api/erp/purchase_orders/{po_no}", "purchase_order", po_no)
    elif doc_type == "commercial_invoice":
        po_no = sf.get("po_no", "")
        if po_no:
            snaps["purchase_order"] = get(f"/api/erp/purchase_orders/{po_no}", "purchase_order", po_no)
    return snaps, dead_letters


def _snapshot_path():
    from common import DATA_DIR
    return DATA_DIR / "system_snapshot.json"


def _send_notification(client: MockApiClient, tracer: Tracer, title: str,
                       content: str, sla_level: str, trace_id: str, entity_id: str) -> dict:
    res = client.call("POST", "/api/webhook/notify", body={
        "title": title, "content": content, "sla_level": sla_level,
        "trace_id": trace_id, "data_disclaimer": DISCLAIMER,
    }, entity_id=entity_id)
    if res.get("ok"):
        tracer.log("NOTIFY", "通知中心", "INFO", f"生成中文通知卡片:{title}", entity_id,
                   {"sla_level": sla_level, "idempotency_key": res.get("idempotency_key")})
    return res


def run_document(doc: dict[str, Any], client: MockApiClient, now: datetime,
                 active_load: dict[str, int] | None = None,
                 seen_doc_keys: set[str] | None = None,
                 seen_exception_keys: set[str] | None = None,
                 use_llm: bool = False,
                 simulate_fail: str | None = None,
                 manual_patch: dict[str, str] | None = None) -> dict[str, Any]:
    active_load = active_load if active_load is not None else {}
    seen_doc_keys = seen_doc_keys if seen_doc_keys is not None else set()
    seen_exception_keys = seen_exception_keys if seen_exception_keys is not None else set()

    trace_id = new_trace_id(f"{doc['doc_id']}|{doc['doc_type']}")
    tracer = Tracer(trace_id, now)
    client.tracer = tracer
    doc_key = f"{doc['doc_id']}|{doc['doc_type']}"
    result: dict[str, Any] = {
        "doc_id": doc["doc_id"], "doc_type": doc["doc_type"], "trace_id": trace_id,
        "status": "STARTED", "tickets": [], "manual_confirms": [], "dead_letters": [],
        "notifications": [], "errors": [],
    }

    if doc_key in seen_doc_keys:
        tracer.log("INGEST", "单据接入", "INFO", "重复单据幂等跳过", doc["doc_id"], {"doc_key": doc_key})
        result.update({"status": "DUPLICATE_SKIPPED", "trace_summary": tracer.summary()})
        return result
    seen_doc_keys.add(doc_key)

    tracer.log("INGEST", "单据接入", "INFO", f"接入模拟单据({doc['doc_type']})", doc["doc_id"],
               {"source": DISCLAIMER, "noise_level": doc.get("noise_level", 0)})
    if not doc.get("ocr_text"):
        tracer.log("OCR", "模拟OCR", "ERROR", "OCR文本层为空，转人工确认", doc["doc_id"])
        result.update({"status": "MANUAL_CONFIRM", "manual_confirms": [
            {"reason": "OCR_EMPTY", "doc_id": doc["doc_id"], "trace_id": trace_id}]})
        result["trace_summary"] = tracer.summary()
        return result
    tracer.log("OCR", "模拟OCR", "INFO", "获取模拟OCR文本层", doc["doc_id"],
               {"noise": doc.get("noise", {})})

    parsed = extract(doc, use_llm=use_llm)
    if manual_patch:
        from common import load_mapping
        parsed["fields"].update(manual_patch)
        parsed["low_confidence_fields"] = [k for k in parsed["low_confidence_fields"] if k not in manual_patch]
        parsed["missing_required"] = [k for k in load_mapping()["doc_types"][doc["doc_type"]]["required"]
                                      if k not in parsed["fields"]]
        parsed["needs_manual_confirm"] = bool(parsed["low_confidence_fields"] or parsed["missing_required"])
        for k in manual_patch:
            if k in parsed["confidence"]:
                parsed["confidence"][k] = 0.99
        tracer.log("MANUAL_CONFIRM", "解析审核员", "INFO", "人工确认并修正低置信字段", doc["doc_id"],
                   {"patched_fields": manual_patch})
        result["manual_confirms"].append({"reason": "LOW_CONFIDENCE_PATCHED", "fields": manual_patch,
                                          "trace_id": trace_id})
    tracer.log("PARSE", "LLM结构化", "INFO", f"结构化抽取完成(mode={parsed['mode']})", doc["doc_id"],
               {"fields": parsed["fields"], "confidence": parsed["confidence"],
                "low_confidence_fields": parsed["low_confidence_fields"]})

    mapped = map_document(parsed)
    tracer.log("MAP", "字段映射", "INFO", f"字段标准化完成，命中{len(mapped['mapping_hits'])}项", doc["doc_id"],
               {"standard_fields": mapped["standard_fields"],
                "target_mapping": mapped["target_mapping"],
                "validation_errors": mapped["validation_errors"]})

    if parsed["needs_manual_confirm"] or mapped["needs_manual_confirm"]:
        reasons = []
        if parsed["low_confidence_fields"]:
            reasons.append("LOW_CONFIDENCE:" + ",".join(parsed["low_confidence_fields"]))
        if parsed["missing_required"]:
            reasons.append("MISSING_REQUIRED:" + ",".join(parsed["missing_required"]))
        reasons.extend(mapped["validation_errors"])
        tracer.log("MANUAL_CONFIRM", "解析审核员", "WARN", "置信度/校验未通过，暂停自动流转", doc["doc_id"],
                   {"reasons": reasons})
        result.update({"status": "MANUAL_CONFIRM", "parsed": parsed, "mapped": mapped,
                       "manual_confirms": result["manual_confirms"] + [
                           {"reason": ";".join(reasons), "doc_id": doc["doc_id"], "trace_id": trace_id}]})
        result["trace_summary"] = tracer.summary()
        return result

    # 写入标准化单据（模拟 ERP）
    write_res = client.call("POST", "/api/erp/documents", body={
        "doc_id": doc["doc_id"], "doc_type": doc["doc_type"],
        "standard_fields": mapped["standard_fields"], "trace_id": trace_id,
        "data_disclaimer": DISCLAIMER,
    }, entity_id=doc["doc_id"])
    if write_res.get("dead_letter"):
        result["dead_letters"].append({"step": "ERP_WRITE", "result": write_res})
        result["status"] = "DEAD_LETTER"
        tracer.log("MANUAL_CONFIRM", "系统", "ERROR", "ERP写入重试耗尽，进入死信", doc["doc_id"])
        result["trace_summary"] = tracer.summary()
        return result

    snaps, dead = _fetch_snapshots(doc["doc_type"], mapped["standard_fields"], client, tracer, simulate_fail)
    result["dead_letters"].extend(dead)
    if dead:
        result["status"] = "DEAD_LETTER"
        result["manual_confirms"].append({"reason": "API_RETRY_EXHAUSTED", "doc_id": doc["doc_id"],
                                          "trace_id": trace_id})
        result["trace_summary"] = tracer.summary()
        return result

    exceptions = detect(doc["doc_type"], mapped["standard_fields"], snaps, now)
    tracer.log("EXCEPTION", "异常识别", "INFO", f"命中{len(exceptions)}类异常", doc["doc_id"],
               {"exceptions": [e["exception_code"] for e in exceptions], "snapshots": snaps})

    sm = StateMachine()
    for ex in exceptions:
        ekey = f"{doc['doc_id']}|{ex['exception_code']}"
        if ekey in seen_exception_keys:
            tracer.log("EXCEPTION", "异常识别", "INFO", "异常事件幂等跳过", ekey)
            continue
        seen_exception_keys.add(ekey)

        ticket_id = "TK-" + new_trace_id(ekey).replace("TRC-", "")
        ticket: dict[str, Any] = {
            "ticket_id": ticket_id, "doc_id": doc["doc_id"],
            "exception_code": ex["exception_code"], "exception_cn": ex["exception_cn"],
            "evidence": ex["evidence"], "status": "DETECTED", "created_at": fmt_dt(now),
            "trace_id": trace_id, "data_disclaimer": DISCLAIMER,
        }
        tracer.log("EXCEPTION", "异常识别", "INFO", f"识别异常:{ex['exception_cn']}", ticket_id,
                   {"evidence": ex["evidence"]})
        sm.transition(ticket, "TRIAGED", "异常识别", "完成定级与证据复核", tracer)
        d = dispatch(ex["exception_code"], ex["context"], active_load)
        ticket.update({"severity": d["severity"], "team": d["team"],
                       "assignee": d["assignee"], "lead": d.get("lead"),
                       "rule_priority": d["rule_priority"],
                       "sla": build_sla(d["severity"], now)})
        if d["needs_manual_confirm"]:
            sm.transition(ticket, "MANUAL_CONFIRM", "派单引擎", d["reason"], tracer)
            result["manual_confirms"].append({"reason": d["reason"], "ticket_id": ticket_id,
                                              "trace_id": trace_id})
        else:
            sm.transition(ticket, "ASSIGNED", "派单引擎",
                          f"规则P{d['rule_priority']}→{d['team']}→{d['assignee']}", tracer)
            active_load[d["assignee"]] = active_load.get(d["assignee"], 0) + 1

        cb = client.call("POST", "/api/webhook/exception", body={
            "ticket_id": ticket_id, "exception_code": ex["exception_code"],
            "owner_group": d["team"], "assignee": d["assignee"], "trace_id": trace_id,
        }, entity_id=ticket_id)
        title = f"[{d['severity']}] {ex['exception_cn']} 异常派单"
        content = (f"工单 {ticket_id}｜责任组 {d['team']}｜处理人 {d['assignee']}｜"
                   f"解决时限 {ticket['sla']['resolve_due']}｜trace {trace_id}")
        notif = _send_notification(client, tracer, title, content, "L0", trace_id, ticket_id)
        result["notifications"].append({"ticket_id": ticket_id, "title": title, "response": notif})
        actions = evaluate_sla(ticket, now)
        ticket["sla_actions"] = actions
        result["tickets"].append(ticket)

    result["status"] = "COMPLETED" if exceptions else "NO_EXCEPTION"
    result["parsed"] = parsed
    result["mapped"] = mapped
    result["snapshots"] = snaps
    result["trace_summary"] = tracer.summary()
    return result


def escalate_ticket(ticket: dict[str, Any], level: str, now: datetime,
                    client: MockApiClient) -> dict[str, Any]:
    """SLA 升级演示：状态迁移 ESCALATED + 重派组长 + 通知留痕。"""
    trace_id = ticket["trace_id"]
    tracer = Tracer(trace_id, now)
    client.tracer = tracer
    sm = StateMachine()
    if ticket["status"] not in ("ASSIGNED", "IN_PROGRESS", "ESCALATED"):
        return {"ok": False, "reason": "ILLEGAL_STATE_FOR_ESCALATION", "status": ticket["status"]}
    if ticket["status"] != "ESCALATED":
        sm.transition(ticket, "ESCALATED", "SLA引擎", f"SLA {level} 升级", tracer)
    lead = ticket.get("lead") or "主管_异常管理"
    ticket["escalated_to"] = lead
    ticket["sla"]["level"] = level
    title = f"[SLA {level}] {ticket['exception_cn']} 升级通知"
    content = (f"工单 {ticket['ticket_id']}｜升级至 {lead}｜严重度 {ticket['severity']}｜"
               f"证据 {ticket['evidence']['rule_id']}｜trace {trace_id}")
    client.call("POST", "/api/webhook/notify", body={
        "title": title, "content": content, "sla_level": level,
        "trace_id": trace_id, "data_disclaimer": DISCLAIMER,
    }, entity_id=ticket["ticket_id"])
    tracer.log("SLA", "SLA引擎", "WARN", f"SLA {level} 升级完成，重派至 {lead}", ticket["ticket_id"])
    return {"ok": True, "ticket_id": ticket["ticket_id"], "level": level, "escalated_to": lead,
            "trace_summary": tracer.summary()}
