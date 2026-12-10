"""帧裁决器：所有读口（沙箱封口灯 / 正式册闸门 / 拒帧廊）共用的唯一判定。

判定顺序：十六进制合法性 → END 收束边界 → SLIP 转义完整性 → COBS 码域。
任何一步失败都给出稳定 reason_code；END 收束缺失统一归一为 ``missing_end``，
细节放在 end_state / slip_error，保证三处读口说同一种话。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, asdict
from typing import Any

from cobsquay.stuffing.cobs import cobs_decode
from cobsquay.stuffing.slip import END_BYTE, slip_decode


REASON_TEXT: dict[str, str] = {
    "ok": "END 收束齐备，SLIP/COBS 解码通过，封口有效",
    "bad_hex": "帧十六进制非法，无法解析",
    "empty_frame": "空帧（无有效载荷），不计吊次",
    "missing_end": "缺少 END(0xC0) 收束字节，帧未闭合，禁出正式吊次",
    "missing_leading_end": "缺少起始 END(0xC0) 帧界",
    "missing_trailing_end": "缺少结束 END(0xC0) 收束字节，帧尾未闭合",
    "esc_truncated": "ESC(0xDB) 半截，转义序列被截断",
    "esc_bad_follow": "ESC 后继字节非法，转义序列损坏",
    "cobs_empty": "COBS 内层为空记录",
    "cobs_code_oob": "COBS 码点越界",
    "cobs_truncated": "COBS 记录被截断",
}


@dataclass(frozen=True)
class FrameVerdict:
    frame_hex: str
    fingerprint: str
    length: int
    end_markers: int
    has_leading_end: bool
    has_trailing_end: bool
    end_complete: bool
    end_state: str
    sealed: bool
    reason_code: str
    reason_text: str
    slip_error: str | None
    cobs_error: str | None
    payload_hex: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_hex(frame_hex: str | bytes | bytearray) -> tuple[bytes | None, str | None]:
    if isinstance(frame_hex, (bytes, bytearray)):
        return bytes(frame_hex), None
    text = str(frame_hex).replace(" ", "").replace("\n", "").replace("\r", "").strip()
    if not text:
        return b"", None
    try:
        return bytes.fromhex(text), None
    except ValueError:
        return None, "bad_hex"


def classify_frame(frame_hex: str | bytes | bytearray) -> FrameVerdict:
    """对任意线上帧做权威判定；不抛异常，失败全部编码进 verdict。"""
    raw, hex_err = normalize_hex(frame_hex)
    if hex_err is not None or raw is None:
        text = frame_hex if isinstance(frame_hex, str) else ""
        return FrameVerdict(
            frame_hex=str(text).replace(" ", ""),
            fingerprint=hashlib.sha256(str(frame_hex).encode("utf-8", "replace")).hexdigest(),
            length=0,
            end_markers=0,
            has_leading_end=False,
            has_trailing_end=False,
            end_complete=False,
            end_state="invalid_hex",
            sealed=False,
            reason_code="bad_hex",
            reason_text=REASON_TEXT["bad_hex"],
            slip_error="bad_hex",
            cobs_error=None,
            payload_hex="",
        )

    frame = raw
    norm_hex = frame.hex()
    fingerprint = hashlib.sha256(frame).hexdigest()
    end_markers = frame.count(END_BYTE)
    has_leading = bool(frame) and frame[0] == END_BYTE
    has_trailing = bool(frame) and frame[-1] == END_BYTE

    if not frame:
        end_state = "empty"
        reason = "empty_frame"
        slip_err = "empty"
        cobs_err = None
        payload_hex = ""
        return _build(
            norm_hex, fingerprint, frame, end_markers, has_leading, has_trailing,
            end_state, False, reason, slip_err, cobs_err, payload_hex,
        )

    if has_leading and has_trailing:
        end_state = "complete"
        end_complete = True
    elif has_leading and not has_trailing:
        end_state = "missing_trailing_end"
        end_complete = False
    elif not has_leading and has_trailing:
        end_state = "missing_leading_end"
        end_complete = False
    else:
        end_state = "missing_both_ends"
        end_complete = False

    inner, slip_err = slip_decode(frame, require_boundaries=True)
    cobs_err: str | None = None
    payload = b""
    if slip_err is None:
        if not inner:
            # 形如 c0c0 的双 END 空帧 / 空 SLIP 内层
            return _build(
                norm_hex, fingerprint, frame, end_markers, has_leading, has_trailing,
                end_state, False, "empty_frame", None, None, "",
            )
        payload, cobs_err = cobs_decode(inner)

    if slip_err is not None:
        if slip_err in ("missing_leading_end", "missing_trailing_end"):
            reason = "missing_end"  # 归一码：三处读口统一显示「缺END」
        elif slip_err == "empty":
            reason = "empty_frame"
        else:
            reason = slip_err
        sealed = False
    elif cobs_err is not None:
        reason = "cobs_empty" if cobs_err == "empty_cobs" else cobs_err
        sealed = False
    else:
        reason = "ok"
        sealed = end_complete  # 边界与解码都通过才算封口绿
        # 理论上 slip 严格边界通过时 end_complete 必为 True，这里双保险。

    return _build(
        norm_hex, fingerprint, frame, end_markers, has_leading, has_trailing,
        end_state, sealed, reason, slip_err, cobs_err, payload.hex(),
    )


def _build(
    norm_hex: str,
    fingerprint: str,
    frame: bytes,
    end_markers: int,
    has_leading: bool,
    has_trailing: bool,
    end_state: str,
    sealed: bool,
    reason: str,
    slip_err: str | None,
    cobs_err: str | None,
    payload_hex: str,
) -> FrameVerdict:
    return FrameVerdict(
        frame_hex=norm_hex,
        fingerprint=fingerprint,
        length=len(frame),
        end_markers=end_markers,
        has_leading_end=has_leading,
        has_trailing_end=has_trailing,
        end_complete=(end_state == "complete"),
        end_state=end_state,
        sealed=sealed,
        reason_code=reason,
        reason_text=REASON_TEXT.get(reason, f"帧检未通过：{reason}"),
        slip_error=slip_err,
        cobs_error=cobs_err,
        payload_hex=payload_hex,
    )
