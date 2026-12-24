"""本地模拟 API 服务：OMS/WMS/TMS/ERP + Webhook。个人项目/模拟数据验证。"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from common import DATA_DIR, DISCLAIMER, LOGS_DIR, append_jsonl, fmt_dt, load_json

SNAPSHOT_PATH = DATA_DIR / "system_snapshot.json"
_idempotency_store: dict[str, dict] = {}
_fail_once: set[str] = set()
_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # 静默标准库访问日志，业务日志单独落盘

    def _send(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method: str):
        t0 = time.time()
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)
        snapshot = load_json(SNAPSHOT_PATH)
        status = 200
        result: dict = {"request_id": f"REQ-{int(t0*1000)}", "source": DISCLAIMER, "path": path}

        # 故障注入：simulate_fail=1 仅首次失败；always 恒失败
        fail_mode = qs.get("simulate_fail", [None])[0]
        if fail_mode:
            key = path + "|" + str(fail_mode)
            with _lock:
                should_fail = fail_mode == "always" or key not in _fail_once
                if should_fail and fail_mode == "1":
                    _fail_once.add(key)
            if should_fail:
                status = 503
                result.update({"ok": False, "error": "SIMULATED_TRANSIENT_FAILURE"})
                self._record(method, path, status, result, time.time() - t0)
                return self._send(status, result)

        if method == "GET":
            seg = path.strip("/").split("/")
            if path == "/api/health":
                result.update({"ok": True, "status": "UP"})
            elif len(seg) == 4 and seg[0:2] == ["api", "oms"] and seg[2] == "orders":
                item = snapshot["orders"].get(seg[3])
                result.update({"ok": bool(item), "data": item})
                if not item:
                    status = 404
            elif len(seg) == 4 and seg[0:2] == ["api", "wms"] and seg[2] == "inventory":
                item = snapshot["inventory"].get(seg[3])
                result.update({"ok": bool(item), "data": item})
                if not item:
                    status = 404
            elif len(seg) == 4 and seg[0:2] == ["api", "tms"] and seg[2] == "tracking":
                item = snapshot["tracking"].get(seg[3])
                result.update({"ok": bool(item), "data": item})
                if not item:
                    status = 404
            elif len(seg) == 4 and seg[0:2] == ["api", "erp"] and seg[2] == "purchase_orders":
                item = snapshot["purchase_orders"].get(seg[3])
                result.update({"ok": bool(item), "data": item})
                if not item:
                    status = 404
            else:
                status = 404
                result.update({"ok": False, "error": "NOT_FOUND"})

        elif method == "POST":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            idem = body.get("idempotency_key") or (
                f"{body.get('doc_id')}|{body.get('doc_type')}" if path == "/api/erp/documents" else
                body.get("ticket_id", "") + "|" + str(body.get("sla_level", "")) + "|" + str(body.get("decision", ""))
            )
            with _lock:
                if idem in _idempotency_store:
                    result = dict(_idempotency_store[idem])
                    result["idempotent_hit"] = True
                    self._record(method, path, 200, result, time.time() - t0)
                    return self._send(200, result)
                result.update({"ok": True, "accepted": True, "idempotency_key": idem, "echo": body})
                _idempotency_store[idem] = dict(result)

        self._record(method, path, status, result, time.time() - t0)
        self._send(status, result)

    def _record(self, method: str, path: str, status: int, result: dict, elapsed: float):
        append_jsonl(LOGS_DIR / "api_calls.jsonl", {
            "ts": fmt_dt(None), "method": method, "path": path, "status": status,
            "elapsed_ms": round(elapsed * 1000, 2),
            "idempotent_hit": bool(result.get("idempotent_hit")),
            "data_disclaimer": DISCLAIMER,
        })

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


def start_mock_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv
