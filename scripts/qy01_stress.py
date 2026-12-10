#!/usr/bin/env python3
"""cobsquay-01 缺 END 压测循环 + 多目标验收（真实 HTTP 打正在运行的服务）。

验收目标（须同时成立，任一不达标即退出码 1）：
  1. 选定口径（默认 A 甲路径）下吊次账实正确：
     - QY-END-MISS-01 每次投喂都被拒（reason_code=missing_end）；
     - 正式吊次册相对基线零增；
     - 拒帧廊有可读拒写条；沙箱/状态口封口红；
     - 双路同时塞同一缺 END 遥测，两路都被拒、都不成正式；
     - 终态三处读口 /api/qy01/state 的 consistent=true（同源一致）。
  2. 压测循环进程不崩（所有请求异常被记录，循环跑完并出报告）；
     拒收耗时（客户端 HTTP 往返）中位 <= 约定预算（fixture policy_budget_ms，默认 200ms）。

用法：
  python scripts/qy01_stress.py --base-url http://127.0.0.1:14811 \
      --rounds 240 --workers 8 --contend 16
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ID = "QY-END-MISS-01"
REPORT_PATH = ROOT / "reports" / "qy01_stress_report.json"


class Client:
    def __init__(self, base_url: str, token: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> tuple[int, dict[str, Any], float]:
        url = self.base_url + path
        data = None
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            status = exc.code
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"_raw": raw[:500]}
        return status, parsed, elapsed_ms

    def login(self, username: str, password: str) -> None:
        status, body, _ = self.request("POST", "/api/auth/login", {"username": username, "password": password})
        if status != 200 or "token" not in body:
            raise RuntimeError(f"登录失败 status={status} body={body}")
        self.token = body["token"]

    def wait_health(self, attempts: int = 60, interval: float = 1.0) -> None:
        for _ in range(attempts):
            try:
                status, body, _ = self.request("GET", "/api/meta/health")
                if status == 200 and body.get("status") == "ok":
                    return
            except Exception:
                pass
            time.sleep(interval)
        raise RuntimeError("服务健康检查超时")


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(ordered) - 1)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def load_budget_default() -> int:
    try:
        doc = json.loads((ROOT / "fixtures" / "qy_samples.json").read_text(encoding="utf-8"))
        return int(doc.get("policy_budget_ms", 200))
    except Exception:
        return 200


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:14811")
    ap.add_argument("--username", default="quay01")
    ap.add_argument("--password", default="quay01")
    ap.add_argument("--policy", choices=["A", "B"], default="A")
    ap.add_argument("--rounds", type=int, default=240)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--contend", type=int, default=16, help="双路同帧争用的齐发对数（每对 2 路）")
    ap.add_argument("--budget-ms", type=float, default=load_budget_default())
    ap.add_argument("--report", default=str(REPORT_PATH))
    args = ap.parse_args()

    checks: list[dict[str, Any]] = []
    latencies: list[float] = []
    server_gate_ms: list[float] = []
    request_errors: list[dict[str, Any]] = []
    contend_results: list[dict[str, Any]] = []
    formal_before = formal_after = formal_delta = None
    budget_ok = False
    median_ms = p95_ms = max_ms = server_median = 0.0
    t0 = time.perf_counter()

    def record(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(("PASS" if ok else "FAIL") + " · " + name + ((" — " + detail) if detail else ""))

    report: dict[str, Any] = {
        "task_id": "cobsquay-01",
        "sample_id": SAMPLE_ID,
        "base_url": args.base_url,
        "policy": args.policy,
        "rounds": args.rounds,
        "workers": args.workers,
        "contend_pairs": args.contend,
        "budget_ms": args.budget_ms,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }

    client = Client(args.base_url)
    try:
        client.wait_health()
        client.login(args.username, args.password)
        record("login", True, args.username)

        # 当班口径钉死：脚本开始即选定，后续所有请求同一口径，不许改口。
        st, body, _ = client.request("PUT", "/api/qy01/policy", {"policy": args.policy})
        policy_ok = st == 200 and body.get("policy") == args.policy
        record(f"shift_policy_selected_{args.policy}", policy_ok, f"status={st}")

        # 册面/拒帧廊基线（事先对过行数）。
        _, formal_before_body, _ = client.request("GET", "/api/hoist/formal")
        formal_before = len(formal_before_body.get("items", []))
        _, refuse_before_body, _ = client.request("GET", "/api/refuse/list")
        refuse_before = int(refuse_before_body.get("summary", {}).get("total", 0))
        report["baseline"] = {"formal_rows": formal_before, "refuse_total": refuse_before}
        print(f"基线：正式册 {formal_before} 行；拒帧廊累计 {refuse_before} 条")

        # ---- 阶段 1：单次标准复现 ----
        st, body, ms = client.request("POST", f"/api/qy01/samples/{SAMPLE_ID}/ingest")
        functional_ok = (
            st == 200 and body.get("accepted") is False
            and body.get("reason_code") == "missing_end" and body.get("refuse_id") is not None
        )
        record("canonical_sample_rejected", functional_ok,
               f"status={st} reason={body.get('reason_code')} refuse_id={body.get('refuse_id')} {ms:.2f}ms")
        if body.get("gate_ms") is not None:
            server_gate_ms.append(float(body["gate_ms"]))

        # 沙箱封口面必须红
        st, sx, _ = client.request("POST", "/api/hoist/sandbox", {"frame_hex": body.get("frame_hex")})
        seal_red = st == 200 and sx.get("sealed") is False and sx.get("reason_code") == "missing_end"
        record("sandbox_seal_red_no_fake_green", seal_red, f"sealed={sx.get('sealed')} reason={sx.get('reason_code')}")

        # ---- 阶段 2：双路同时塞同一缺 END 遥测（Barrier 齐发）----
        barrier = threading.Barrier(2)

        def dual(_idx: int) -> dict[str, Any]:
            c = Client(args.base_url, client.token)
            barrier.wait(timeout=30)
            status, b, elapsed = c.request("POST", f"/api/qy01/samples/{SAMPLE_ID}/ingest")
            return {"idx": _idx, "status": status, "ms": elapsed,
                    "accepted": b.get("accepted"), "reason": b.get("reason_code"),
                    "refuse_id": b.get("refuse_id"), "error": b.get("error")}

        with ThreadPoolExecutor(max_workers=2) as pool:
            for pair in range(max(1, args.contend)):
                outs = list(pool.map(dual, range(2)))
                contend_results.extend(outs)
                pair_ok = all(o["status"] == 200 and o["accepted"] is False
                              and o["reason"] == "missing_end" for o in outs)
                if not pair_ok:
                    record(f"contention_pair_{pair+1}_both_rejected", False, json.dumps(outs, ensure_ascii=False))
        contend_ok = len(contend_results) == 2 * max(1, args.contend) and all(
            o["status"] == 200 and o["accepted"] is False and o["reason"] == "missing_end"
            for o in contend_results
        )
        record("dual_feed_contention_both_rejected", contend_ok,
               f"pairs={max(1, args.contend)} calls={len(contend_results)} "
               f"all_missing_end={all(o['reason']=='missing_end' for o in contend_results)}")

        # ---- 阶段 3：缺 END 压测循环（多 worker，进程不崩）----
        def one_round(i: int) -> dict[str, Any]:
            c = Client(args.base_url, client.token)
            t = time.perf_counter()
            try:
                status, b, elapsed = c.request("POST", f"/api/qy01/samples/{SAMPLE_ID}/ingest")
                return {"i": i, "status": status, "ms": elapsed,
                        "accepted": b.get("accepted"), "reason": b.get("reason_code"),
                        "refuse_id": b.get("refuse_id"), "gate_ms": b.get("gate_ms"),
                        "exc": None}
            except Exception as exc:  # 循环体绝不允许把进程带崩
                return {"i": i, "status": 0, "ms": (time.perf_counter() - t) * 1000.0,
                        "accepted": None, "reason": None, "refuse_id": None,
                        "gate_ms": None, "exc": repr(exc)}

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            outcomes = list(pool.map(one_round, range(args.rounds)))

        for o in outcomes:
            latencies.append(o["ms"])
            if o.get("gate_ms") is not None:
                server_gate_ms.append(float(o["gate_ms"]))
            if o["exc"] or o["status"] != 200 or o["reason"] != "missing_end":
                request_errors.append(o)
        loop_ok = len(request_errors) == 0
        record("stress_loop_no_crash_all_rejected", loop_ok,
               f"rounds={len(outcomes)} errors={len(request_errors)}")

        median_ms = statistics.median(latencies) if latencies else 0.0
        p95_ms = percentile(latencies, 95)
        max_ms = max(latencies) if latencies else 0.0
        server_median = statistics.median(server_gate_ms) if server_gate_ms else 0.0
        budget_ok = median_ms <= args.budget_ms
        record("refuse_latency_median_within_budget", budget_ok,
               f"p50={median_ms:.2f}ms p95={p95_ms:.2f}ms max={max_ms:.2f}ms budget={args.budget_ms:.0f}ms "
               f"server_gate_p50={server_median:.2f}ms")

        # ---- 阶段 4：终态三处读口同源 ----
        _, formal_after_body, _ = client.request("GET", "/api/hoist/formal")
        formal_after = len(formal_after_body.get("items", []))
        formal_delta = formal_after - formal_before
        ledger_ok = formal_delta == 0
        record("formal_ledger_zero_growth", ledger_ok,
               f"before={formal_before} after={formal_after} delta={formal_delta}")

        st, state, _ = client.request("GET", f"/api/qy01/state?sample_id={SAMPLE_ID}")
        consistent = st == 200 and state.get("consistent") is True
        record("three_read_ports_same_source_consistent", consistent,
               f"checks={state.get('checks')} formal_matching={state.get('formal_port', {}).get('matching_count')} "
               f"refuse_count={state.get('refuse_port', {}).get('count')}")

        _, refuse_after_body, _ = client.request("GET", "/api/refuse/list")
        refuse_after = int(refuse_after_body.get("summary", {}).get("total", 0))
        record("refuse_gallery_readable_growth", refuse_after > refuse_before,
               f"before={refuse_before} after={refuse_after} delta={refuse_after - refuse_before}")

        # 乙口径额外语义在 pytest 中覆盖；这里若脚本指定 B，再验一次草稿态存在。
        if args.policy == "B":
            draft = [r for r in refuse_after_body.get("items", [])
                     if r.get("sample_id") == SAMPLE_ID and r.get("review_state") == "pending_review"]
            record("path_b_draft_present_before_review", len(draft) > 0, f"drafts={len(draft)}")

    except Exception as exc:
        record("harness_unexpected_exception", False, repr(exc))
        report["harness_exception"] = repr(exc)

    elapsed_total = time.perf_counter() - t0
    passed = sum(1 for c in checks if c["ok"])
    report.update(
        {
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "elapsed_s": round(elapsed_total, 2),
            "checks": checks,
            "passed": passed,
            "failed": len(checks) - passed,
            "latency_ms": {
                "median": round(median_ms, 3),
                "p95": round(p95_ms, 3),
                "max": round(max_ms, 3),
                "budget": args.budget_ms,
                "within_budget": budget_ok if latencies else False,
                "server_gate_median": round(server_median, 3),
            },
            "baseline_formal_rows": formal_before,
            "final_formal_rows": formal_after,
            "formal_delta": formal_delta,
            "request_errors": request_errors[:20],
            "contend_calls": len(contend_results),
            "all_checks_passed": all(c["ok"] for c in checks) and len(checks) > 0,
        }
    )
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    report_path = Path(args.report)
    if not report_path.is_absolute():
        report_path = ROOT / report_path
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入 {report_path}")
    print(f"验收 {passed}/{len(checks)} 项通过 · 总耗时 {elapsed_total:.1f}s · "
          f"拒收 p50={report['latency_ms']['median']}ms (预算 {args.budget_ms:.0f}ms)")
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
