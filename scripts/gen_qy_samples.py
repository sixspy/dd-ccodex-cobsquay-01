#!/usr/bin/env python3
"""生成 cobsquay-01 验收样本夹具 fixtures/qy_samples.json。

样本 QY-END-MISS-01：甲一泊位(B-A1, id=1) 吊具 HOIST-ALPHA 的遥测帧，
SLIP 闭合 END(0xC0) 缺失（摘掉整帧最后一个 END 字节），全帧仅余起始 END。
样本 QY-END-OK-01：同泊位同吊具的完整对照帧。

用法（仓库根目录）：
    PYTHONPATH=backend .venv/bin/python scripts/gen_qy_samples.py
"""

from __future__ import annotations

import json
from pathlib import Path

from cobsquay.stuffing.cobs import wrap_telemetry_cobs_slip
from cobsquay.stuffing.slip import END_BYTE

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures" / "qy_samples.json"

MISS_PAYLOAD = "QY-END-MISS-01|HOIST-ALPHA|甲一泊位|END未收束"
OK_PAYLOAD = "QY-END-OK-01|HOIST-ALPHA|甲一泊位|END收束完整"


def build_sample(
    sample_id: str,
    kind: str,
    payload_text: str,
    *,
    drop_trailing_end: bool,
    note: str,
    expected: dict,
) -> dict:
    payload = payload_text.encode("utf-8")
    closed = wrap_telemetry_cobs_slip(payload)
    frame = closed[:-1] if drop_trailing_end else closed
    assert frame.count(END_BYTE) == (1 if drop_trailing_end else 2)
    return {
        "sample_id": sample_id,
        "kind": kind,
        "berth_id": 1,
        "berth_code": "B-A1",
        "berth_name": "甲一泊位",
        "hoist_label": "HOIST-ALPHA",
        "payload_text": payload_text,
        "payload_hex": payload.hex(),
        "frame_hex": frame.hex(),
        "closed_frame_hex": closed.hex(),
        "missing": "trailing_end" if drop_trailing_end else None,
        "note": note,
        "expected": expected,
    }


def main() -> int:
    doc = {
        "task_id": "cobsquay-01",
        "main_link": "END缺失禁出正式吊次",
        "default_policy": "A",
        "policy_budget_ms": 200,
        "samples": [
            build_sample(
                "QY-END-MISS-01",
                "end_missing",
                MISS_PAYLOAD,
                drop_trailing_end=True,
                note=(
                    "甲一泊位 HOIST-ALPHA 吊具遥测，SLIP 闭合 END(0xC0) 缺失："
                    "全帧仅余起始 END，尾部收束字节被截断（吊索回摆中吐到投喂口）。"
                ),
                expected={
                    "end_complete": False,
                    "end_state": "missing_trailing_end",
                    "slip_error": "missing_trailing_end",
                    "sealed": False,
                    "reason_code": "missing_end",
                    "formal_added": 0,
                    "refuse_readable": True,
                },
            ),
            build_sample(
                "QY-END-OK-01",
                "closed_ok",
                OK_PAYLOAD,
                drop_trailing_end=False,
                note="同泊位同吊具的正常对照帧：首尾 END 齐备，SLIP+COBS 往返可解。",
                expected={
                    "end_complete": True,
                    "end_state": "complete",
                    "slip_error": None,
                    "sealed": True,
                    "reason_code": "ok",
                    "formal_added": 0,
                    "refuse_readable": False,
                },
            ),
        ],
    }
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")
    for s in doc["samples"]:
        print(s["sample_id"], s["frame_hex"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
