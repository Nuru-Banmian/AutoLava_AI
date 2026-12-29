"""Business action boundary. Only the versioned, human-confirmed route calls execute_action."""

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.action_inputs import (
    ACTION_GUIDE,
    ACTION_TOOLS,
    merge_ledger_arguments,
    parse_arguments,
)
from app.assistant.action_ledger import build_ledger, execute_ledger, ledger_inputs
from app.assistant.action_settlement import build_settlement, execute_settlement
from app.models.identity import Store, User
from app.services.access import require_fresh_store_access
from app.services.owner import is_administrator

__all__ = [
    "ACTION_GUIDE",
    "ACTION_TOOLS",
    "execute_action",
    "merge_ledger_arguments",
    "prepare_action",
    "revise_action",
]


async def _authorize(
    session: AsyncSession, store: Store, user: User, kind: str, payload: dict | None = None
) -> Store:
    if kind not in {"ledger_save", "ledger_delete", "settlement_confirm", "settlement_revoke"}:
        raise HTTPException(422, "不支持该草稿操作")
    if payload is not None and (
        payload.get("store_id") != store.id
        or payload.get("actor_id") != user.id
        or payload.get("kind") != kind
    ):
        raise HTTPException(403, "无法访问这份草稿")
    actor, fresh = await require_fresh_store_access(
        session,
        user_id=user.id,
        store_id=store.id,
        capability="ledger.delete" if kind == "ledger_delete" else "ledger.edit",
    )
    if not is_administrator(actor):
        raise HTTPException(403, "仅限管理员使用 AI 助手")
    if kind.startswith("settlement_") and not fresh.company_settlement_enabled:
        raise HTTPException(403, "当前门店未启用公司结算")
    if payload and "wash" in payload["sensitive"] and not fresh.wash_count_enabled:
        raise HTTPException(403, "门店设置已变更，请重新准备草稿")
    return fresh


def _bind(action: dict, store: Store, user: User) -> dict:
    action["payload"].update(
        kind=action["kind"],
        actor_id=user.id,
        store_id=store.id,
        editable=[field["key"] for field in action["preview"]["fields"]],
    )
    return action


async def prepare_action(
    session: AsyncSession, store: Store, user: User, name: str, arguments: dict
) -> dict:
    data = parse_arguments(name, arguments)
    kind = name.removeprefix("prepare_")
    store = await _authorize(session, store, user, kind)
    if kind.startswith("ledger_"):
        action = await build_ledger(session, store, kind, ledger_inputs(data))
    else:
        action = await build_settlement(session, store, kind, data)
    return _bind(action, store, user)


async def revise_action(
    session: AsyncSession,
    store: Store,
    user: User,
    kind: str,
    payload: dict,
    fields: dict[str, str],
) -> dict:
    store = await _authorize(session, store, user, kind, payload)
    if not isinstance(fields, dict) or any(
        key not in payload["editable"] or not isinstance(value, str)
        for key, value in fields.items()
    ):
        raise HTTPException(422, "请仅修改这份草稿中列出的可编辑字段")
    if kind.startswith("ledger_"):
        if fields.get("is_open") in ("休息", "未统计") and any(
            value and (fields["is_open"] == "未统计" or value != "0")
            for key, value in fields.items()
            if key in {"daily_revenue", "wash_count"} or key.startswith("item_")
        ):
            raise HTTPException(422, "请先核对营业状态和经营数值")
        action = await build_ledger(
            session, store, kind, payload["inputs"] | fields, previous=payload, refresh=not fields
        )
    else:
        action = await build_settlement(
            session, store, kind, payload["match"], previous=payload, choice=fields.get("record_id")
        )
    return _bind(action, store, user)


async def execute_action(
    session: AsyncSession, store: Store, user: User, kind: str, payload: dict
) -> dict:
    """Called inside sqlite_short_write alongside the card version check and durable receipt."""
    store = await _authorize(session, store, user, kind, payload)
    if kind.startswith("ledger_"):
        return await execute_ledger(session, store, user, kind, payload)
    return await execute_settlement(session, store, user, kind, payload)
