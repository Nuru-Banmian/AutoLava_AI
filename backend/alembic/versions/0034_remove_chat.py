"""Permanently remove conversation data, earlier archives and store descriptions."""

import sqlalchemy as sa
from alembic import op

revision = "0034_remove_chat"
down_revision = "0033_home_reminders"
branch_labels = None
depends_on = None

# Explicit child-first order. SQLite drops each table's own triggers and indexes.
_CHAT_TABLES = (
    "agent_charts",
    "agent_events",
    "agent_memory_jobs",
    "agent_memory_sources",
    "agent_memory_index",
    "agent_memory_changes",
    "agent_memory_scopes",
    "agent_index_configuration",
    "agent_memories",
    "agent_runs",
    "agent_messages",
    "agent_conversations",
    "retired_agent_investigation_cards",
    "retired_agent_turns",
    "retired_agent_messages",
    "retired_agent_conversations",
    "retired_agent_system_settings",
)


def upgrade():
    connection = op.get_bind()
    # Use native DROP COLUMN to leave store keys, relationships and indexes intact.
    # SQLite's legacy transaction mode does not open a transaction for DDL.
    with connection.begin_nested():
        columns = {col["name"] for col in sa.inspect(connection).get_columns("stores")}
        for name in ("description_revision", "description"):
            if name in columns:
                op.drop_column("stores", name)
        for name in _CHAT_TABLES:
            op.drop_table(name, if_exists=True)


def downgrade():
    raise RuntimeError(
        "Conversation history and store descriptions cannot be recovered. "
        "Restore a pre-upgrade backup with the matching application version."
    )
