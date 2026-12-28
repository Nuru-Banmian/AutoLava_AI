"""Persist per-user, per-store reminders with immutable invoice identities."""

import sqlalchemy as sa
from alembic import op

revision = "0033_home_reminders"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    # The server default also generates a distinct key for every existing invoice.
    with op.batch_alter_table("settlement_records", recreate="always") as batch:
        batch.add_column(
            sa.Column(
                "reminder_identity",
                sa.String(32),
                nullable=False,
                server_default=sa.text("(lower(hex(randomblob(16))))"),
            )
        )
        batch.create_unique_constraint(
            "uq_settlement_records_reminder_identity", ["reminder_identity"]
        )
    op.create_table(
        "ignored_reminders",
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "store_id", sa.Integer, sa.ForeignKey("stores.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("item_key", sa.String(48), primary_key=True),
        sa.Column(
            "settlement_id", sa.Integer, sa.ForeignKey("settlement_records.id", ondelete="CASCADE")
        ),
    )
    op.create_index("ix_ignored_reminders_settlement_id", "ignored_reminders", ["settlement_id"])


def downgrade():
    op.drop_table("ignored_reminders")
    with op.batch_alter_table("settlement_records") as batch:
        batch.drop_constraint("uq_settlement_records_reminder_identity", type_="unique")
        batch.drop_column("reminder_identity")
