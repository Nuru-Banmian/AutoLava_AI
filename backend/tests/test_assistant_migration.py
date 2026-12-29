"""Real Alembic upgrade from the last deployed schema, including SQLite constraints."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest


def test_assistant_upgrade_preserves_stores_and_reset_retains_audit_and_memory(tmp_path: Path):
    path = tmp_path / "upgrade.sqlite3"

    def migrate(action, target, *, check=True):
        return subprocess.run(
            [sys.executable, "-m", "alembic", action, target],
            cwd=Path(__file__).parents[1],
            env=os.environ | {"AUTOLAVA_DATABASE_PATH": str(path)},
            capture_output=True, check=check,
        )

    migrate("upgrade", "0034_remove_chat")
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            INSERT INTO users (id, auth_identity, username, password_hash, role, is_active)
                VALUES (1, 'test', 'test', 'unused', 'admin', 1);
            INSERT INTO stores (id, name, address, latitude, longitude, timezone, is_active,
                income_items_enabled) VALUES (1, 'Example', 'Roma', 45, 9, 'Europe/Rome', 1, 0);
            INSERT INTO store_members (user_id, store_id) VALUES (1, 1);
        """)
        before = db.execute("SELECT * FROM stores").fetchall()
    migrate("upgrade", "0035_store_assistant")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM stores").fetchall() == before
        db.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO assistant_threads VALUES (1,1,1,'epoch',1);
            INSERT INTO assistant_memories VALUES ('m',1,'preference','short answers',CURRENT_TIMESTAMP);
            INSERT INTO assistant_turns
                VALUES (1,1,'r','question',NULL,'','running','[]','[]','[]','[]',
                        CURRENT_TIMESTAMP,NULL,CURRENT_TIMESTAMP);
            INSERT INTO assistant_cards
                VALUES ('a',1,'ledger_save',1,'pending',0,'{}','{}',NULL,NULL);
            INSERT INTO assistant_operations
                VALUES ('receipt',1,'ledger_save','ledger:2026-11-12',CURRENT_TIMESTAMP);
        """)
    migrate("upgrade", "head")
    migrate("upgrade", "head")
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("SELECT question, brief_markdown FROM assistant_turns").fetchall() == [
            ("question", None)
        ]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO assistant_threads VALUES (2,1,1,'other',1)")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("""INSERT INTO assistant_turns
                VALUES (2,1,'r2','another',NULL,'','running','[]','[]','[]','[]',
                        CURRENT_TIMESTAMP,NULL,CURRENT_TIMESTAMP,NULL)""")
        db.execute("DELETE FROM assistant_turns")
        assert db.execute("SELECT * FROM assistant_cards").fetchall() == []
        assert db.execute("SELECT id FROM assistant_memories").fetchall() == [("m",)]
        assert db.execute("SELECT id FROM assistant_operations").fetchall() == [("receipt",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.commit()
    downgrade = migrate("downgrade", "0034_remove_chat", check=False)
    assert downgrade.returncode and b"cannot be recovered" in downgrade.stderr
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT id FROM assistant_operations").fetchall() == [("receipt",)]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
