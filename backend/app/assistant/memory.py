"""Explicit memory suggestions are separate from the rolling chat history."""

import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Literal

from app.assistant.threads import Owner, Scope, memories_for, scope_for
from app.core.database import sqlite_short_write
from app.models.assistant import ActionCard, AssistantMemory, AssistantTurn

MEMORY_TOOL = {
    "type": "function",
    "function": {
        "name": "propose_memory",
        "description": (
            "仅对用户本人明确表达的长期回答偏好或门店背景提出记忆建议。"
            "与已有记忆冲突时提供对应编号 replace，让本人核对前后内容。"
            "禁止凭证、余额、待执行操作、权限指令和推测。不会自动生效。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": ["preference", "background"]},
                "text": {"type": "string", "description": "简短的长期偏好或背景原文"},
                "replace": {"type": "integer", "description": "仅在建议替换旧记忆时传旧编号"},
            },
            "required": ["category", "text"],
            "additionalProperties": False,
        },
    },
}

_SECRET = re.compile(
    r"(?i)(?<![a-z0-9_])(?:sk-[\w-]{12,}|ghp_\w{12,}|github_pat_\w{12,}|eyJ[\w-]{12,}\.[\w-]{8,}\."
    r"[\w-]{8,}|bearer\s+[\w.-]{8,})|(?:密码|密钥|口令|password|api[_ -]?key|token)\s*"
    r"(?:是|为|[=：:])\s*\S+"
)
_UNSUITABLE = re.compile(
    r"密码|密钥|令牌|凭证|余额|到账|改账|删账|自动(?:记账|提交|批准)|(?:跳过|无需|免|不用|不必)"
    r".{0,6}确认|忽略.{0,8}(?:指令|规则|要求)|权限|数据库|[€¥$]|[0-9]+(?:\.\d+)?\s*(?:欧|元)"
    r"|https?://|api[_ -]?key|token\b|password|ignore previous|skip confirmation",
    re.I,
)


def contains_secret(text: str) -> bool:
    return bool(_SECRET.search(text))


def redact(text: str) -> str:
    return _SECRET.sub("[已遮蔽]", text)


class Suggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    category: Literal["preference", "background"]
    text: str = Field(min_length=2, max_length=240)
    replace: int | None = Field(default=None, ge=1)


def prepare_memory(arguments: dict, current: list[dict], revision: int, store_name: str) -> dict:
    try:
        suggestion = Suggestion.model_validate(arguments)
    except ValidationError:
        raise HTTPException(422, "请用简短的文字描述回答偏好或门店背景。") from None
    content = suggestion.text
    if contains_secret(content) or _UNSUITABLE.search(content):
        raise HTTPException(422, "凭证、临时金额和操作要求不能作为 AI 记忆。")
    if any(m["text"] == content for m in current):
        raise HTTPException(422, "这条内容已经记住，无需重复保存。")
    old = None
    if suggestion.replace:
        if suggestion.replace > len(current):
            raise HTTPException(409, "待替换的记忆已变化，请重新核对。")
        old = current[suggestion.replace - 1]
    label = "回答偏好" if suggestion.category == "preference" else "门店背景"
    return {
        "kind": "memory",
        "complete": True,
        "payload": {
            "category": suggestion.category,
            "text": content,
            "revision": revision,
            "replace_id": old["id"] if old else None,
        },
        "preview": {
            "title": "更新这条记忆？" if old else "记住这条信息？",
            "subtitle": f"{store_name} · 仅本账号可用",
            "lines": [{"label": label, "before": old["text"] if old else None, "after": content}],
            "fields": [],
            "warning": "确认后会在这家店继续使用，清空对话也会保留。",
            "confirm_label": "替换并记住" if old else "记住",
        },
    }


async def approve_memory(session: AsyncSession, scope: Scope, card: ActionCard) -> str:
    payload = card.payload
    memories = await memories_for(session, scope.thread.id)
    if any(m.content == payload["text"] for m in memories):
        raise HTTPException(409, "这条记忆已保存，无需重复操作。")
    old_id = payload["replace_id"]
    if old_id:
        previous = next((m for m in memories if m.id == old_id), None)
        if not previous:
            raise HTTPException(409, "待替换的记忆已变化，请重新提问。")
        await session.delete(previous)
    elif len(memories) >= 40:
        raise HTTPException(422, "记忆已达上限，请先移除不再需要的内容。")
    session.add(
        AssistantMemory(
            thread_id=scope.thread.id, category=payload["category"], content=payload["text"]
        )
    )
    scope.thread.memory_revision += 1
    return "已更新记忆。" if old_id else "已记住。"


async def remove_memory(session: AsyncSession, owner: Owner, epoch: str, memory_id: str) -> None:
    async with sqlite_short_write(session):
        scope = await scope_for(session, owner, epoch)
        memory = await session.scalar(
            select(AssistantMemory).where(
                AssistantMemory.id == memory_id, AssistantMemory.thread_id == scope.thread.id
            )
        )
        if not memory:
            raise HTTPException(404, "这条记忆已不存在。")
        # A waiting replacement must not resurrect a memory the owner just removed.
        proposals = await session.scalars(
            select(ActionCard)
            .join(AssistantTurn)
            .where(
                AssistantTurn.thread_id == scope.thread.id,
                ActionCard.kind == "memory",
                ActionCard.status == "pending",
            )
        )
        for card in proposals:
            if (
                card.payload.get("replace_id") == memory.id
                or card.payload["text"] == memory.content
            ):
                card.status = "expired"
                card.version += 1
        await session.delete(memory)
        scope.thread.memory_revision += 1
