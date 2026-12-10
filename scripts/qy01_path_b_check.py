#!/usr/bin/env python3
"""cobsquay-01 乙路径（B 口径）真实 HTTP 核对链验收。

启动方式：另起一个实例（不同端口/库）后运行：
    python scripts/qy01_path_b_check.py --base-url http://127.0.0.1:14812

断言：
  1. 切换当班口径 B 并持久化；
  2. QY-END-MISS-01 投喂后只生成拒帧廊草稿（pending_review），正式册零增；
  3. 值班核对「尝试升册」被 409 硬阻，正式册仍零增；
  4. 值班核对「核对拒收」后草稿转 reviewed_rejected，正式册始终零增；
  5. /api/qy01/state 终态 consistent=true。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


class Client:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.token: str | None = None

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict[str, Any]]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8", "replace"))

    def wait_health(self) -> None:
        for _ in range(60):
            try:
                st, body = self.call("GET", "/api/meta/health")
                if st == 200 and body.get("status") == "ok":
                    return
            except Exception:
                pass
            time.sleep(1)
        raise RuntimeError("health timeout")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:14812")
    ap.add_argument("--report", default=str(ROOT / "reports" / "qy01_path_b_report.json"))
    args = ap.parse_args()

    c = Client(args.base_url)
    result: dict[str, Any] = {"path": "B", "base_url": args.base_url, "steps": []}
    failures: list[str] = []

    def step(name: str, ok: bool, detail: str = "") -> None:
        result["steps"].append({"name": name, "ok": ok, "detail": detail})
        print(("PASS" if ok else "FAIL") + " · " + name + ((" — " + detail) if detail else ""))
        if not ok:
            failures.append(name)

    try:
        c.wait_health()
        st, login = c.call("POST", "/api/auth/login", {"username": "quay01", "password": "quay01"})
        c.token = login.get("token")
        step("login", st == 200 and bool(c.token), f"status={st}")

        st, pol = c.call("PUT", "/api/qy01/policy", {"policy": "B"})
        step("policy_B_selected", st == 200 and pol.get("policy") == "B", f"status={st}")

        _, formal0 = c.call("GET", "/api/hoist/formal")
        before = len(formal0.get("items", []))

        st, ing = c.call("POST", "/api/qy01/samples/QY-END-MISS-01/ingest")
        rid = ing.get("refuse_id")
        step("missing_end_ingested_as_reject",
             st == 200 and ing.get("accepted") is False and ing.get("reason_code") == "missing_end" and rid,
             f"status={st} refuse_id={rid}")

        _, lst = c.call("GET", "/api/refuse/list")
        row = next((r for r in lst.get("items", []) if r.get("id") == rid), None)
        step("draft_in_gallery_pending_review",
             bool(row) and row.get("kind") == "draft" and row.get("review_state") == "pending_review",
             f"row={None if not row else {k: row.get(k) for k in ('kind','review_state','sample_id')}}")

        _, formal1 = c.call("GET", "/api/hoist/formal")
        step("formal_zero_before_review", len(formal1.get("items", [])) == before,
             f"before={before} after={len(formal1.get('items', []))}")

        st, blocked = c.call("POST", f"/api/refuse/{rid}/review", {"decision": "promote"})
        step("promote_attempt_hard_blocked_409",
             st == 409 and blocked.get("error") == "end_missing_cannot_promote",
             f"status={st} error={blocked.get('error')}")

        _, formal2 = c.call("GET", "/api/hoist/formal")
        step("formal_still_zero_after_blocked_promote", len(formal2.get("items", [])) == before,
             f"count={len(formal2.get('items', []))}")

        st, reviewed = c.call("POST", f"/api/refuse/{rid}/review",
                              {"decision": "reject", "note": "乙路径值班核对：维持拒收"})
        step("duty_review_confirms_rejection",
             st == 200 and reviewed.get("ok") is True and reviewed.get("review_state") == "reviewed_rejected",
             f"status={st} reviewed={reviewed}")

        _, lst2 = c.call("GET", "/api/refuse/list")
        row2 = next((r for r in lst2.get("items", []) if r.get("id") == rid), None)
        step("gallery_row_reviewed_rejected",
             bool(row2) and row2.get("review_state") == "reviewed_rejected" and row2.get("kind") == "rejection",
             f"review_state={row2 and row2.get('review_state')}")

        _, formal3 = c.call("GET", "/api/hoist/formal")
        step("formal_zero_after_review", len(formal3.get("items", [])) == before,
             f"final_count={len(formal3.get('items', []))}")

        _, state = c.call("GET", "/api/qy01/state?sample_id=QY-END-MISS-01")
        step("three_ports_consistent", state.get("consistent") is True,
             f"checks={state.get('checks')}")

    except Exception as exc:
        step("harness_exception", False, repr(exc))

    result["all_passed"] = not failures
    result["failed"] = failures
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n乙路径验收：{'全部通过' if not failures else '失败项=' + ','.join(failures)}；报告 {report_path}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
