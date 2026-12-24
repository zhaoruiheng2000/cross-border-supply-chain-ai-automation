"""模拟 API 客户端：指数退避重试 + 幂等键 + 死信。个人项目/模拟数据验证。"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from typing import Any

from common import load_master

BASE_URL = "http://127.0.0.1:8765"


class MockApiClient:
    def __init__(self, base_url: str = BASE_URL, tracer: Any = None, sleep_fn=time.sleep):
        self.base_url = base_url.rstrip("/")
        self.tracer = tracer
        self.sleep_fn = sleep_fn
        self.policy = load_master()["retry_policy"]
        self._idem_cache: dict[str, dict] = {}

    def call(self, method: str, path: str, body: dict | None = None,
             simulate_fail: str | None = None, entity_id: str = "") -> dict[str, Any]:
        idem_raw = f"{method}|{path}|" + json.dumps(body or {}, sort_keys=True, ensure_ascii=False)
        idem_key = "IDM-" + hashlib.md5(idem_raw.encode("utf-8")).hexdigest()[:12]
        if body is not None:
            body = {**body, "idempotency_key": idem_key}
        if idem_key in self._idem_cache:
            if self.tracer:
                self.tracer.log("API_CALL", "MockApiClient", "INFO", "幂等命中，跳过重复写入",
                                entity_id, {"path": path, "idempotency_key": idem_key})
            return {**self._idem_cache[idem_key], "idempotent_hit": True}

        url = self.base_url + path
        if simulate_fail:
            url += ("&" if "?" in url else "?") + f"simulate_fail={simulate_fail}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        max_att = int(self.policy["max_attempts"])
        base = float(self.policy["base_delay_sec"])
        factor = float(self.policy["backoff_factor"])

        last_err = ""
        for attempt in range(1, max_att + 1):
            req = urllib.request.Request(
                url, data=data, method=method,
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    res["attempts"] = attempt
                    res["ok"] = res.get("ok", True)
                    if self.tracer:
                        self.tracer.log("API_CALL", "MockApiClient", "INFO",
                                        f"{method} {path} 成功(第{attempt}次)", entity_id,
                                        {"status": 200, "attempts": attempt})
                    if body is not None:
                        self._idem_cache[idem_key] = res
                    return res
            except urllib.error.HTTPError as e:
                last_err = f"HTTP_{e.code}"
                if e.code < 500:
                    if self.tracer:
                        self.tracer.log("API_CALL", "MockApiClient", "ERROR",
                                        f"{method} {path} 客户端错误不重试({last_err})", entity_id)
                    return {"ok": False, "status": e.code, "attempts": attempt,
                            "error": last_err, "needs_manual_confirm": True, "entity_id": entity_id}
            except Exception as e:
                last_err = type(e).__name__ + ":" + str(e)[:80]

            if attempt < max_att:
                delay = base * (factor ** (attempt - 1))
                if self.tracer:
                    self.tracer.log("API_CALL", "MockApiClient", "WARN",
                                    f"{method} {path} 失败({last_err})，{delay}s后退避重试 {attempt+1}/{max_att}",
                                    entity_id, {"attempt": attempt, "delay_sec": delay})
                self.sleep_fn(delay)

        if self.tracer:
            self.tracer.log("API_CALL", "MockApiClient", "ERROR",
                            f"{method} {path} 重试耗尽，进入死信/人工确认", entity_id,
                            {"attempts": max_att, "last_error": last_err})
        return {"ok": False, "status": 503, "attempts": max_att, "error": last_err,
                "dead_letter": True, "needs_manual_confirm": True, "entity_id": entity_id}
