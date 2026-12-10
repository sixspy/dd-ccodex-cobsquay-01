"""cobsquay-01 验收：END 缺失禁出正式吊次。

覆盖任务卡全部硬性不变量：
- QY-END-MISS-01（甲一泊位 / HOIST-ALPHA）帧内 END 缺失被权威裁决为 unsealed/missing_end；
- 甲路径（默认）：缺 END 一到正式册零增、拒帧廊可读拒写条、沙箱封口灯不为绿；
- 乙路径：先落廊内草稿，核对前册面零增，核对后升册被硬阻、核对拒收后仍零增；
- 双路/多路同帧争用：全部被拒，绝无第二条正式吊次；
- 三处读口（沙箱封口面 / 正式册面 / 拒帧廊面）同源快照 consistent=True；
- 拒收耗时中位压在约定预算（200ms）内，循环不抛异常。
"""

from __future__ import annotations

import statistics
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from cobsquay import db
from cobsquay.app import create_app
from cobsquay.cut_registry import run_cut
from cobsquay.qy01.samples import BUDGET_MS_DEFAULT, get_sample
from cobsquay.qy01.gate import QyGateService
from cobsquay.qy01.verdict import classify_frame

SAMPLE_ID = "QY-END-MISS-01"


@pytest.fixture()
def client():
    c = TestClient(create_app())
    res = c.post("/api/auth/login", json={"username": "quay01", "password": "quay01"})
    assert res.status_code == 200
    token = res.json()["token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return c


def _formal_count(c: TestClient) -> int:
    return len(c.get("/api/hoist/formal").json()["items"])


def _refuse_items(c: TestClient, sample_id: str = SAMPLE_ID) -> list[dict]:
    items = c.get("/api/refuse/list").json()["items"]
    return [r for r in items if r.get("sample_id") == sample_id]


# ---------- 样本与裁决器 ----------

def test_canonical_sample_is_end_missing_and_closed_companion_ok():
    miss = get_sample(SAMPLE_ID)
    assert miss is not None
    assert miss["berth_id"] == 1 and miss["berth_code"] == "B-A1"
    assert miss["hoist_label"] == "HOIST-ALPHA"
    v = classify_frame(miss["frame_hex"])
    assert v.sealed is False
    assert v.reason_code == "missing_end"
    assert v.end_state == "missing_trailing_end"
    assert v.has_leading_end is True and v.has_trailing_end is False
    assert v.end_markers == 1  # 全帧只剩起始 END

    closed = classify_frame(miss["closed_frame_hex"])
    assert closed.sealed is True
    assert closed.reason_code == "ok"
    assert closed.payload_hex == miss["payload_hex"]

    ok = get_sample("QY-END-OK-01")
    assert classify_frame(ok["frame_hex"]).sealed is True


def test_verdict_bad_hex_does_not_raise():
    v = classify_frame("zzzz")
    assert v.sealed is False and v.reason_code == "bad_hex"


# ---------- 口径 ----------

def test_policy_default_is_a_and_can_switch(client: TestClient):
    p = client.get("/api/qy01/policy").json()
    assert p["policy"] == "A"  # 当班选定口径：甲路径（默认且全链路一致）
    r = client.put("/api/qy01/policy", json={"policy": "B"})
    assert r.status_code == 200 and r.json()["policy"] == "B"
    assert client.get("/api/qy01/policy").json()["policy"] == "B"
    bad = client.put("/api/qy01/policy", json={"policy": "C"})
    assert bad.status_code == 422


def test_qy01_endpoints_require_auth():
    c = TestClient(create_app())
    assert c.get("/api/qy01/state").status_code == 401
    assert c.post(f"/api/qy01/samples/{SAMPLE_ID}/ingest").status_code == 401


# ---------- 甲路径主验收 ----------

def test_path_a_missing_end_zero_formal_and_refuse_readable(client: TestClient):
    baseline = _formal_count(client)
    assert baseline == 0  # 种子不含正式吊次；册面基线事先对过

    r = client.post(f"/api/qy01/samples/{SAMPLE_ID}/ingest")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] is False
    assert body["verdict"] == "reject"
    assert body["reason_code"] == "missing_end"
    assert body["sealed"] is False
    assert body["policy"] == "A"
    assert body["formal_created"] is False
    refuse_id = body["refuse_id"]
    assert isinstance(refuse_id, int)

    # 失败现象甲：册面不得新挂正式吊次（基线为 0，且同源快照精确到本样本帧）
    assert _formal_count(client) == baseline

    # 拒帧廊：拒写条可读，原因归一为缺 END
    rows = _refuse_items(client)
    assert len(rows) >= 1
    match = [r for r in rows if r["id"] == refuse_id]
    assert len(match) == 1
    assert match[0]["reason_code"] == "missing_end"
    assert match[0]["display_status"] == "缺END"
    assert match[0]["kind"] == "rejection"
    assert match[0]["review_state"] == "auto_rejected"

    # 失败现象乙（封口假绿）：沙箱对同一帧必须亮红
    sx = client.post("/api/hoist/sandbox", json={"frame_hex": body["frame_hex"]}).json()
    assert sx["decode_ok"] is False
    assert sx["sealed"] is False
    assert sx["seal_state"] == "unsealed"
    assert sx["reason_code"] == "missing_end"

    # 三处读口同源一致
    st = client.get(f"/api/qy01/state?sample_id={SAMPLE_ID}").json()
    assert st["consistent"] is True
    assert st["checks"]["seal_port_not_fake_green"] is True
    assert st["checks"]["formal_port_zero_for_sample"] is True
    assert st["checks"]["refuse_port_readable"] is True
    assert st["formal_port"]["matching_count"] == 0
    assert st["refuse_port"]["count"] >= 1
    assert st["seal_port"]["fingerprint"] == body["fingerprint"]


def test_formal_commit_gate_hard_blocks_missing_end_feed(client: TestClient):
    body = client.post(f"/api/qy01/samples/{SAMPLE_ID}/ingest").json()
    before = _formal_count(client)
    r = client.post("/api/hoist/formal", json={"feed_id": body["feed_id"], "frame_version_id": 1})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False
    assert data["error"] == "frame_end_gate_blocked"
    assert data["reason_code"] == "missing_end"
    assert data["refused"] is True
    assert _formal_count(client) == before


def test_good_frame_can_commit_but_duplicate_commit_is_idempotent(client: TestClient):
    body = client.post("/api/qy01/samples/QY-END-OK-01/ingest").json()
    assert body["accepted"] is True
    r1 = client.post("/api/hoist/formal", json={"feed_id": body["feed_id"], "frame_version_id": 1}).json()
    assert r1["ok"] is True
    r2 = client.post("/api/hoist/formal", json={"feed_id": body["feed_id"], "frame_version_id": 1}).json()
    assert r2["ok"] is False and r2["error"] == "already_committed"
    rows = client.get("/api/hoist/formal").json()["items"]
    assert sum(1 for row in rows if row["payload_hex"] == get_sample("QY-END-OK-01")["payload_hex"]) == 1


# ---------- 刀1 注册表契约 ----------

def test_cut1_pending_contract_and_canonical_probe():
    # 既有十五刀空桩契约：{"probe": True} 直调必须 pending 且不写正式
    res = run_cut(1, {"probe": True})
    assert res["status"] == "pending"
    assert res["writes_formal"] is False

    # 带样本的真实刀1探测走闸门
    res2 = run_cut(1, {"sample_id": SAMPLE_ID})
    assert res2["status"] == "rejected"
    assert res2["writes_formal"] is False
    assert res2["reason_code"] == "missing_end"
    assert res2["ports_consistent"] is True


def test_cut1_api_empty_body_reproduces_canonical_sample(client: TestClient):
    r = client.post("/api/cuts/1/probe", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "rejected"
    assert body["reason_code"] == "missing_end"
    assert body["writes_formal"] is False
    assert _formal_count(client) == 0


# ---------- 乙路径 ----------

def test_path_b_draft_then_review_never_promotes(client: TestClient):
    client.put("/api/qy01/policy", json={"policy": "B"})
    before = _formal_count(client)

    body = client.post(f"/api/qy01/samples/{SAMPLE_ID}/ingest").json()
    rid = body["refuse_id"]
    assert body["policy"] == "B"

    # 核对前：只许落拒帧廊草稿，册面零增
    rows = _refuse_items(client)
    mine = [r for r in rows if r["id"] == rid][0]
    assert mine["kind"] == "draft"
    assert mine["review_state"] == "pending_review"
    assert mine["review_label"] == "廊内草稿·待核对"
    assert _formal_count(client) == before

    # 核对时尝试升册：必须被硬阻（409），册面仍零增
    blocked = client.post(f"/api/refuse/{rid}/review", json={"decision": "promote"})
    assert blocked.status_code == 409
    assert blocked.json()["error"] == "end_missing_cannot_promote"
    assert _formal_count(client) == before

    # 值班核对结论为拒收：草稿转核对维持拒收，缺 END 帧仍不得升册
    reviewed = client.post(
        f"/api/refuse/{rid}/review",
        json={"decision": "reject", "note": "值班核对 QY-END-MISS-01：END 缺失，维持拒收"},
    )
    assert reviewed.status_code == 200 and reviewed.json()["ok"] is True
    rows = _refuse_items(client)
    mine = [r for r in rows if r["id"] == rid][0]
    assert mine["review_state"] == "reviewed_rejected"
    assert _formal_count(client) == before

    st = client.get(f"/api/qy01/state?sample_id={SAMPLE_ID}").json()
    assert st["consistent"] is True
    assert st["formal_port"]["matching_count"] == 0


def test_review_unknown_refuse_404(client: TestClient):
    r = client.post("/api/refuse/999999/review", json={"decision": "reject"})
    assert r.status_code == 404


# ---------- 争用：双路/多路同塞同一缺 END 遥测 ----------

def test_concurrent_dual_feed_same_sample_both_rejected_no_formal():
    svc = QyGateService()
    barrier = threading.Barrier(2)

    def feed(_idx: int) -> dict:
        barrier.wait(timeout=10)
        return svc.ingest_sample(SAMPLE_ID, source="contention-dual", actor="race")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(feed, range(2)))

    for res in results:
        assert res["accepted"] is False
        assert res["reason_code"] == "missing_end"
        assert res["formal_created"] is False
        assert res["ports"]["consistent"] is True

    with db.transaction() as conn:
        formal_for_sample = conn.execute(
            """
            SELECT COUNT(*) AS c FROM formal_hoist_entries f
            JOIN telemetry_feeds t ON t.id = f.feed_id
            WHERE f.hoist_label = 'HOIST-ALPHA' AND t.stuffed_hex = ?
            """,
            (get_sample(SAMPLE_ID)["frame_hex"],),
        ).fetchone()["c"]
    assert formal_for_sample == 0


def test_concurrent_burst_loop_no_crash_and_zero_formal():
    svc = QyGateService()

    def one(i: int) -> tuple[bool, str]:
        try:
            res = svc.ingest_sample(SAMPLE_ID, source=f"burst-{i % 4}", actor="stress")
            return res["accepted"], res["reason_code"]
        except Exception as exc:  # 压测循环内任何异常都要显式暴露
            pytest.fail(f"concurrent ingest crashed: {exc!r}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(one, range(32)))
    assert all(acc is False and code == "missing_end" for acc, code in outcomes)

    st = svc.three_port_state(sample_id=SAMPLE_ID)
    assert st["consistent"] is True
    assert st["formal_port"]["matching_count"] == 0
    assert st["refuse_port"]["count"] >= 32


# ---------- 性能预算（进程内拒收耗时中位） ----------

def test_refuse_latency_median_within_budget():
    svc = QyGateService()
    latencies: list[float] = []
    for _ in range(60):
        res = svc.ingest_sample(SAMPLE_ID, source="latency-probe", actor="perf")
        latencies.append(float(res["gate_ms"]))
    median = statistics.median(latencies)
    # 约定预算 200ms（scripts/qy01_stress.py 对真实 HTTP 往返另测）
    assert median <= BUDGET_MS_DEFAULT, f"median gate {median:.2f}ms > budget {BUDGET_MS_DEFAULT}ms"
    assert max(latencies) < BUDGET_MS_DEFAULT * 5
