"""遥测投喂、沙箱试解、正式吊次册写入。"""

from __future__ import annotations

import sqlite3
from typing import Any

from cobsquay import db
from cobsquay.berth.service import BerthService
from cobsquay.hoist.pipeline import build_stuffed_frame, parse_payload_input, verify_roundtrip
from cobsquay.qy01.verdict import classify_frame
from cobsquay.stuffing.cobs import cobs_decode
from cobsquay.stuffing.slip import slip_decode


class HoistService:
    def feed_telemetry(
        self,
        *,
        berth_id: int,
        hoist_label: str,
        payload_raw: str,
        actor: str,
    ) -> dict[str, Any]:
        payload, perr = parse_payload_input(payload_raw)
        if perr:
            return {"ok": False, "error": perr}
        berth = BerthService().get(berth_id)
        if not berth:
            return {"ok": False, "error": "unknown_berth"}
        built = build_stuffed_frame(payload)
        with db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_feeds
                (berth_id, hoist_label, raw_hex, payload_preview, stuffed_hex, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    berth_id,
                    hoist_label,
                    payload.hex(),
                    built["payload_preview"],
                    built["stuffed_hex"],
                    actor,
                ),
            )
            feed_id = cur.lastrowid
            BerthService(conn).audit(
                "feed",
                f"泊位{berth['code']} 吊具{hoist_label} 投喂 feed={feed_id}",
                actor,
            )
        return {"ok": True, "feed_id": feed_id, **built, "berth": berth}

    def sandbox_decode(self, *, frame_hex: str, feed_id: int | None = None) -> dict[str, Any]:
        rt = verify_roundtrip(frame_hex)
        verdict = classify_frame(frame_hex)
        slip_err = None
        cobs_err = None
        try:
            frame = bytes.fromhex(frame_hex.replace(" ", ""))
            inner, slip_err = slip_decode(frame, require_boundaries=True)
            if slip_err is None and inner:
                _, cobs_err = cobs_decode(inner)
        except ValueError:
            slip_err = "bad_hex"
        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sandbox_runs (feed_id, frame_hex, decode_ok, slip_error, cobs_error, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    feed_id,
                    frame_hex.replace(" ", ""),
                    1 if verdict.sealed else 0,
                    verdict.slip_error or slip_err,
                    verdict.cobs_error or cobs_err,
                    f"sandbox_probe:{verdict.reason_code}",
                ),
            )
        return {
            "decode_ok": bool(verdict.sealed),
            "sealed": bool(verdict.sealed),
            "seal_state": "sealed" if verdict.sealed else "unsealed",
            "end_state": verdict.end_state,
            "reason_code": verdict.reason_code,
            "reason_text": verdict.reason_text,
            "fingerprint": verdict.fingerprint,
            "roundtrip": rt,
            "slip_error": verdict.slip_error or slip_err,
            "cobs_error": verdict.cobs_error or cobs_err,
        }

    def commit_formal(
        self,
        *,
        feed_id: int,
        frame_version_id: int,
        actor: str,
    ) -> dict[str, Any]:
        with db.transaction() as conn:
            feed = conn.execute(
                "SELECT * FROM telemetry_feeds WHERE id = ?", (feed_id,)
            ).fetchone()
            if not feed:
                return {"ok": False, "error": "unknown_feed"}
            ver = conn.execute(
                "SELECT * FROM frame_versions WHERE id = ? AND registered = 1",
                (frame_version_id,),
            ).fetchone()
            if not ver:
                return {"ok": False, "error": "version_unregistered"}
            # 正式册前的最后一道同源闸门：END 收束 + SLIP + COBS 全过才允许升册。
            verdict = classify_frame(feed["stuffed_hex"])
            if not verdict.sealed:
                cur = conn.execute(
                    """
                    INSERT INTO refuse_frames
                    (source, frame_hex, reason_code, reason_text, kind, review_state,
                     fingerprint, sample_id, feed_id)
                    VALUES (?, ?, ?, ?, 'rejection', 'auto_rejected', ?, NULL, ?)
                    """,
                    (
                        f"formal_gate:feed:{feed_id}",
                        verdict.frame_hex,
                        verdict.reason_code,
                        verdict.reason_text,
                        verdict.fingerprint,
                        feed_id,
                    ),
                )
                refuse_id = int(cur.lastrowid)
                conn.execute(
                    """
                    INSERT INTO frame_verdicts
                    (fingerprint, task_id, berth_id, hoist_label, feed_id, frame_hex,
                     end_state, sealed, reason_code, reason_text, disposition, policy_mode,
                     review_state, refuse_id, first_seen_at, last_seen_at, seen_count)
                    VALUES (?, 'cobsquay-01', ?, ?, ?, ?, ?, 0, ?, ?, 'reject', 'A',
                            'formal_gate_blocked', ?, datetime('now'), datetime('now'), 1)
                    ON CONFLICT(fingerprint) DO UPDATE SET
                      review_state='formal_gate_blocked', refuse_id=excluded.refuse_id,
                      last_seen_at=datetime('now'), seen_count=frame_verdicts.seen_count + 1
                    """,
                    (
                        verdict.fingerprint,
                        feed["berth_id"],
                        feed["hoist_label"],
                        feed_id,
                        verdict.frame_hex,
                        verdict.end_state,
                        verdict.reason_code,
                        verdict.reason_text,
                        refuse_id,
                    ),
                )
                BerthService(conn).audit(
                    "formal_gate_block",
                    f"feed={feed_id} reason={verdict.reason_code} refuse={refuse_id}",
                    actor,
                )
                return {
                    "ok": False,
                    "error": "frame_end_gate_blocked",
                    "reason_code": verdict.reason_code,
                    "refused": True,
                    "refuse_id": refuse_id,
                    "message": verdict.reason_text,
                }
            seq = BerthService(conn).next_sequence(feed["berth_id"])
            try:
                conn.execute(
                    """
                    INSERT INTO formal_hoist_entries
                    (feed_id, berth_id, hoist_label, sequence_no, payload_hex, frame_version_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        feed_id,
                        feed["berth_id"],
                        feed["hoist_label"],
                        seq,
                        feed["raw_hex"],
                        frame_version_id,
                    ),
                )
            except sqlite3.IntegrityError:
                # 同一投喂帧重复升册 / 序号争用：不得产生第二条正式吊次。
                existing = conn.execute(
                    "SELECT id, sequence_no FROM formal_hoist_entries WHERE feed_id = ?",
                    (feed_id,),
                ).fetchone()
                return {
                    "ok": False,
                    "error": "already_committed",
                    "existing_id": existing["id"] if existing else None,
                    "sequence_no": existing["sequence_no"] if existing else None,
                }
            BerthService(conn).audit(
                "formal_commit",
                f"feed={feed_id} seq={seq} ver={ver['label']}",
                actor,
            )
        return {"ok": True, "sequence_no": seq, "version": ver["label"]}

    def list_formal(self, berth_id: int | None = None) -> list[dict[str, Any]]:
        q = """
        SELECT f.id, f.sequence_no, f.hoist_label, f.payload_hex, f.committed_at,
               b.code AS berth_code, v.label AS version_label
        FROM formal_hoist_entries f
        JOIN berths b ON b.id = f.berth_id
        LEFT JOIN frame_versions v ON v.id = f.frame_version_id
        """
        args: tuple = ()
        if berth_id is not None:
            q += " WHERE f.berth_id = ?"
            args = (berth_id,)
        q += " ORDER BY f.id DESC LIMIT 200"
        with db.transaction() as conn:
            rows = conn.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def list_feeds(self, limit: int = 50) -> list[dict[str, Any]]:
        with db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT t.id, t.hoist_label, t.payload_preview, t.stuffed_hex, t.created_at,
                       b.code AS berth_code
                FROM telemetry_feeds t
                JOIN berths b ON b.id = t.berth_id
                ORDER BY t.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]