"""模拟 OCR 文本层生成器：可控噪声，可复现。个人项目/模拟数据验证。"""
from __future__ import annotations

import random
from typing import Any

from common import DISCLAIMER, load_mapping


def _fullwidth_digits(text: str) -> str:
    table = str.maketrans("0123456789", "０１２３４５６７８９")
    return text.translate(table)


def _to_slash_date(text: str) -> str:
    return text.replace("-", "/")


def render_text_layer(ground_truth: dict[str, Any], doc_type: str,
                      noise_level: int = 0, seed: int = 0) -> dict[str, Any]:
    """把标准字段渲染成模拟扫描件的 OCR 文本层，并注入可控噪声。"""
    mapping = load_mapping()["doc_types"][doc_type]
    fields = mapping["fields"]
    rng = random.Random(seed + noise_level * 100)
    # 为各字段准备别名标签
    alias_by_std = {std: (fields[std]["aliases"][1] if len(fields[std]["aliases"]) > 1 else std)
                    for std in fields}
    lines = [f"【模拟单据文本层 | {DISCLAIMER} | 类型:{mapping['中文名']}】"]
    noise: dict[str, float] = {}

    for std, val in ground_truth.items():
        if std not in fields or val is None:
            continue
        label = alias_by_std[std]
        raw = str(val)
        penalty = 0.0
        if noise_level >= 1:
            # 日期格式混用
            if fields[std]["type"] == "date" and rng.random() < 0.7:
                raw = _to_slash_date(raw)
                penalty = max(penalty, 0.02)
            # 金额带符号与千分位
            if fields[std]["type"] in ("float", "int") and fields[std]["type"] != "weight_kg" and rng.random() < 0.5:
                try:
                    num = float(raw)
                    raw = ("￥" if ground_truth.get("currency") == "CNY" else "$") + f"{num:,.2f}"
                    penalty = max(penalty, 0.02)
                except ValueError:
                    pass
            # 少量空格错位
            if rng.random() < 0.3:
                raw = " " + raw
        if noise_level >= 2:
            # 全角数字
            if std in ("tracking_no", "po_no", "invoice_no", "platform_order_id"):
                raw = _fullwidth_digits(raw)
                penalty = max(penalty, 0.08)
            # 0/O 混淆（仅运单号，确定性注入以触发人工确认）
            if std == "tracking_no":
                raw = raw.replace("０", "O", 1).replace("0", "O", 1)
                penalty = max(penalty, 0.30)
        if penalty > 0:
            noise[std] = penalty
        sep = "：" if rng.random() < 0.5 or noise_level == 0 else ": "
        lines.append(f"{label}{sep}{raw}")

    return {"ocr_text": "\n".join(lines), "noise": noise, "noise_level": noise_level}


def build_document_record(doc_id: str, doc_type: str, ground_truth: dict[str, Any],
                          noise_level: int = 0, seed: int = 0) -> dict[str, Any]:
    layer = render_text_layer(ground_truth, doc_type, noise_level, seed)
    return {
        "doc_id": doc_id,
        "doc_type": doc_type,
        "source": DISCLAIMER,
        "ocr_text": layer["ocr_text"],
        "noise": layer["noise"],
        "noise_level": noise_level,
        "ground_truth": ground_truth,
    }
