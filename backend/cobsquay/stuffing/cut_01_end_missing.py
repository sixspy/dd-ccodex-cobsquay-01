"""刀1 · END 字节缺失禁出正式吊次（cobsquay-01 主链路）。

- 既有十五刀契约：``{"probe": True}`` 且不带帧时仍返回 pending（tests/test_cuts_pending.py）。
- 真实探测（带 frame_hex 或 sample_id，或缺省复现 QY-END-MISS-01）走 QyGateService
  统一裁决：缺 END 必落拒帧廊（按当班口径 A/B），正式册零增，三读口同源。
"""

from __future__ import annotations

from typing import Any

from cobsquay.stuffing.cut_base import pending_response

CUT_ID = 1
TITLE = "END缺失"
CANONICAL_SAMPLE = "QY-END-MISS-01"


def handle(payload: dict | None = None) -> dict[str, Any]:
    payload = payload or {}
    has_frame = bool(payload.get("frame_hex"))
    has_sample = bool(payload.get("sample_id"))

    # 空探针契约：注册表参数化测试以 {"probe": True} 调用，保持 pending 空桩语义。
    if payload.get("probe") is True and not has_frame and not has_sample:
        return pending_response(CUT_ID, TITLE, "帧首尾 END 未齐时仅返回 pending，不写正式吊次册")

    from cobsquay.qy01.gate import QyGateService

    svc = QyGateService()
    try:
        if has_sample:
            result = svc.ingest_sample(str(payload["sample_id"]), source="cut_01_probe")
        elif has_frame:
            result = svc.ingest_frame(
                frame_hex=str(payload["frame_hex"]),
                sample_id=payload.get("sample_id"),
                source="cut_01_probe",
            )
        else:
            # 刀1 按钮无参数点击：直接复现指定样本 QY-END-MISS-01。
            result = svc.ingest_sample(CANONICAL_SAMPLE, source="cut_01_canonical")
    except KeyError as exc:
        return {"status": "error", "cut_id": CUT_ID, "detail": f"unknown_sample:{exc}"}

    return {
        "status": "rejected" if not result["accepted"] else "admitted",
        "cut_id": CUT_ID,
        "title": TITLE,
        "writes_formal": False,
        "formal_created": result.get("formal_created", False),
        "reason_code": result["reason_code"],
        "sealed": result["sealed"],
        "refuse_id": result.get("refuse_id"),
        "policy": result.get("policy"),
        "gate_ms": result.get("gate_ms"),
        "ports_consistent": result.get("ports", {}).get("consistent"),
        "detail": result["reason_text"],
        "result": result,
    }
