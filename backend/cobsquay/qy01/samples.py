"""QY 验收样本装载：fixtures/qy_samples.json 是 QY-END-MISS-01 的唯一事实源。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures"
QY_SAMPLES_FILE = FIXTURES_DIR / "qy_samples.json"

POLICY_A = "A"  # 甲路径：缺 END 遥测一到，即时写拒写条（拒帧廊可读），正式册零增
POLICY_B = "B"  # 乙路径：缺 END 先落拒帧廊草稿，值班核对后仍不得升正式册
VALID_POLICIES = (POLICY_A, POLICY_B)
DEFAULT_POLICY = POLICY_A

POLICY_META: dict[str, dict[str, str]] = {
    POLICY_A: {
        "code": "A",
        "name": "甲路径 · 缺END即时拒写",
        "rule": "缺END遥测一到即登记拒写条；正式吊次册零增；拒帧廊立即可读。",
        "review_state": "auto_rejected",
        "refuse_kind": "rejection",
    },
    POLICY_B: {
        "code": "B",
        "name": "乙路径 · 廊内草稿待核对",
        "rule": "缺END只许先落拒帧廊草稿；值班核对前正式册零增；核对后禁止升册。",
        "review_state": "pending_review",
        "refuse_kind": "draft",
    },
}

BUDGET_MS_DEFAULT = 200  # 拒收耗时中位约定预算（毫秒），压测脚本与报告共用


@lru_cache(maxsize=1)
def load_qy_doc() -> dict[str, Any]:
    with QY_SAMPLES_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


def list_samples() -> list[dict[str, Any]]:
    return list(load_qy_doc().get("samples", []))


def get_sample(sample_id: str) -> dict[str, Any] | None:
    for row in list_samples():
        if row.get("sample_id") == sample_id:
            return row
    return None


def require_sample(sample_id: str) -> dict[str, Any]:
    sample = get_sample(sample_id)
    if sample is None:
        raise KeyError(sample_id)
    return sample
