"""Add isolated administrator conversations after the retired assistant was removed."""

import sqlalchemy as sa
from alembic import op

revision = "0035_store_assistant"
down_revision = "0034_remove_chat"
branch_labels = None
depends_on = None


def _thread_id() -> sa.Column:
    return sa.Column(
        "thread_id", sa.Integer,
        sa.ForeignKey("assistant_threads.id", ondelete="CASCADE"), nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "assistant_threads",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("store_id", sa.Integer, sa.ForeignKey("stores.id", ondelete="CASCADE"), nullable=False),
        sa.Column("epoch", sa.String(32), unique=True, nullable=False),
        sa.Column("memory_revision", sa.Integer, nullable=False),
        sa.UniqueConstraint("user_id", "store_id", name="uq_assistant_owner_store"),
    )
    op.create_table(
        "assistant_turns",
        sa.Column("id", sa.Integer, primary_key=True),
        _thread_id(),
        sa.Column("request_id", sa.String(96), nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("date_range", sa.JSON),
        sa.Column("answer", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("progress", sa.JSON, nullable=False),
        sa.Column("evidence", sa.JSON, nullable=False),
        sa.Column("blocks", sa.JSON, nullable=False),
        sa.Column("sensitive", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("finished_at", sa.DateTime),
        sa.Column("expires_at", sa.DateTime, nullable=False),
        sa.UniqueConstraint("thread_id", "request_id", name="uq_assistant_request"),
    )
    op.create_index("ix_assistant_history", "assistant_turns", ["thread_id", "id"])
    op.create_index(
        "uq_assistant_running", "assistant_turns", ["thread_id"],
        unique=True, sqlite_where=sa.text("status='running'"),
    )
    op.create_table(
        "assistant_cards",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("turn_id", sa.Integer, sa.ForeignKey("assistant_turns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("preview", sa.JSON, nullable=False),
        sa.Column("result", sa.Text),
        sa.Column("processed_at", sa.DateTime),
    )
    op.create_index("ix_assistant_cards_turn_id", "assistant_cards", ["turn_id"])
    op.create_table(
        "assistant_memories",
        sa.Column("id", sa.String(32), primary_key=True),
        _thread_id(),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("content", sa.String(240), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_assistant_memories_thread_id", "assistant_memories", ["thread_id"])
    op.create_table(
        "assistant_operations",
        sa.Column("id", sa.String(32), primary_key=True),
        _thread_id(),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("target", sa.String(160), nullable=False),
        sa.Column("processed_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_assistant_operations_thread_id", "assistant_operations", ["thread_id"])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT 1 FROM assistant_threads LIMIT 1")):
        raise RuntimeError("Assistant data cannot be recovered. Restore a pre-upgrade backup.")
    for name in ("operations", "memories", "cards", "turns", "threads"):
        op.drop_table("assistant_" + name)
