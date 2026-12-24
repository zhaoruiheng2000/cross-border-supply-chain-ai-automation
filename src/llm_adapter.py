"""OCR+LLM 结构化适配器：默认 Mock 确定性抽取；可选 OpenAI 兼容接口。个人项目/模拟数据验证。"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from common import load_mapping
from ocr_adapter import render_text_layer

_THRESHOLD = 0.85


def _clean_value(raw: str) -> str:
    s = raw.strip()
    # 全角数字转半角
    s = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    return s.strip()


def _mock_extract(ocr_text: str, doc_type: str, noise: dict[str, float]) -> dict[str, Any]:
    fields_cfg = load_mapping()["doc_types"][doc_type]["fields"]
    alias_to_std: dict[str, str] = {}
    for std, cfg in fields_cfg.items():
        for a in cfg["aliases"]:
            alias_to_std[a.strip().lower()] = std

    values: dict[str, str] = {}
    for line in ocr_text.splitlines():
        m = re.match(r"^\s*([^:：]+)\s*[:：]\s*(.*?)\s*$", line)
        if not m:
            continue
        key = _clean_value(m.group(1)).lower()
        std = alias_to_std.get(key)
        if std:
            values[std] = _clean_value(m.group(2))

    # 置信度：基础 1.0 - 噪声惩罚；可疑 0/O 混淆或缺失必填额外扣分
    confidence = {}
    for std in fields_cfg:
        if std in values:
            c = 1.0 - float(noise.get(std, 0.0))
            if std == "tracking_no" and re.search(r"[A-Za-z]", values[std]) and re.search(r"\d", values[std]):
                # 运单号中字母与数字混排且含 O，可能是 0/O 混淆
                if "O" in values[std].upper():
                    c -= 0.12
            confidence[std] = round(max(0.30, min(1.0, c)), 3)
    return {"fields": values, "confidence": confidence, "mode": "mock"}


def _llm_extract(ocr_text: str, doc_type: str, noise: dict[str, float]) -> dict[str, Any]:
    """可选：调用 OpenAI 兼容 /chat/completions 做结构化抽取；失败自动降级 Mock。"""
    import urllib.request

    api_key = os.environ.get("SC_LLM_API_KEY", "")
    base_url = os.environ.get("SC_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("SC_LLM_MODEL", "gpt-4o-mini")
    if not api_key:
        return _mock_extract(ocr_text, doc_type, noise)
    fields_cfg = load_mapping()["doc_types"][doc_type]["fields"]
    spec = {k: v["cn"] for k, v in fields_cfg.items()}
    prompt = (
        "你是跨境单据结构化助手。请从下面的模拟OCR文本中抽取字段，仅返回JSON对象，"
        "键为标准字段名，值为字符串；找不到的字段不要输出。\n"
        f"标准字段说明：{json.dumps(spec, ensure_ascii=False)}\n"
        f"模拟OCR文本：\n{ocr_text}"
    )
    body = json.dumps({
        "model": model, "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    req = urllib.request.Request(
        base_url + "/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        fields = json.loads(m.group(0)) if m else {}
        fields = {k: _clean_value(str(v)) for k, v in fields.items() if k in fields_cfg}
        confidence = {k: round(max(0.30, 1.0 - float(noise.get(k, 0.0))), 3) for k in fields}
        return {"fields": fields, "confidence": confidence, "mode": "llm"}
    except Exception:
        return _mock_extract(ocr_text, doc_type, noise)


def extract(doc: dict[str, Any], use_llm: bool = False) -> dict[str, Any]:
    doc_type = doc["doc_type"]
    ocr_text = doc.get("ocr_text") or render_text_layer(doc.get("ground_truth", {}), doc_type)["ocr_text"]
    noise = doc.get("noise", {})
    res = _llm_extract(ocr_text, doc_type, noise) if use_llm else _mock_extract(ocr_text, doc_type, noise)
    low_conf = [k for k, c in res["confidence"].items() if c < _THRESHOLD]
    required = load_mapping()["doc_types"][doc_type]["required"]
    missing = [k for k in required if k not in res["fields"]]
    return {
        "doc_id": doc.get("doc_id", ""),
        "doc_type": doc_type,
        **res,
        "low_confidence_fields": low_conf,
        "missing_required": missing,
        "needs_manual_confirm": bool(low_conf or missing),
        "threshold": _THRESHOLD,
    }
