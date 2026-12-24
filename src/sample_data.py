"""生成模拟单据、系统快照与评测集。个人项目/模拟数据验证。"""
from __future__ import annotations

import json
from pathlib import Path

from common import DATA_DIR, DISCLAIMER, load_json
from ocr_adapter import build_document_record

NOW_STR = "2026-12-24 20:00:00"


def _master() -> dict:
    return load_json(DATA_DIR / "master_data.json")


def build_snapshot() -> dict:
    return {
        "meta": {"data_disclaimer": DISCLAIMER, "as_of": NOW_STR},
        "orders": {
            "A10001": {"platform_order_id": "A10001", "order_status": "待发货", "ship_by_date": "2026-12-20",
                       "sku": "SKU-1001", "qty": 2, "claim_type": "", "data_disclaimer": DISCLAIMER},
            "A10002": {"platform_order_id": "A10002", "order_status": "退款中", "ship_by_date": "2026-12-30",
                       "sku": "SKU-1002", "qty": 1, "claim_type": "A-to-Z claim（A-to-Z 索赔）",
                       "data_disclaimer": DISCLAIMER},
            "A10003": {"platform_order_id": "A10003", "order_status": "已发货", "ship_by_date": "2026-12-30",
                       "sku": "SKU-2003", "qty": 1, "claim_type": "", "data_disclaimer": DISCLAIMER},
            "A10004": {"platform_order_id": "A10004", "order_status": "待发货", "ship_by_date": "2026-12-18",
                       "sku": "SKU-3005", "qty": 1, "claim_type": "", "data_disclaimer": DISCLAIMER},
        },
        "inventory": {
            "SKU-1001": {"available_qty": 0, "warehouse_code": "WH_SZ_01", "data_disclaimer": DISCLAIMER},
            "SKU-1002": {"available_qty": 10, "warehouse_code": "WH_US_WEST", "data_disclaimer": DISCLAIMER},
            "SKU-2003": {"available_qty": 5, "warehouse_code": "WH_US_WEST", "data_disclaimer": DISCLAIMER},
            "SKU-3005": {"available_qty": 8, "warehouse_code": "WH_EU_DE", "data_disclaimer": DISCLAIMER},
        },
        "purchase_orders": {
            "PO-20261201": {"promised_delivery_date": "2026-12-10", "received": False,
                            "supplier_name": "模拟供应商_华南电子", "promised_date_passed": True,
                            "data_disclaimer": DISCLAIMER},
            "PO-20261202": {"promised_delivery_date": "2026-12-30", "received": True,
                            "supplier_name": "模拟供应商_义乌百货", "promised_date_passed": False,
                            "data_disclaimer": DISCLAIMER},
            "PO-20261203": {"promised_delivery_date": "2026-12-18", "received": False,
                            "supplier_name": "模拟供应商_宁波家居", "promised_date_passed": True,
                            "data_disclaimer": DISCLAIMER},
        },
        "tracking": {
            "YT2026120001": {"last_update_hours_ago": 96, "delivered": False, "customs_status": "正常",
                             "customs_hold_hours": 0, "data_disclaimer": DISCLAIMER},
            "YW2026120002": {"last_update_hours_ago": 6, "delivered": False, "customs_status": "扣关",
                             "customs_hold_hours": 60, "data_disclaimer": DISCLAIMER},
            "YT2026120099": {"last_update_hours_ago": 2, "delivered": True, "customs_status": "正常",
                             "customs_hold_hours": 0, "data_disclaimer": DISCLAIMER},
        },
        "sku_po": {"SKU-1001": "PO-20261203", "SKU-1002": "PO-20261202",
                   "SKU-2003": "PO-20261202", "SKU-3005": "PO-20261202"},
    }


def doc_specs() -> list[dict]:
    return [
        {
            "doc_id": "DOC-PO-001", "doc_type": "purchase_order", "noise_level": 0,
            "ground_truth": {"po_no": "PO-20261201", "supplier_name": "模拟供应商_华南电子",
                             "sku": "SKU-1001", "qty": 200, "unit_cost": 28.5, "currency": "CNY",
                             "promised_delivery_date": "2026-12-10", "destination_warehouse": "WH_SZ_01"},
            "expected_exceptions": ["OUT_OF_STOCK"], "expected_teams": ["采购组"],
        },
        {
            "doc_id": "DOC-PO-002", "doc_type": "purchase_order", "noise_level": 1,
            "ground_truth": {"po_no": "PO-20261202", "supplier_name": "模拟供应商_义乌百货",
                             "sku": "SKU-1002", "qty": 100, "unit_cost": 16.8, "currency": "CNY",
                             "promised_delivery_date": "2026-12-30", "destination_warehouse": "WH_US_WEST"},
            "expected_exceptions": [], "expected_teams": [],
        },
        {
            "doc_id": "DOC-SHP-001", "doc_type": "shipping_label", "noise_level": 0,
            "ground_truth": {"tracking_no": "YT2026120001", "carrier": "模拟承运商_云途",
                             "platform_order_id": "A10001", "ship_from": "WH_SZ_01",
                             "ship_to_country": "US", "shipping_service": "经济小包",
                             "declared_weight_kg": 0.68, "customs_status": "正常"},
            "expected_exceptions": ["LOGISTICS_STALL"], "expected_teams": ["物流组"],
        },
        {
            "doc_id": "DOC-SHP-002", "doc_type": "shipping_label", "noise_level": 1,
            "ground_truth": {"tracking_no": "YW2026120002", "carrier": "模拟承运商_燕文",
                             "platform_order_id": "A10002", "ship_from": "WH_SZ_01",
                             "ship_to_country": "DE", "shipping_service": "专线",
                             "declared_weight_kg": 1.2, "customs_status": "扣关"},
            "expected_exceptions": ["CUSTOMS_HOLD"], "expected_teams": ["关务组"],
        },
        {
            "doc_id": "DOC-INV-001", "doc_type": "commercial_invoice", "noise_level": 1,
            "ground_truth": {"invoice_no": "INV-20261201", "po_no": "PO-20261202",
                             "seller_name": "模拟出口商_深圳", "buyer_name": "模拟进口商_美国",
                             "hs_code": "8517.62", "total_amount": 1680.0, "currency": "USD",
                             "invoice_date": "2026-12-05"},
            "expected_exceptions": [], "expected_teams": [],
        },
        {
            "doc_id": "DOC-ORD-001", "doc_type": "platform_order", "noise_level": 0,
            "ground_truth": {"platform_order_id": "A10001", "platform_code": "模拟平台A",
                             "sku": "SKU-1001", "qty": 2, "order_amount": 59.8, "currency": "USD",
                             "fulfillment_channel": "海外仓", "ship_by_date": "2026-12-20",
                             "order_status": "待发货", "claim_type": ""},
            "expected_exceptions": ["OUT_OF_STOCK", "DELAYED_SHIPMENT"],
            "expected_teams": ["采购组", "仓储组"],
        },
        {
            "doc_id": "DOC-ORD-002", "doc_type": "platform_order", "noise_level": 0,
            "ground_truth": {"platform_order_id": "A10002", "platform_code": "模拟平台A",
                             "sku": "SKU-1002", "qty": 1, "order_amount": 29.9, "currency": "USD",
                             "fulfillment_channel": "直发", "ship_by_date": "2026-12-30",
                             "order_status": "退款中", "claim_type": "A-to-Z claim（A-to-Z 索赔）"},
            "expected_exceptions": ["ATOZ_CLAIM", "REFUND_RETURN"],
            "expected_teams": ["平台售后组", "售后组"],
        },
        {
            "doc_id": "DOC-ORD-003", "doc_type": "platform_order", "noise_level": 1,
            "ground_truth": {"platform_order_id": "A10003", "platform_code": "模拟平台B",
                             "sku": "SKU-2003", "qty": 1, "order_amount": 45.0, "currency": "USD",
                             "fulfillment_channel": "海外仓", "ship_by_date": "2026-12-30",
                             "order_status": "已发货", "claim_type": ""},
            "expected_exceptions": [], "expected_teams": [],
        },
        {
            "doc_id": "DOC-SHP-BAD-001", "doc_type": "shipping_label", "noise_level": 2,
            "ground_truth": {"tracking_no": "YT2026120099", "carrier": "模拟承运商_云途",
                             "platform_order_id": "A10003", "ship_from": "WH_SZ_01",
                             "ship_to_country": "US", "shipping_service": "经济小包",
                             "declared_weight_kg": 0.5, "customs_status": "正常"},
            "expected_exceptions": [], "expected_teams": [],
            "expected_manual_confirm": True, "manual_reason": "LOW_CONFIDENCE:tracking_no(0/O混淆+全角数字)",
        },
        {
            "doc_id": "DOC-INV-BAD-001", "doc_type": "commercial_invoice", "noise_level": 0,
            "ground_truth": {"invoice_no": "INV-BAD-001", "po_no": "PO-20261202",
                             "seller_name": "模拟出口商_深圳", "buyer_name": "模拟进口商_美国",
                             "hs_code": "8517.62", "total_amount": 99.0, "currency": "USD",
                             "invoice_date": "2026-12-06"},
            "expected_exceptions": [], "expected_teams": [],
            "expected_manual_confirm": True, "manual_reason": "MISSING_REQUIRED_FIELD:seller_name(模拟OCR漏行)",
            "drop_fields": ["seller_name"],
        },
    ]


def generate_all() -> None:
    out_dir = DATA_DIR / "documents"
    out_dir.mkdir(parents=True, exist_ok=True)
    snapshot = build_snapshot()
    (DATA_DIR / "system_snapshot.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    docs = []
    eval_cases = []
    for idx, spec in enumerate(doc_specs()):
        gt = dict(spec["ground_truth"])
        for k in spec.get("drop_fields", []):
            gt.pop(k, None)
        doc = build_document_record(spec["doc_id"], spec["doc_type"], gt,
                                    spec["noise_level"], seed=idx + 1)
        if spec.get("drop_fields"):
            for k in spec["drop_fields"]:
                doc["ocr_text"] = "\n".join(
                    line for line in doc["ocr_text"].splitlines() if not line.startswith(
                        (load_json(DATA_DIR / "field_mapping.json")["doc_types"][spec["doc_type"]]["fields"][k]["aliases"][1] + "：",
                         load_json(DATA_DIR / "field_mapping.json")["doc_types"][spec["doc_type"]]["fields"][k]["aliases"][1] + ": "))
                )
        doc["expected_exceptions"] = spec["expected_exceptions"]
        doc["expected_teams"] = spec["expected_teams"]
        doc["expected_manual_confirm"] = spec.get("expected_manual_confirm", False)
        doc["manual_reason"] = spec.get("manual_reason", "")
        (out_dir / f"{spec['doc_id']}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        docs.append(doc)
        eval_cases.append({
            "doc_id": doc["doc_id"], "doc_type": doc["doc_type"],
            "ground_truth": spec["ground_truth"],
            "expected_exceptions": spec["expected_exceptions"],
            "expected_teams": spec["expected_teams"],
            "expected_manual_confirm": spec.get("expected_manual_confirm", False),
            "is_badcase_input": spec["noise_level"] >= 2 or bool(spec.get("drop_fields")),
        })

    eval_payload = {
        "meta": {"data_disclaimer": DISCLAIMER, "as_of": NOW_STR,
                 "note": "全部指标仅表示模拟评测集上的程序化匹配率，不代表真实上线准确率"},
        "cases": eval_cases,
    }
    (DATA_DIR / "eval_cases.json").write_text(
        json.dumps(eval_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成 {len(docs)} 份模拟单据、系统快照与评测集（{DISCLAIMER}）")


if __name__ == "__main__":
    generate_all()
