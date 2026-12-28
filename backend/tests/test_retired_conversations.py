import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path


def test_upgrade_of_restored_copy_only_removes_conversations_and_descriptions(tmp_path):
    backup = tmp_path / "old.sqlite3"
    restored = tmp_path / "restored.sqlite3"

    def upgrade(path, revision):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            cwd=Path(__file__).parents[1],
            env=os.environ | {"AUTOLAVA_DATABASE_PATH": str(path)},
            check=True,
        )

    upgrade(backup, "0033_home_reminders")
    with closing(sqlite3.connect(backup)) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO users (id, auth_identity, username, password_hash, role, is_active)
                VALUES (1, 'sample', 'sample', 'unused', 'admin', 1);
            INSERT INTO stores (id, name, address, latitude, longitude, timezone, is_active,
                income_items_enabled, description, description_revision)
                VALUES (1, 'Shop', 'Roma', 45, 9, 'Europe/Rome', 1, 1, 'to remove', 3);
            INSERT INTO store_members (user_id,store_id) VALUES (1,1);
            CREATE INDEX preserve_store_address ON stores(address);
            INSERT INTO store_daily_records (identity, store_id, date, daily_revenue,
                income_mode, is_open, weather_edited, scanned, created_by, updated_by, weather, activity)
                VALUES ('sample', 1, '2026-07-19', 73, 'legacy_total', '营业', 0, 0, 1, 1, '晴', '普通备注');
            INSERT INTO settlement_companies (id, store_id, name, normalized_name, is_active, created_by, updated_by)
                VALUES (1, 1, 'Company', 'company', 1, 1, 1);
            INSERT INTO settlement_records (id, store_id, company_id, company_name, opening_month, amount, status, revision, created_by, updated_by)
                VALUES (1, 1, 1, 'Company', '2026-10-01', 50, 'pending', 1, 1, 1);
            INSERT INTO ignored_reminders (user_id,store_id,item_key,settlement_id)
                SELECT 1, 1, 'invoice:' || reminder_identity, id FROM settlement_records;
            INSERT INTO agent_conversations (user_id,store_id) VALUES (1,1);
            INSERT INTO agent_messages (conversation_id,role,content) VALUES (1,'user','history');
            INSERT INTO agent_memories (id,user_id,store_id,content,category,status,version,updated_at)
                VALUES ('one',1,1,'memory','other','active',1,CURRENT_TIMESTAMP);
            CREATE TRIGGER old_message_trigger AFTER INSERT ON agent_messages BEGIN SELECT 1; END;
            CREATE TABLE agent_unrelated (id INTEGER PRIMARY KEY);
            INSERT INTO agent_unrelated VALUES (9);
        """)
        keep = ["users", "store_members", "store_daily_records", "settlement_companies",
                "settlement_records", "ignored_reminders", "agent_unrelated"]
        rows = {t: db.execute(f"SELECT * FROM {t}").fetchall() for t in keep}
        store = dict(zip([r[1] for r in db.execute("PRAGMA table_info(stores)")],
                         db.execute("SELECT * FROM stores").fetchone(), strict=True))
        del store["description"], store["description_revision"]
        with closing(sqlite3.connect(restored)) as dest:
            db.backup(dest)

    original = backup.read_bytes()
    upgrade(restored, "head")
    upgrade(restored, "head")
    assert backup.read_bytes() == original
    with closing(sqlite3.connect(restored)) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT name FROM sqlite_master WHERE (tbl_name GLOB 'agent_*' "
                          "OR tbl_name GLOB 'retired_agent_*') AND tbl_name != 'agent_unrelated'").fetchall() == []
        assert "preserve_store_address" in {r[1] for r in db.execute("PRAGMA index_list(stores)")}
        for table in keep:
            assert db.execute(f"SELECT * FROM {table}").fetchall() == rows[table]
        db.row_factory = sqlite3.Row
        assert dict(db.execute("SELECT * FROM stores").fetchone()) == store
