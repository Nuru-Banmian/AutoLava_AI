import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path


def test_existing_invoices_keep_data_and_receive_distinct_keys(tmp_path):
    path = tmp_path / "home.sqlite3"

    def upgrade(target):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", target],
            cwd=Path(__file__).parents[1],
            env=os.environ | {"AUTOLAVA_DATABASE_PATH": str(path)},
            check=True,
        )

    upgrade("0032")
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            INSERT INTO users (id, auth_identity, username, password_hash, role, is_active)
                VALUES (1, 'sample', 'sample', 'unused', 'admin', 1);
            INSERT INTO stores (id, name, address, latitude, longitude, timezone, is_active, income_items_enabled)
                VALUES (1, 'Shop', 'Sample', 45, 9, 'Europe/Rome', 1, 1);
            INSERT INTO settlement_companies (id, store_id, name, normalized_name, is_active, created_by, updated_by)
                VALUES (1, 1, 'Company', 'company', 1, 1, 1);
            INSERT INTO settlement_records (id, store_id, company_id, company_name, opening_month, amount, status, revision, created_by, updated_by)
                VALUES (1, 1, 1, 'Company', '2026-10-01', 50, 'confirmed', 4, 1, 1),
                       (2, 1, 1, 'Company', '2026-10-01', 50, 'pending', 1, 1, 1);
        """)
        rows = db.execute("SELECT * FROM settlement_records ORDER BY id").fetchall()
    upgrade("head")
    with closing(sqlite3.connect(path)) as db:
        migrated = db.execute("SELECT * FROM settlement_records ORDER BY id").fetchall()
        assert [row[:-1] for row in migrated] == rows
        assert len({row[-1] for row in migrated}) == 2
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM ignored_reminders").fetchone() == (0,)
