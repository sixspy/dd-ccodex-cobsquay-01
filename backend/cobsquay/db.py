"""SQLite 连接与迁移。"""

from __future__ import annotations

import os
import queue
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB = "data/cobsquay.sqlite"
_POOL_MAX = 24


def db_path() -> str:
    return os.environ.get("COBSQUAY_DB", DEFAULT_DB)


def ensure_data_dir(path: str) -> None:
    parent = Path(path).parent
    parent.mkdir(parents=True, exist_ok=True)


def connect() -> sqlite3.Connection:
    path = db_path()
    ensure_data_dir(path)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # 压测双路争用下允许写锁等待，避免偶发 SQLITE_BUSY 把拒收循环打崩。
    conn.execute("PRAGMA busy_timeout = 5000")
    # WAL 是库级持久属性，由 migrate() 统一设置；新连接直接继承，
    # 不在每条连接上重复 PRAGMA（9p/绑定挂载上连接建立本身较慢）。
    # synchronous=NORMAL 为连接级设置，WAL 下提交无需逐次 fsync。
    try:
        conn.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.DatabaseError:
        pass
    return conn


# ---- 轻量连接池：9p/绑定挂载上新建连接约 20ms，复用连接亚毫秒 ----
# 借出的连接在上下文内独占使用，故 check_same_thread=False 也安全。
_pools: dict[str, "queue.Queue[sqlite3.Connection]"] = {}
_pools_lock = threading.Lock()


def _pool(kind: str) -> "queue.Queue[sqlite3.Connection]":
    with _pools_lock:
        q = _pools.get(kind)
        if q is None:
            q = queue.Queue(maxsize=_POOL_MAX)
            _pools[kind] = q
        return q


def _acquire(kind: str, *, autocommit: bool) -> sqlite3.Connection:
    q = _pool(kind)
    try:
        conn = q.get_nowait()
        # 复用连接：确保不在遗留事务里（正常路径已 commit/rollback）。
        return conn
    except queue.Empty:
        conn = connect()
        if autocommit:
            conn.isolation_level = None  # 由 immediate_transaction 显式管 BEGIN
        return conn


def _release(kind: str, conn: sqlite3.Connection) -> None:
    q = _pool(kind)
    try:
        q.put_nowait(conn)
    except queue.Full:
        conn.close()


def close_all_connections() -> None:
    """关闭并清空池内全部空闲连接（测试换库/复位时调用）。"""
    with _pools_lock:
        queues = list(_pools.values())
    for q in queues:
        while True:
            try:
                conn = q.get_nowait()
            except queue.Empty:
                break
            try:
                conn.close()
            except sqlite3.Error:
                pass


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    conn = _acquire("tx", autocommit=False)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _release("tx", conn)


@contextmanager
def immediate_transaction() -> Iterator[sqlite3.Connection]:
    """显式 BEGIN IMMEDIATE 的写事务：首个语句即拿写锁，串行化争用写入。

    写互斥由 SQLite 写锁 + busy_timeout 保证（不在 Python 层额外加全局闸：
    闭环高并发下全局闸会把每请求中位延迟放大到 并发数×事务时长）。
    """
    conn = _acquire("imm", autocommit=True)
    broken = False
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        broken = True
        try:
            conn.execute("ROLLBACK")
            broken = False  # 回滚成功，连接可复用
        except sqlite3.Error:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        raise
    finally:
        if not broken:
            _release("imm", conn)


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS frame_versions (
    id INTEGER PRIMARY KEY,
    magic_hex TEXT UNIQUE NOT NULL,
    label TEXT NOT NULL,
    registered INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS berths (
    id INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    lane TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry_feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    berth_id INTEGER NOT NULL REFERENCES berths(id),
    hoist_label TEXT NOT NULL,
    raw_hex TEXT NOT NULL,
    payload_preview TEXT NOT NULL,
    stuffed_hex TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sandbox_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER REFERENCES telemetry_feeds(id),
    frame_hex TEXT NOT NULL,
    decode_ok INTEGER NOT NULL,
    slip_error TEXT,
    cobs_error TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS formal_hoist_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL REFERENCES telemetry_feeds(id),
    berth_id INTEGER NOT NULL REFERENCES berths(id),
    hoist_label TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    payload_hex TEXT NOT NULL,
    frame_version_id INTEGER REFERENCES frame_versions(id),
    committed_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(berth_id, sequence_no)
);

CREATE TABLE IF NOT EXISTS refuse_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    frame_hex TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason_text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'rejection',
    review_state TEXT NOT NULL DEFAULT 'auto_rejected',
    fingerprint TEXT,
    sample_id TEXT,
    feed_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS lineperf_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    berth_id INTEGER NOT NULL REFERENCES berths(id),
    bps REAL NOT NULL,
    budget_bps REAL NOT NULL,
    stable INTEGER NOT NULL,
    kit_green INTEGER NOT NULL DEFAULT 0,
    sampled_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS hoist_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    detail TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- cobsquay-01：当班口径（A=甲路径即时拒写 / B=乙路径廊内草稿待核对）
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- cobsquay-01：帧裁决同源表。封口面/册面/拒帧廊三处读口均以本表裁决为同源依据。
CREATE TABLE IF NOT EXISTS frame_verdicts (
    fingerprint TEXT PRIMARY KEY,
    sample_id TEXT,
    task_id TEXT,
    berth_id INTEGER,
    hoist_label TEXT,
    feed_id INTEGER,
    frame_hex TEXT NOT NULL,
    end_state TEXT NOT NULL,
    sealed INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    reason_text TEXT NOT NULL,
    disposition TEXT NOT NULL,
    policy_mode TEXT NOT NULL,
    review_state TEXT NOT NULL,
    refuse_id INTEGER,
    seen_count INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- cobsquay-01：乙路径值班核对动作留痕（核对拒收 / 升册尝试被硬阻）
CREATE TABLE IF NOT EXISTS frame_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    refuse_id INTEGER,
    fingerprint TEXT NOT NULL,
    sample_id TEXT,
    decision TEXT NOT NULL,
    result TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_formal_feed ON formal_hoist_entries(feed_id);
CREATE INDEX IF NOT EXISTS ix_refuse_fingerprint ON refuse_frames(fingerprint);
CREATE INDEX IF NOT EXISTS ix_refuse_sample ON refuse_frames(sample_id);
CREATE INDEX IF NOT EXISTS ix_verdicts_sample ON frame_verdicts(sample_id);
"""

# 旧库平滑加列（CREATE TABLE IF NOT EXISTS 不会给已存在的表补列）。
_EXTRA_COLUMNS = {
    "refuse_frames": [
        ("kind", "TEXT NOT NULL DEFAULT 'rejection'"),
        ("review_state", "TEXT NOT NULL DEFAULT 'auto_rejected'"),
        ("fingerprint", "TEXT"),
        ("sample_id", "TEXT"),
        ("feed_id", "INTEGER"),
    ],
}


def _ensure_columns(conn: sqlite3.Connection) -> None:
    for table, columns in _EXTRA_COLUMNS.items():
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, decl in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def migrate(conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    if own:
        conn = connect()
    assert conn is not None
    conn.executescript(SCHEMA)
    _ensure_columns(conn)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:
        pass
    if own:
        conn.commit()
        conn.close()