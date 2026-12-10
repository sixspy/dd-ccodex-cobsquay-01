"""拒帧廊：记录与展示不可升册帧。"""

from __future__ import annotations

from typing import Any

from cobsquay import db
from cobsquay.stuffing.slip import slip_decode


class RefuseService:
    def list_entries(self, limit: int = 100) -> list[dict[str, Any]]:
        with db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, source, frame_hex, reason_code, reason_text, created_at,
                       kind, review_state, fingerprint, sample_id, feed_id
                FROM refuse_frames ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["display_status"] = self._display_status(item["reason_code"])
            item["review_label"] = self._review_label(item.get("review_state"), item.get("kind"))
            out.append(item)
        return out

    def _display_status(self, code: str) -> str:
        mapping = {
            "decode_fail": "拒收",
            "missing_end": "缺END",
            "missing_leading_end": "缺起始END",
            "missing_trailing_end": "缺结束END",
            "esc_truncated": "ESC半截",
            "esc_bad_follow": "ESC非法",
            "empty_frame": "空帧",
            "tail_garbage": "尾垃圾",
            "bad_hex": "十六进制非法",
        }
        return mapping.get(code, "拒收")

    @staticmethod
    def _review_label(review_state: str | None, kind: str | None) -> str:
        labels = {
            "auto_rejected": "即时拒收",
            "pending_review": "廊内草稿·待核对",
            "reviewed_rejected": "核对维持拒收",
            "promote_blocked": "升册被硬阻",
        }
        if review_state in labels:
            return labels[review_state]
        return "草稿" if kind == "draft" else "拒收"

    def ingest_probe(self, frame_hex: str, source: str = "manual") -> dict[str, Any]:
        """旧入口保留：委托统一裁决闸门，保证所有入口同一口径。"""
        from cobsquay.qy01.gate import QyGateService

        return QyGateService().ingest_frame(frame_hex=frame_hex, source=f"refuse:{source}")

    def _store(self, source: str, frame_hex: str, code: str, text: str) -> dict[str, Any]:
        with db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO refuse_frames (source, frame_hex, reason_code, reason_text)
                VALUES (?, ?, ?, ?)
                """,
                (source, frame_hex, code, text),
            )
            rid = cur.lastrowid
        return {"ok": True, "refuse_id": rid, "reason_code": code, "reason_text": text}

    def summary(self) -> dict[str, Any]:
        with db.transaction() as conn:
            total = conn.execute("SELECT COUNT(*) FROM refuse_frames").fetchone()[0]
            by_code = conn.execute(
                """
                SELECT reason_code, COUNT(*) AS c FROM refuse_frames
                GROUP BY reason_code ORDER BY c DESC
                """
            ).fetchall()
        return {"total": total, "by_code": [dict(r) for r in by_code]}