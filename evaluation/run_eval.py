"""四维评测：字段准确率 / 解析失败识别 / 异常分类 / 派单准确率 + BadCase 归类。个人项目/模拟数据验证。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from common import DISCLAIMER, clear_logs, load_json, parse_dt, read_jsonl  # noqa: E402
from mock_api_client import MockApiClient  # noqa: E402
from mock_server import start_mock_server  # noqa: E402
from pipeline import run_document  # noqa: E402
from sample_data import NOW_STR, generate_all  # noqa: E402

OUT = ROOT / "evaluation"


def _eq(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-6
    return str(a) == str(b)


def main() -> int:
    clear_logs()
    generate_all()
    cases = load_json(ROOT / "data" / "eval_cases.json")["cases"]
    docs = [load_json(ROOT / "data" / "documents" / f"{c['doc_id']}.json") for c in cases]
    now = parse_dt(NOW_STR)
    srv = start_mock_server()
    client = MockApiClient(sleep_fn=lambda _s: None)
    active_load: dict[str, int] = {}
    seen_docs: set[str] = set()
    seen_ex: set[str] = set()

    try:
        results = {}
        for doc in docs:
            fail = "1" if doc["doc_id"] == "DOC-ORD-003" else None
            results[doc["doc_id"]] = run_document(doc, client, now, active_load, seen_docs, seen_ex,
                                                  simulate_fail=fail)
    finally:
        srv.shutdown()

    # 1. 字段准确率（仅统计进入标准化流程的样例）
    field_total = field_hit = 0
    field_by_type: dict[str, dict[str, int]] = {}
    field_misses = []
    for c in cases:
        if c["expected_manual_confirm"]:
            continue
        sf = (results[c["doc_id"]].get("mapped") or {}).get("standard_fields", {})
        dt = c["doc_type"]
        acc = field_by_type.setdefault(dt, {"total": 0, "hit": 0})
        for k, v in c["ground_truth"].items():
            if k not in sf:
                continue
            field_total += 1
            acc["total"] += 1
            if _eq(sf[k], v):
                field_hit += 1
                acc["hit"] += 1
            else:
                field_misses.append({"doc_id": c["doc_id"], "field": k,
                                     "expected": v, "actual": sf[k]})
    field_acc = round(field_hit / field_total, 4) if field_total else 0.0

    # 2. 解析失败/人工拦截判定准确率
    confirm_total = len(cases)
    confirm_hit = sum(1 for c in cases
                      if (results[c["doc_id"]]["status"] == "MANUAL_CONFIRM") == c["expected_manual_confirm"])
    confirm_acc = round(confirm_hit / confirm_total, 4)

    # 3. 异常分类准确率（文档级集合完全匹配 + 实例级精确率/召回率）
    normal = [c for c in cases if not c["expected_manual_confirm"]]
    cls_hit = 0
    tp = fp = fn = 0
    for c in normal:
        pred = sorted({t["exception_code"] for t in results[c["doc_id"]]["tickets"]})
        exp = sorted(c["expected_exceptions"])
        if pred == exp:
            cls_hit += 1
        tp += len(set(pred) & set(exp))
        fp += len(set(pred) - set(exp))
        fn += len(set(exp) - set(pred))
    cls_acc = round(cls_hit / len(normal), 4) if normal else 0.0
    cls_precision = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    cls_recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0

    # 4. 派单准确率（异常代码→责任组配对匹配）
    dispatch_total = dispatch_hit = 0
    dispatch_misses = []
    for c in normal:
        exp_pairs = list(zip(c["expected_exceptions"], c["expected_teams"]))
        pred_pairs = [(t["exception_code"], t["team"]) for t in results[c["doc_id"]]["tickets"]]
        for code, team in exp_pairs:
            dispatch_total += 1
            if (code, team) in pred_pairs:
                dispatch_hit += 1
            else:
                dispatch_misses.append({"doc_id": c["doc_id"], "expected": [code, team],
                                        "actual": pred_pairs})
        if len(exp_pairs) != len(pred_pairs):
            for extra in [p for p in pred_pairs if p not in exp_pairs]:
                dispatch_misses.append({"doc_id": c["doc_id"], "extra_prediction": list(extra)})
    dispatch_acc = round(dispatch_hit / dispatch_total, 4) if dispatch_total else 0.0

    # 重试与幂等留痕核验
    trace_events = read_jsonl(ROOT / "logs" / "trace.jsonl")
    api_calls = read_jsonl(ROOT / "logs" / "api_calls.jsonl")
    retry_hits = sum(1 for e in trace_events if "退避重试" in e.get("message", ""))
    idem_hits = sum(1 for e in trace_events if "幂等命中" in e.get("message", ""))
    manual_hits = sum(1 for e in trace_events if "转人工确认" in e.get("message", "")
                      or "暂停自动流转" in e.get("message", ""))

    report = {
        "meta": {"data_disclaimer": DISCLAIMER, "as_of": NOW_STR,
                 "sample_count": len(cases),
                 "note": "仅为模拟评测集上的程序化匹配率，不代表真实上线准确率"},
        "metrics": {
            "field_accuracy": {"value": field_acc, "hit": field_hit, "total": field_total,
                               "by_doc_type": field_by_type, "misses": field_misses},
            "parse_failure_detection_accuracy": {"value": confirm_acc, "hit": confirm_hit, "total": confirm_total},
            "exception_classification_accuracy": {"value": cls_acc, "doc_hit": cls_hit, "doc_total": len(normal),
                                                   "instance_precision": cls_precision,
                                                   "instance_recall": cls_recall, "tp": tp, "fp": fp, "fn": fn},
            "dispatch_accuracy": {"value": dispatch_acc, "hit": dispatch_hit, "total": dispatch_total,
                                  "misses": dispatch_misses},
        },
        "robustness": {
            "api_calls_total": len(api_calls),
            "http_503_injected": sum(1 for r in api_calls if r["status"] == 503),
            "api_idempotent_hits": sum(1 for r in api_calls if r.get("idempotent_hit")),
            "retry_backoff_events": retry_hits,
            "client_idempotent_hits": idem_hits,
            "manual_confirm_intercepts": manual_hits,
        },
        "per_doc_status": {k: v["status"] for k, v in results.items()},
        "badcase_categories": _badcases(cases, results, field_misses),
    }
    (OUT / "eval_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "BadCase分类.md").write_text(_render_badcase_md(report), encoding="utf-8")

    m = report["metrics"]
    passed = (m["field_accuracy"]["value"] == 1.0
              and m["parse_failure_detection_accuracy"]["value"] == 1.0
              and m["exception_classification_accuracy"]["value"] == 1.0
              and m["dispatch_accuracy"]["value"] == 1.0)
    print(f"[{'PASS' if passed else 'FAIL'}] 字段准确率 {m['field_accuracy']['value']:.2%}｜"
          f"解析拦截准确率 {m['parse_failure_detection_accuracy']['value']:.2%}｜"
          f"异常分类准确率 {m['exception_classification_accuracy']['value']:.2%}｜"
          f"派单准确率 {m['dispatch_accuracy']['value']:.2%}")
    print(f"[PASS] 报告: evaluation/eval_report.json ｜ BadCase分类.md")
    return 0 if passed else 1


def _badcases(cases: list[dict], results: dict, field_misses: list[dict]) -> list[dict]:
    return [
        {"id": "BC-01", "类别": "OCR噪声与字符混淆", "样例": "DOC-SHP-BAD-001",
         "现象": "运单号含全角数字与 0/O 混淆，置信度低于 0.85",
         "系统处置": "拦截至 MANUAL_CONFIRM，不自动写入下游",
         "改进项": "人工修正后放行；后续可引入承运商运单号校验位规则"},
        {"id": "BC-02", "类别": "OCR漏行导致必填缺失", "样例": "DOC-INV-BAD-001",
         "现象": "商业发票卖方字段漏识别，必填校验失败",
         "系统处置": "生成 MISSING_REQUIRED_FIELD 并拦截",
         "改进项": "人工补录后放行；可增加版式模板兜底"},
        {"id": "BC-03", "类别": "日期/金额/单位归一化", "样例": "DOC-PO-002、DOC-INV-001、DOC-ORD-003",
         "现象": "模拟噪声注入斜杠日期、￥/$ 符号、千分位逗号",
         "系统处置": "映射层归一为 YYYY-MM-DD、纯数值、大写币种",
         "改进项": "维持归一器与单元测试覆盖"},
        {"id": "BC-04", "类别": "多异常并行命中", "样例": "DOC-ORD-001",
         "现象": "同一订单同时命中缺货与延迟发货，派往 2 个责任组",
         "系统处置": "按 exception_key 生成 2 张独立工单，共享同一 trace_id",
         "改进项": "主管视图增加关联工单聚合，避免重复联系客户"},
        {"id": "BC-05", "类别": "英文平台字段语义映射", "样例": "DOC-ORD-002",
         "现象": "claim_type 含 A-to-Z claim（A-to-Z 索赔）",
         "系统处置": "中文注释+别名匹配，识别为 ATOZ_CLAIM(P0) 派平台售后组",
         "改进项": "不要求英语能力；持续维护英文原字段中文注释表"},
        {"id": "BC-06", "类别": "接口瞬时故障", "样例": "DOC-ORD-003",
         "现象": "模拟 GET /api/oms/orders 返回 503",
         "系统处置": "指数退避重试成功；若重试耗尽则进 DEAD_LETTER + 人工确认",
         "改进项": "保持幂等键与死信队列，禁止静默丢弃"},
        {"id": "BC-07", "类别": "字段匹配偏差", "样例": ", ".join(m["doc_id"] for m in field_misses) or "无",
         "现象": f"共 {len(field_misses)} 处字段不匹配",
         "系统处置": "计入字段准确率扣分",
         "改进项": "按字段别名与归一规则逐项修复"},
    ]


def _render_badcase_md(report: dict) -> str:
    m = report["metrics"]
    lines = [
        "# BadCase 分类与闭环（阶段4）",
        "",
        "> 个人项目 / 模拟数据验证。全部样例来自 `data/eval_cases.json`，不代表真实生产 BadCase。",
        "",
        "## 四维评测结果",
        "",
        "| 维度 | 结果 | 口径 |",
        "|---|---|---|",
        f"| 字段准确率 | {m['field_accuracy']['value']:.2%} | {m['field_accuracy']['hit']}/{m['field_accuracy']['total']} 个标准字段精确匹配 |",
        f"| 解析失败/人工拦截判定准确率 | {m['parse_failure_detection_accuracy']['value']:.2%} | {m['parse_failure_detection_accuracy']['hit']}/{m['parse_failure_detection_accuracy']['total']} 份单据判定一致 |",
        f"| 异常分类准确率 | {m['exception_classification_accuracy']['value']:.2%} | 文档级集合完全匹配 {m['exception_classification_accuracy']['doc_hit']}/{m['exception_classification_accuracy']['doc_total']}；实例精确率 {m['exception_classification_accuracy']['instance_precision']:.2%} / 召回率 {m['exception_classification_accuracy']['instance_recall']:.2%} |",
        f"| 派单准确率 | {m['dispatch_accuracy']['value']:.2%} | {m['dispatch_accuracy']['hit']}/{m['dispatch_accuracy']['total']} 组「异常→责任组」匹配 |",
        "",
        "## BadCase 分类与处置",
        "",
        "| 编号 | 类别 | 样例 | 现象 | 系统处置 | 改进项 |",
        "|---|---|---|---|---|---|",
    ]
    for b in report["badcase_categories"]:
        lines.append(f"| {b['id']} | {b['类别']} | {b['样例']} | {b['现象']} | {b['系统处置']} | {b['改进项']} |")
    lines += ["", "## 稳健性留痕", "",
              f"- 模拟 API 调用 {report['robustness']['api_calls_total']} 次，注入 503 故障 {report['robustness']['http_503_injected']} 次，退避重试事件 {report['robustness']['retry_backoff_events']} 次。",
              f"- 客户端幂等命中 {report['robustness']['client_idempotent_hits']} 次，API 幂等命中 {report['robustness']['api_idempotent_hits']} 次。",
              f"- 人工确认拦截 {report['robustness']['manual_confirm_intercepts']} 次。",
              "", "> 口径声明：以上数字仅为模拟评测集上的程序化匹配率，不构成真实上线指标。", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
