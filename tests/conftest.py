import os
from pathlib import Path

import pytest

TEST_DB = Path(__file__).resolve().parent / "_test_cobsquay.sqlite"


@pytest.fixture(autouse=True)
def _isolate_db(monkeypatch):
    from cobsquay import db

    db.close_all_connections()
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(TEST_DB) + suffix)
        if p.exists():
            p.unlink()
    monkeypatch.setenv("COBSQUAY_DB", str(TEST_DB))
    monkeypatch.setenv("COBSQUAY_SESSION_SECRET", "test-secret")
    from cobsquay import seed

    db.migrate()
    seed.run_seed(force=True)
    yield
    db.close_all_connections()
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(TEST_DB) + suffix)
        if p.exists():
            p.unlink()