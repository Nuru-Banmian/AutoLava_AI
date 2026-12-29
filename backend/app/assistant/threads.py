"""Scope validation and read views shared by dispatch, history, and confirmation."""

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import delete, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.briefs import legacy_brief
from app.core.config import get_settings
from app.core.database import sqlite_short_write
from app.models.assistant import (
    ActionCard,
    AssistantMemory,
    AssistantThread,
    AssistantTurn,
    new_key,
)
from app.models.identity import Store, User
from app.schemas.assistant import (
    AssistantCard,
    AssistantMemoryView,
    AssistantMessage,
    AssistantThreadView,
)
from app.services.access import require_fresh_user, require_store_scope
from app.services.owner import is_administrator
from app.services.sessions import utc_now

TERMINAL_CARDS = {"done", "skipped", "expired"}


@dataclass(frozen=True)
class Owner:
    user_id: int
    store_id: int


@dataclass(frozen=True)
class Scope:
    user: User
    store: Store
    thread: AssistantThread


def configured() -> bool:
    settings = get_settings()
    return bool(
        settings.deepseek_api_key.get_secret_value().strip() and settings.deepseek_model.strip()
    )


async def _authorize(session: AsyncSession, owner: Owner) -> tuple[User, Store]:
    user = await require_fresh_user(session, user_id=owner.user_id)
    if not is_administrator(user):
        raise HTTPException(403, "只有管理员可以使用 AI 助手")
    store = await session.get(Store, owner.store_id, populate_existing=True)
    if store is None:
        raise HTTPException(404, "无法访问该门店")
    await require_store_scope(session, user, store.id)
    return user, store


async def _find(session: AsyncSession, owner: Owner) -> AssistantThread | None:
    return await session.scalar(
        select(AssistantThread)
        .where(
            AssistantThread.user_id == owner.user_id,
            AssistantThread.store_id == owner.store_id,
        )
        .execution_options(populate_existing=True)
    )


async def scope_for(session: AsyncSession, owner: Owner, epoch: str | None = None) -> Scope:
    user, store = await _authorize(session, owner)
    thread = await _find(session, owner)
    if thread is None or (epoch is not None and thread.epoch != epoch):
        raise HTTPException(409, "对话已经清空，请刷新后操作")
    return Scope(user, store, thread)


def disabled(store: Store) -> set[str]:
    flags = set()
    if not store.wash_count_enabled:
        flags.add("wash")
    if not store.company_settlement_enabled or not store.is_active:
        flags.add("settlement")
    return flags


def restricted_turn(turn: AssistantTurn, hidden: set[str]) -> bool:
    return any(tag.removeprefix("history:") in hidden for tag in turn.sensitive)


def finish(turn: AssistantTurn, status: str, answer: str) -> None:
    turn.status = status
    turn.answer = answer
    turn.brief_markdown = None
    turn.finished_at = utc_now()


async def active_turn(session: AsyncSession, thread_id: int) -> AssistantTurn | None:
    return await session.scalar(
        select(AssistantTurn)
        .where(AssistantTurn.thread_id == thread_id, AssistantTurn.status == "running")
        .execution_options(populate_existing=True)
    )


async def expire_interrupted(session: AsyncSession, thread_id: int) -> None:
    running = await active_turn(session, thread_id)
    if running and running.expires_at <= utc_now():
        finish(running, "error", "上次回答已中断，请重新发送。")
        await session.flush()


async def open_thread(session: AsyncSession, owner: Owner) -> None:
    await _authorize(session, owner)
    thread = await _find(session, owner)
    if thread:
        running = await active_turn(session, thread.id)
        if not running or running.expires_at > utc_now():
            return
    async with sqlite_short_write(session):
        await _authorize(session, owner)
        thread = await _find(session, owner)
        if not thread:
            session.add(AssistantThread(user_id=owner.user_id, store_id=owner.store_id))
        else:
            await expire_interrupted(session, thread.id)


async def reset_thread(session: AsyncSession, owner: Owner, epoch: str) -> None:
    async with sqlite_short_write(session):
        scope = await scope_for(session, owner, epoch)
        # Dependent previews and messages share the same lifetime. Confirmed memories
        # and the minimal operation audit deliberately point to the thread instead.
        await session.execute(
            delete(AssistantTurn).where(AssistantTurn.thread_id == scope.thread.id)
        )
        scope.thread.epoch = new_key()


async def memories_for(session: AsyncSession, thread_id: int) -> list[AssistantMemory]:
    return list(
        await session.scalars(
            select(AssistantMemory)
            .where(AssistantMemory.thread_id == thread_id)
            .order_by(AssistantMemory.created_at, AssistantMemory.id)
        )
    )


async def cards_for(
    session: AsyncSession, turns: list[AssistantTurn]
) -> dict[int, list[ActionCard]]:
    by_turn: dict[int, list[ActionCard]] = {turn.id: [] for turn in turns}
    if by_turn:
        # SQLite may reuse an integer row id after a clear. Bind the card to the
        # exact request and owner thread originally selected, even for history.
        identities = [(t.id, t.thread_id, t.request_id) for t in turns]
        cards = await session.scalars(
            select(ActionCard)
            .join(AssistantTurn)
            .where(
                tuple_(AssistantTurn.id, AssistantTurn.thread_id, AssistantTurn.request_id).in_(
                    identities
                )
            )
            .order_by(ActionCard.position)
            .execution_options(populate_existing=True)
        )
        for card in cards:
            by_turn[card.turn_id].append(card)
    return by_turn


def _utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value else None


def _card_view(card: ActionCard, store: Store) -> AssistantCard | None:
    if disabled(store).intersection(card.payload.get("sensitive", [])):
        return None
    status = card.status
    if not store.is_active and card.kind != "memory" and status not in TERMINAL_CARDS:
        status = "expired"
    return AssistantCard(
        **card.preview,
        id=card.id,
        version=card.version,
        kind=card.kind,
        status=status,
        result=card.result,
        processed_at=_utc(card.processed_at),
    )


def _messages(turn: AssistantTurn, cards: list[ActionCard], store: Store) -> list[AssistantMessage]:
    restricted = restricted_turn(turn, disabled(store))
    brief = None
    if not restricted and not cards and turn.status in ("running", "done"):
        brief = turn.brief_markdown
        if not brief and turn.status == "done" and turn.evidence:
            brief = legacy_brief(turn.answer, turn.question)
    visible_cards = [item for card in cards if (item := _card_view(card, store)) is not None]
    return [
        AssistantMessage(
            id="u_" + turn.request_id,
            request_id=turn.request_id,
            role="user",
            created_at=_utc(turn.created_at),
            text=turn.question if not restricted else "受限的历史提问",
            status="done",
            range=turn.date_range,
            progress=[],
            evidence=[],
            blocks=[],
            cards=[],
        ),
        AssistantMessage(
            id="a_" + turn.request_id,
            request_id=turn.request_id,
            role="assistant",
            created_at=_utc(turn.finished_at or turn.created_at),
            text="门店设置已变化，相关历史内容已隐藏。" if restricted else turn.answer,
            brief_markdown=brief,
            status=turn.status,
            progress=[] if restricted else turn.progress,
            evidence=[] if restricted else turn.evidence,
            blocks=[] if restricted else turn.blocks,
            cards=visible_cards,
        ),
    ]


async def read_thread(
    session: AsyncSession, owner: Owner, *, limit: int = 40, before: str | None = None
) -> AssistantThreadView:
    # Legacy SQLite SELECTs alone do not start a transaction. Pin authorization,
    # the epoch, messages, card decisions and memories to one read snapshot.
    async with session.begin_nested():
        return await _thread_snapshot(session, owner, limit, before)


async def _thread_snapshot(
    session: AsyncSession, owner: Owner, limit: int, before: str | None
) -> AssistantThreadView:
    scope = await scope_for(session, owner)
    thread_id = scope.thread.id
    # An early stop reserves a request id until its non-empty message arrives.
    stmt = select(AssistantTurn).where(
        AssistantTurn.thread_id == thread_id, AssistantTurn.question != ""
    )
    if before:
        if not before.startswith(("u_", "a_")):
            raise HTTPException(422, "消息位置无效")
        cursor = await session.scalar(
            select(AssistantTurn.id).where(
                AssistantTurn.thread_id == thread_id,
                AssistantTurn.request_id == before[2:],
                AssistantTurn.question != "",
            )
        )
        if cursor is None:
            raise HTTPException(409, "对话已更新，请重新加载")
        stmt = stmt.where(AssistantTurn.id < cursor)
    page_size = limit // 2
    turns = list(
        await session.scalars(
            stmt.order_by(AssistantTurn.id.desc())
            .limit(page_size + 1)
            .execution_options(populate_existing=True)
        )
    )
    page = turns[:page_size][::-1]
    cards = await cards_for(session, page)
    running = await active_turn(session, thread_id)
    memories = await memories_for(session, thread_id)
    return AssistantThreadView(
        owner_id=scope.thread.user_id,
        epoch=scope.thread.epoch,
        available=configured(),
        messages=[item for turn in page for item in _messages(turn, cards[turn.id], scope.store)],
        memories=[AssistantMemoryView(id=m.id, text=m.content) for m in memories],
        active_request=running.request_id if running else None,
        has_more=len(turns) > page_size,
    )
