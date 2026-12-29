"""The only path from a proposed action to a committed business change."""

from dataclasses import dataclass
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.actions import execute_action, revise_action
from app.assistant.memory import approve_memory
from app.assistant.threads import TERMINAL_CARDS, Owner, Scope, disabled, scope_for
from app.core.database import sqlite_short_write
from app.models.assistant import ActionCard, AssistantOperation, AssistantTurn
from app.schemas.assistant import AssistantPreview, CardCommand
from app.services.sessions import utc_now
from app.services.weather import FrozenWeatherLocation


@dataclass(frozen=True)
class LedgerEffect:
    location: FrozenWeatherLocation
    deleted_on: date | None = None


def _update_preview(card: ActionCard, draft: dict) -> None:
    card.preview = AssistantPreview.model_validate(draft["preview"]).model_dump(mode="json")
    card.payload = draft["payload"]
    card.status = "pending" if draft["complete"] else "incomplete"
    card.result = None


def create_card(turn_id: int, position: int, draft: dict) -> ActionCard:
    card = ActionCard(turn_id=turn_id, position=position, kind=draft["kind"])
    _update_preview(card, draft)
    return card


async def _accept(session: AsyncSession, scope: Scope, card: ActionCard) -> LedgerEffect | None:
    effect = None
    if card.kind == "memory":
        card.result = await approve_memory(session, scope, card)
    else:
        receipt = await execute_action(session, scope.store, scope.user, card.kind, card.payload)
        card.result = receipt["result"]
        card.preview = card.preview | {"evidence": receipt["evidence"]}
        if card.kind in ("ledger_save", "ledger_delete"):
            effect = LedgerEffect(
                FrozenWeatherLocation.from_store(scope.store),
                date.fromisoformat(card.payload["date"]) if card.kind == "ledger_delete" else None,
            )
    card.status = "done"
    card.processed_at = utc_now()
    if card.kind != "memory":
        session.add(
            AssistantOperation(
                id=card.id,
                thread_id=scope.thread.id,
                kind=card.kind,
                target=card.payload["target_key"],
                processed_at=card.processed_at,
            )
        )
    return effect


async def _transition(
    session: AsyncSession, scope: Scope, card: ActionCard, body: CardCommand
) -> LedgerEffect | None:
    if body.command == "skip":
        card.status = "skipped"
        card.processed_at = utc_now()
        card.result = "未保存此记忆。" if card.kind == "memory" else "本笔已跳过，未提交。"
        return None
    if card.kind != "memory" and not scope.store.is_active:
        raise HTTPException(403, "该门店已归档，不能提交业务操作。")
    if body.command in ("edit", "refresh"):
        if card.kind == "memory":
            raise HTTPException(422, "请重新提出记忆建议。")
        draft = await revise_action(
            session, scope.store, scope.user, card.kind, card.payload, body.fields
        )
        _update_preview(card, draft)
        return None

    review = card.kind == "ledger_delete" or card.preview.get("requires_review")
    if body.command == "review_delete":
        if not review or card.status != "pending":
            raise HTTPException(422, "本操作无需重复审核。")
        card.status = "delete_review"
        return None
    if body.command != "confirm" or card.status != ("delete_review" if review else "pending"):
        raise HTTPException(422, "请先补全并核对这笔操作，必要时再次确认。")
    return await _accept(session, scope, card)


async def decide(
    session: AsyncSession, owner: Owner, card_id: str, body: CardCommand
) -> LedgerEffect | None:
    conflict = None
    effect = None
    async with sqlite_short_write(session):
        scope = await scope_for(session, owner, body.epoch)
        card = await session.scalar(
            select(ActionCard)
            .join(AssistantTurn)
            .where(
                AssistantTurn.thread_id == scope.thread.id,
                AssistantTurn.status == "done",
                ActionCard.id == card_id,
            )
            .execution_options(populate_existing=True)
        )
        if not card or disabled(scope.store).intersection(card.payload.get("sensitive", [])):
            raise HTTPException(404, "当前门店没有可用的这笔操作。")
        if card.version == body.version + 1 and (card.status, body.command) in {
            ("done", "confirm"),
            ("skipped", "skip"),
            ("delete_review", "review_delete"),
        }:
            return None  # The original receipt is already durable, including after reconnect.
        if card.version != body.version or card.status in TERMINAL_CARDS:
            raise HTTPException(409, "这笔操作已更新，请核对最新状态。")
        if card.status == "stale" and body.command not in ("refresh", "skip"):
            raise HTTPException(409, "请先刷新草稿，核对最新数据。")
        try:
            # Roll back all business changes on conflict, but keep a durable indication
            # to both devices that a fresh preview is needed.
            async with session.begin_nested():
                effect = await _transition(session, scope, card, body)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            await session.refresh(card)
            card.status = (
                "expired" if card.kind == "memory" or body.command == "refresh" else "stale"
            )
            detail = exc.detail if isinstance(exc.detail, str) else "原记录已变化，请刷新草稿。"
            card.result = detail
            conflict = HTTPException(409, detail)
        card.version += 1
    if conflict:
        raise conflict
    return effect
