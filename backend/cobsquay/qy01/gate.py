"""cobsquay-01 闸门服务：END 缺失帧的唯一入站裁决与三处读口同源状态。

铁律：
1. 任何未通过 END 收束/解码的帧，绝不写 formal_hoist_entries；
2. 每次拒收都在 refuse_frames 留下可读拒写条（甲=即时拒收，乙=草稿待核对）；
3. frame_verdicts 以帧指纹为键记录同源裁决，沙箱/册面/拒帧廊读同一判定；
4. 写入用 BEGIN IMMEDIATE 单事务，双路同帧争用也只可能双双被拒，不可能双成正式。
"""

from __future__ import annotations

import time
from typing import Any

from cobsquay import db
from cobsquay.berth.service import BerthService
from cobsquay.qy01.samples import (
    DEFAULT_POLICY,
    POLICY_A,
    POLICY_B,
    POLICY_META,
    VALID_POLICIES,
    get_sample,
)
from cobsquay.qy01.verdict import FrameVerdict, classify_frame
from cobsquay.stuffing.slip import hex_preview

SETTING_POLICY_KEY = "qy01.policy"
TASK_ID = "cobsquay-01"


class PolicyError(ValueError):
    """当班口径非法。"""


class QyGateService:
    # ---------- 当班口径 ----------
    def get_policy(self) -> str:
        with db.transaction() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", (SETTING_POLICY_KEY,)
            ).fetchone()
        return row["value"] if row and row["value"] in VALID_POLICIES else DEFAULT_POLICY

    def policy_meta(self, policy: str | None = None) -> dict[str, Any]:
        p = policy or self.get_policy()
        return {"policy": p, **POLICY_META[p]}

    def set_policy(self, policy: str, actor: str = "quay01") -> dict[str, Any]:
        if policy not in VALID_POLICIES:
            raise PolicyError(f"unknown_policy:{policy}")
        with db.immediate_transaction() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                              updated_at = datetime('now')
                """,
                (SETTING_POLICY_KEY, policy),
            )
            BerthService(conn).audit(
                "qy01_policy", f"当班口径选定为 {policy}（{POLICY_META[policy]['name']}）", actor
            )
        return self.policy_meta(policy)

    # ---------- 入站裁决 ----------
    def ingest_frame(
        self,
        *,
        frame_hex: str | bytes,
        berth_id: int = 1,
        hoist_label: str = "HOIST-ALPHA",
        sample_id: str | None = None,
        source: str = "qy_feed",
        actor: str = "quay01",
        policy: str | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        verdict = classify_frame(frame_hex)

        with db.immediate_transaction() as conn:
            if policy is None or policy not in VALID_POLICIES:
                setting = conn.execute(
                    "SELECT value FROM app_settings WHERE key = ?", (SETTING_POLICY_KEY,)
                ).fetchone()
                mode = setting["value"] if setting and setting["value"] in VALID_POLICIES else DEFAULT_POLICY
            else:
                mode = policy

            berth = BerthService(conn).get(berth_id)
            if not berth:
                raise KeyError(f"unknown_berth:{berth_id}")

            preview = hex_preview(bytes.fromhex(verdict.frame_hex) if verdict.reason_code != "bad_hex" else b"", 32)
            cur = conn.execute(
                """
                INSERT INTO telemetry_feeds
                (berth_id, hoist_label, raw_hex, payload_preview, stuffed_hex, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    berth_id,
                    hoist_label,
                    verdict.payload_hex,
                    preview or "(非法帧)",
                    verdict.frame_hex,
                    actor,
                ),
            )
            feed_id = int(cur.lastrowid)

            refuse_id: int | None = None
            if not verdict.sealed:
                meta = POLICY_META[mode]
                refuse_id = self._insert_refuse(
                    conn,
                    source=source,
                    verdict=verdict,
                    kind=meta["refuse_kind"],
                    review_state=meta["review_state"],
                    sample_id=sample_id,
                    feed_id=feed_id,
                )

            self._upsert_verdict(
                conn,
                verdict=verdict,
                sample_id=sample_id,
                berth_id=berth_id,
                hoist_label=hoist_label,
                feed_id=feed_id,
                policy=mode,
                review_state=(
                    "sealed" if verdict.sealed else POLICY_META[mode]["review_state"]
                ),
                refuse_id=refuse_id,
            )
            BerthService(conn).audit(
                "qy01_ingest",
                (
                    f"sample={sample_id or '-'} feed={feed_id} fingerprint={verdict.fingerprint[:12]} "
                    f"sealed={int(verdict.sealed)} reason={verdict.reason_code} "
                    f"policy={mode} refuse={refuse_id or '-'}"
                ),
                actor,
            )

        gate_ms = round((time.perf_counter() - started) * 1000.0, 3)
        result: dict[str, Any] = {
            "ok": True,
            "task_id": TASK_ID,
            "accepted": verdict.sealed,
            "verdict": "admit" if verdict.sealed else "reject",
            "policy": mode,
            "policy_meta": POLICY_META[mode],
            "sample_id": sample_id,
            "feed_id": feed_id,
            "refuse_id": refuse_id,
            "formal_created": False,  # 本闸门永不直接写正式册
            "gate_ms": gate_ms,
            **verdict.to_dict(),
        }
        result["ports"] = self.three_port_state(sample_id=sample_id, fingerprint=verdict.fingerprint)
        return result

    def ingest_sample(self, sample_id: str, *, source: str = "qy_sample_feed", actor: str = "quay01") -> dict[str, Any]:
        sample = get_sample(sample_id)
        if sample is None:
            raise KeyError(sample_id)
        return self.ingest_frame(
            frame_hex=sample["frame_hex"],
            berth_id=sample["berth_id"],
            hoist_label=sample["hoist_label"],
            sample_id=sample_id,
            source=source,
            actor=actor,
        )

    # ---------- 乙路径值班核对 ----------
    def review_refuse(
        self,
        refuse_id: int,
        decision: str,
        *,
        actor: str = "quay01",
        note: str | None = None,
    ) -> dict[str, Any] | None:
        if decision not in ("reject", "promote"):
            raise ValueError(f"unknown_decision:{decision}")

        with db.immediate_transaction() as conn:
            row = conn.execute(
                "SELECT * FROM refuse_frames WHERE id = ?", (refuse_id,)
            ).fetchone()
            if row is None:
                return None
            verdict = classify_frame(row["frame_hex"])
            fingerprint = row["fingerprint"] or verdict.fingerprint
            sample_id = row["sample_id"]

            if decision == "promote" and not verdict.sealed:
                # 硬闸门：缺 END 帧核对后也不得升正式册。
                conn.execute(
                    """
                    INSERT INTO frame_reviews
                    (refuse_id, fingerprint, sample_id, decision, result, actor, note)
                    VALUES (?, ?, ?, 'promote', 'blocked_end_missing', ?, ?)
                    """,
                    (refuse_id, fingerprint, sample_id, actor, note),
                )
                conn.execute(
                    "UPDATE frame_verdicts SET review_state='promote_blocked' WHERE fingerprint = ?",
                    (fingerprint,),
                )
                BerthService(conn).audit(
                    "qy01_review_block",
                    f"refuse={refuse_id} sample={sample_id or '-'} 升册尝试被硬阻 reason={verdict.reason_code}",
                    actor,
                )
                return {
                    "ok": False,
                    "http_status": 409,
                    "error": "end_missing_cannot_promote",
                    "reason_code": verdict.reason_code,
                    "refuse_id": refuse_id,
                    "review_state": row["review_state"],
                    "message": "缺 END 收束帧核对后仍禁止升正式吊次",
                }

            if decision == "reject":
                conn.execute(
                    """
                    UPDATE refuse_frames
                       SET review_state = 'reviewed_rejected',
                           kind = 'rejection'
                     WHERE id = ?
                    """,
                    (refuse_id,),
                )
                conn.execute(
                    """
                    INSERT INTO frame_reviews
                    (refuse_id, fingerprint, sample_id, decision, result, actor, note)
                    VALUES (?, ?, ?, 'reject', 'confirmed_rejected', ?, ?)
                    """,
                    (refuse_id, fingerprint, sample_id, actor, note),
                )
                conn.execute(
                    "UPDATE frame_verdicts SET review_state = 'reviewed_rejected' WHERE fingerprint = ?",
                    (fingerprint,),
                )
                BerthService(conn).audit(
                    "qy01_review_reject",
                    f"refuse={refuse_id} sample={sample_id or '-'} 值班核对维持拒收",
                    actor,
                )
                return {
                    "ok": True,
                    "decision": "reject",
                    "refuse_id": refuse_id,
                    "review_state": "reviewed_rejected",
                    "formal_created": False,
                }

            # decision == promote 且帧本身合法：返回 feed_id，由路由在事务外
            # 调用既有正式册提交流程，避免持有写锁时再开连接造成自锁。
            return {
                "ok": True,
                "decision": "promote",
                "refuse_id": refuse_id,
                "feed_id": row["feed_id"],
                "needs_formal_commit": True,
                "verdict": verdict.to_dict(),
            }

    def complete_promote_review(
        self, refuse_id: int, fingerprint: str, sample_id: str | None,
        actor: str, note: str | None, formal_result: dict[str, Any],
    ) -> None:
        with db.immediate_transaction() as conn:
            result = "promoted" if formal_result.get("ok") else f"promote_failed:{formal_result.get('error')}"
            conn.execute(
                """
                INSERT INTO frame_reviews
                (refuse_id, fingerprint, sample_id, decision, result, actor, note)
                VALUES (?, ?, ?, 'promote', ?, ?, ?)
                """,
                (refuse_id, fingerprint, sample_id, result, actor, note),
            )
            if formal_result.get("ok"):
                conn.execute(
                    "UPDATE frame_verdicts SET review_state='promoted' WHERE fingerprint=?",
                    (fingerprint,),
                )

    # ---------- 三读口同源快照 ----------
    def three_port_state(
        self,
        *,
        sample_id: str | None = None,
        fingerprint: str | None = None,
        frame_hex: str | None = None,
        berth_id: int | None = None,
        hoist_label: str | None = None,
    ) -> dict[str, Any]:
        sample = get_sample(sample_id) if sample_id else None
        if sample is not None:
            sample_id = sample["sample_id"]
            frame_hex = sample["frame_hex"]
            berth_id = sample["berth_id"]
            hoist_label = sample["hoist_label"]
        if frame_hex is None and fingerprint is not None:
            with db.transaction() as conn:
                row = conn.execute(
                    "SELECT frame_hex, sample_id, berth_id, hoist_label FROM frame_verdicts WHERE fingerprint=?",
                    (fingerprint,),
                ).fetchone()
            if row:
                frame_hex = row["frame_hex"]
                sample_id = sample_id or row["sample_id"]
                berth_id = berth_id if berth_id is not None else row["berth_id"]
                hoist_label = hoist_label or row["hoist_label"]
        if frame_hex is None:
            return {"available": False, "reason": "no_frame"}

        live = classify_frame(frame_hex)
        fp = fingerprint or live.fingerprint
        berth_id = berth_id if berth_id is not None else 1
        hoist_label = hoist_label or "HOIST-ALPHA"

        with db.transaction() as conn:
            verdict_row = conn.execute(
                "SELECT * FROM frame_verdicts WHERE fingerprint=? OR (? IS NOT NULL AND sample_id=?)",
                (fp, sample_id, sample_id),
            ).fetchone()
            formal_rows = conn.execute(
                """
                SELECT f.id, f.sequence_no, f.feed_id, f.hoist_label, f.committed_at
                FROM formal_hoist_entries f
                JOIN telemetry_feeds t ON t.id = f.feed_id
                WHERE f.berth_id = ? AND f.hoist_label = ? AND t.stuffed_hex = ?
                ORDER BY f.id
                """,
                (berth_id, hoist_label, live.frame_hex),
            ).fetchall()
            refuse_rows = conn.execute(
                """
                SELECT id, source, frame_hex, reason_code, reason_text, kind,
                       review_state, fingerprint, sample_id, feed_id, created_at
                FROM refuse_frames
                WHERE fingerprint = ? OR (sample_id IS NOT NULL AND sample_id = ?)
                ORDER BY id
                """,
                (fp, sample_id),
            ).fetchall()
            formal_global = conn.execute("SELECT COUNT(*) AS c FROM formal_hoist_entries").fetchone()["c"]
            formal_berth = conn.execute(
                "SELECT COUNT(*) AS c FROM formal_hoist_entries WHERE berth_id=?", (berth_id,)
            ).fetchone()["c"]
            prow = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", (SETTING_POLICY_KEY,)
            ).fetchone()
            pval = prow["value"] if prow and prow["value"] in VALID_POLICIES else DEFAULT_POLICY
            policy_meta = {"policy": pval, **POLICY_META[pval]}

        refuse_items = [dict(r) for r in refuse_rows]
        formal_items = [dict(r) for r in formal_rows]
        reason_codes = {r["reason_code"] for r in refuse_items}
        reason_aligned = live.sealed or all(
            code in ("missing_end", "missing_trailing_end", "missing_leading_end") for code in reason_codes
        )
        checks = {
            "seal_port_not_fake_green": (not live.sealed) if not live.reason_code == "ok" else live.sealed,
            "formal_port_zero_for_sample": len(formal_items) == 0,
            "refuse_port_readable": len(refuse_items) > 0,
            "reason_aligned_across_ports": reason_aligned,
            "verdict_persisted": verdict_row is not None,
        }
        # 对 QY-END-MISS-01 这类缺 END 样本，四项业务断言必须同时成立。
        if live.reason_code == "missing_end" or not live.sealed:
            consistent = all(
                [
                    checks["seal_port_not_fake_green"],
                    checks["formal_port_zero_for_sample"],
                    checks["refuse_port_readable"],
                    checks["reason_aligned_across_ports"],
                ]
            )
        else:
            consistent = True

        return {
            "available": True,
            "task_id": TASK_ID,
            "sample_id": sample_id,
            "policy": policy_meta,
            "seal_port": {**live.to_dict(), "persisted": verdict_row is not None},
            "formal_port": {
                "matching": formal_items,
                "matching_count": len(formal_items),
                "berth_total": int(formal_berth),
                "global_total": int(formal_global),
            },
            "refuse_port": {
                "items": refuse_items,
                "count": len(refuse_items),
                "latest_id": refuse_items[-1]["id"] if refuse_items else None,
                "by_review_state": _count_by(refuse_items, "review_state"),
                "by_kind": _count_by(refuse_items, "kind"),
            },
            "checks": checks,
            "consistent": consistent,
        }

    # ---------- 内部写辅助 ----------
    @staticmethod
    def _insert_refuse(
        conn: db.sqlite3.Connection,
        *,
        source: str,
        verdict: FrameVerdict,
        kind: str,
        review_state: str,
        sample_id: str | None,
        feed_id: int,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO refuse_frames
            (source, frame_hex, reason_code, reason_text, kind, review_state,
             fingerprint, sample_id, feed_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source,
                verdict.frame_hex,
                verdict.reason_code,
                verdict.reason_text,
                kind,
                review_state,
                verdict.fingerprint,
                sample_id,
                feed_id,
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _upsert_verdict(
        conn: db.sqlite3.Connection,
        *,
        verdict: FrameVerdict,
        sample_id: str | None,
        berth_id: int,
        hoist_label: str,
        feed_id: int,
        policy: str,
        review_state: str,
        refuse_id: int | None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO frame_verdicts
            (fingerprint, sample_id, task_id, berth_id, hoist_label, feed_id, frame_hex,
             end_state, sealed, reason_code, reason_text, disposition, policy_mode,
             review_state, refuse_id, first_seen_at, last_seen_at, seen_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'), 1)
            ON CONFLICT(fingerprint) DO UPDATE SET
              sample_id = COALESCE(excluded.sample_id, frame_verdicts.sample_id),
              task_id = excluded.task_id,
              berth_id = excluded.berth_id,
              hoist_label = excluded.hoist_label,
              feed_id = excluded.feed_id,
              frame_hex = excluded.frame_hex,
              end_state = excluded.end_state,
              sealed = excluded.sealed,
              reason_code = excluded.reason_code,
              reason_text = excluded.reason_text,
              disposition = excluded.disposition,
              policy_mode = excluded.policy_mode,
              review_state = excluded.review_state,
              refuse_id = COALESCE(excluded.refuse_id, frame_verdicts.refuse_id),
              last_seen_at = datetime('now'),
              seen_count = frame_verdicts.seen_count + 1
            """,
            (
                verdict.fingerprint,
                sample_id,
                TASK_ID,
                berth_id,
                hoist_label,
                feed_id,
                verdict.frame_hex,
                verdict.end_state,
                1 if verdict.sealed else 0,
                verdict.reason_code,
                verdict.reason_text,
                "admit" if verdict.sealed else "reject",
                policy,
                review_state,
                refuse_id,
            ),
        )


def _count_by(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in items:
        k = str(it.get(key) or "unknown")
        out[k] = out.get(k, 0) + 1
    return out
