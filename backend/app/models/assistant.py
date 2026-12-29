"""Only the assistant's own conversation data is removed on reset."""

from datetime import datetime
from secrets import token_hex

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.services.sessions import utc_now


def new_key() -> str:
    return token_hex(16)


class AssistantThread(Base):
    __tablename__ = "assistant_threads"
    __table_args__ = (UniqueConstraint("user_id", "store_id", name="uq_assistant_owner_store"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", ondelete="CASCADE"))
    epoch: Mapped[str] = mapped_column(String(32), default=new_key, unique=True)
    memory_revision: Mapped[int] = mapped_column(default=1)


class AssistantTurn(Base):
    __tablename__ = "assistant_turns"
    __table_args__ = (
        UniqueConstraint("thread_id", "request_id", name="uq_assistant_request"),
        Index("ix_assistant_history", "thread_id", "id"),
        Index("uq_assistant_running", "thread_id", unique=True, sqlite_where=text("status='running'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("assistant_threads.id", ondelete="CASCADE"))
    request_id: Mapped[str] = mapped_column(String(96))
    question: Mapped[str] = mapped_column(Text)
    date_range: Mapped[dict | None] = mapped_column(JSON)
    answer: Mapped[str] = mapped_column(Text, default="")
    brief_markdown: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="running")
    progress: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    blocks: Mapped[list] = mapped_column(JSON, default=list)
    sensitive: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class ActionCard(Base):
    __tablename__ = "assistant_cards"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_key)
    turn_id: Mapped[int] = mapped_column(
        ForeignKey("assistant_turns.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(16))
    position: Mapped[int] = mapped_column()
    payload: Mapped[dict] = mapped_column(JSON)
    preview: Mapped[dict] = mapped_column(JSON)
    result: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (Index("ix_assistant_cards_turn_id", "turn_id"),)


class AssistantMemory(Base):
    __tablename__ = "assistant_memories"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_key)
    thread_id: Mapped[int] = mapped_column(
        ForeignKey("assistant_threads.id", ondelete="CASCADE")
    )
    category: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    __table_args__ = (Index("ix_assistant_memories_thread_id", "thread_id"),)


class AssistantOperation(Base):
    """Minimal durable business audit, excluding free text and the conversation itself."""

    __tablename__ = "assistant_operations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    thread_id: Mapped[int] = mapped_column(
        ForeignKey("assistant_threads.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(32))
    target: Mapped[str] = mapped_column(String(160))
    processed_at: Mapped[datetime] = mapped_column(DateTime)
    __table_args__ = (Index("ix_assistant_operations_thread_id", "thread_id"),)
