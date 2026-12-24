"""字段映射与标准化：别名归一 → 值归一 → 主数据校验 → 目标系统映射。个人项目/模拟数据验证。"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from common import load_mapping, load_master


def _normalize_number(raw: str) -> float | None:
    s = str(raw).strip().replace(",", "").replace("，", "")
    s = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def _normalize_currency(raw: str, cmap: dict[str, str]) -> str:
    s = str(raw).strip().upper()
    if s in cmap:
        return cmap[s]
    for k, v in cmap.items():
        if k in str(raw):
            return v
    return s if re.fullmatch(r"[A-Z]{3}", s) else ""


def _normalize_date(raw: str, formats: list[str]) -> str:
    s = str(raw).strip().translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


def _normalize_weight(raw: str, units: dict[str, float]) -> float | None:
    num = _normalize_number(raw)
    if num is None:
        return None
    s = str(raw).lower()
    factor = 1.0
    for unit, f in units.items():
        if unit.lower() in s:
            factor = f
            break
    return round(num * factor, 4)


def _normalize_value(field_type: str, raw: str, mapping: dict) -> Any:
    vn = mapping["value_normalization"]
    if field_type == "date":
        return _normalize_date(raw, vn["date_formats"])
    if field_type == "currency":
        return _normalize_currency(raw, vn["currency_map"])
    if field_type == "int":
        n = _normalize_number(raw)
        return int(n) if n is not None else None
    if field_type == "float":
        return _normalize_number(raw)
    if field_type == "weight_kg":
        return _normalize_weight(raw, vn["weight_to_kg"])
    return str(raw).strip()


def map_document(parsed: dict[str, Any]) -> dict[str, Any]:
    doc_type = parsed["doc_type"]
    mapping = load_mapping()
    master = load_master()
    cfg = mapping["doc_types"][doc_type]
    fields_cfg = cfg["fields"]

    standard: dict[str, Any] = {}
    target_map: dict[str, dict[str, str]] = {}
    mapping_hits: list[dict] = []
    errors: list[str] = []

    for std, raw in parsed["fields"].items():
        if std not in fields_cfg:
            continue
        ftype = fields_cfg[std]["type"]
        val = _normalize_value(ftype, raw, mapping)
        standard[std] = val
        t = fields_cfg[std]["target"]
        target_map[std] = {"system": t["system"], "field": t["field"], "field_cn": t["field_cn"]}
        mapping_hits.append({"source_field": std, "standard_field": std,
                             "target_system": t["system"], "target_field": t["field"]})

    # 币种从金额符号推断补齐
    if "currency" not in standard:
        money = standard.get("total_amount") or standard.get("order_amount") or standard.get("unit_cost")
        source_str = " ".join(str(v) for v in parsed["fields"].values())
        if money is not None and any(sym in source_str for sym in ("￥", "¥", "RMB", "人民币")):
            standard["currency"] = "CNY"
        elif money is not None and any(sym in source_str for sym in ("$", "USD", "美元")):
            standard["currency"] = "USD"

    for req in cfg["required"]:
        if standard.get(req) in (None, ""):
            errors.append(f"MISSING_REQUIRED_FIELD:{req}({fields_cfg[req]['cn']})")

    # 主数据校验
    if "destination_warehouse" in standard and standard["destination_warehouse"] not in master["warehouses"]:
        errors.append(f"UNKNOWN_WAREHOUSE:{standard['destination_warehouse']}")
    if "carrier" in standard and standard["carrier"].replace(" ", "") not in [c.replace(" ", "") for c in master["carriers"]]:
        errors.append(f"UNKNOWN_CARRIER:{standard['carrier']}")
    if "platform_code" in standard and standard["platform_code"] not in master["platforms"]:
        errors.append(f"UNKNOWN_PLATFORM:{standard['platform_code']}")
    if standard.get("currency") and standard["currency"] not in ("CNY", "USD", "EUR"):
        errors.append(f"UNSUPPORTED_CURRENCY:{standard['currency']}")

    return {
        "doc_id": parsed["doc_id"],
        "doc_type": doc_type,
        "standard_fields": standard,
        "target_mapping": target_map,
        "mapping_hits": mapping_hits,
        "validation_errors": errors,
        "needs_manual_confirm": bool(errors),
    }
