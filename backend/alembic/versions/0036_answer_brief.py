"""Keep a verified Markdown brief separately from the full accounting snapshot."""

import sqlalchemy as sa
from alembic import op

revision = "0036_answer_brief"
down_revision = "0035_store_assistant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("assistant_turns", sa.Column("brief_markdown", sa.Text(), nullable=True))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM assistant_turns WHERE brief_markdown IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError(
            "Saved answer formatting cannot be recovered. Restore a pre-upgrade backup."
        )
    op.drop_column("assistant_turns", "brief_markdown")
