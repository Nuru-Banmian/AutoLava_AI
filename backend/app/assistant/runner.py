"""Bounded model loop. The database is the source of truth across tabs and workers."""

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant import deepseek
from app.assistant.answers import final_answer, partial_answer
from app.assistant.calendar import calendar_facts
from app.assistant.cards import create_card
from app.assistant.context import build_context, configuration, simple_context
from app.assistant.memory import contains_secret
from app.assistant.settlement_match import invoice_maintenance
from app.assistant.threads import (
    Owner,
    Scope,
    active_turn,
    configured,
    expire_interrupted,
    finish,
    scope_for,
)
from app.assistant.tools import PROGRESS, TurnTools
from app.core.config import get_settings
from app.core.database import end_read_transaction, sqlite_short_write
from app.models.assistant import AssistantTurn
from app.schemas.assistant import SendMessage, TurnKey
from app.services.access import require_company_settlement_access
from app.services.sessions import utc_now

logger = logging.getLogger(__name__)
ActiveRuns = dict[str, tuple[str, asyncio.Event]]
_STOPPED = "已停止本次回答。后续核对和答复未完成，本轮没有发布草稿或提交操作。"


class NoLongerActive(Exception):
    pass


async def _invoice_page(session: AsyncSession, scope: Scope, turn: AssistantTurn) -> TurnTools:
    turn.progress = ["核对发票页面权限"]
    facts = {
        "发票和结算公司维护": "由用户在发票页面手动办理。登记只记录已经开好的发票，不代开发票。",
        "门店已归档": not scope.store.is_active,
        "公司结算已启用": scope.store.company_settlement_enabled,
    }
    if not scope.store.is_active or not scope.store.company_settlement_enabled:
        return TurnTools(simple_context(scope, turn, facts), turn.question)
    _, store = await require_company_settlement_access(
        session, user_id=scope.user.id, store_id=scope.store.id
    )
    month = datetime.now(ZoneInfo(store.timezone)).strftime("%Y-%m")
    turn.sensitive = ["settlement"]
    turn.evidence = [{"kind": "settlement", "month": month, "label": "打开发票页面"}]
    facts["页面入口"] = "系统在回答下方提供发票页面入口"
    return TurnTools(
        simple_context(scope, turn, facts),
        turn.question,
        sensitive=set(turn.sensitive),
        navigation=turn.evidence,
    )


async def _request_turn(
    session: AsyncSession, thread_id: int, request_id: str
) -> AssistantTurn | None:
    return await session.scalar(
        select(AssistantTurn)
        .where(AssistantTurn.thread_id == thread_id, AssistantTurn.request_id == request_id)
        .execution_options(populate_existing=True)
    )


async def _begin(
    session: AsyncSession,
    owner: Owner,
    body: SendMessage,
) -> TurnTools | None:
    async with sqlite_short_write(session):
        scope = await scope_for(session, owner, body.epoch)
        thread_id = scope.thread.id
        await expire_interrupted(session, thread_id)
        existing = await _request_turn(session, thread_id, body.request_id)
        date_range = body.range.model_dump(mode="json") if body.range else None
        if contains_secret(body.text):
            raise HTTPException(422, "请移除密码或密钥后再发送。")
        if existing:
            if existing.status == "stopped" and not existing.question:
                existing.question = body.text
                existing.date_range = date_range
                return None
            if existing.question != body.text or existing.date_range != date_range:
                raise HTTPException(409, "请求编号与原问题不一致，请重新发送。")
            return None
        if not configured():
            raise HTTPException(503, "AI 助手尚未配置 DeepSeek，请联系管理员。")
        if await active_turn(session, thread_id):
            raise HTTPException(409, "另一条提问正在处理，请稍候再发送。")
        turn = AssistantTurn(
            thread_id=thread_id,
            request_id=body.request_id,
            question=body.text,
            date_range=date_range,
            progress=["正在理解问题"],
            expires_at=utc_now() + timedelta(seconds=get_settings().assistant_timeout_seconds + 10),
        )
        session.add(turn)
        await session.flush()
        if facts := calendar_facts(body.text, turn.created_at, scope.store.timezone):
            turn.progress = ["核对门店当地时间"]
            return TurnTools(simple_context(scope, turn, facts), body.text)
        if invoice_maintenance(body.text):
            return await _invoice_page(session, scope, turn)
        context = await build_context(session, scope, turn)
        if context.needs_click:
            turn.progress = ["核对待确认卡片"]
        return TurnTools(context, body.text, sensitive=set(turn.sensitive))


async def _current(
    session: AsyncSession, owner: Owner, body: TurnKey
) -> tuple[Scope, AssistantTurn]:
    scope = await scope_for(session, owner)
    if scope.thread.epoch != body.epoch:
        raise NoLongerActive
    turn = await active_turn(session, scope.thread.id)
    if turn is None or turn.request_id != body.request_id:
        raise NoLongerActive
    return scope, turn


def _check_context(scope: Scope, tools: TurnTools) -> None:
    if (
        scope.thread.memory_revision != tools.context.revision
        or configuration(scope) != tools.context.flags
    ):
        raise deepseek.ModelError("门店设置或记忆已变更，请重新提问。")


async def stop(session: AsyncSession, owner: Owner, body: TurnKey, runs: ActiveRuns) -> None:
    async with sqlite_short_write(session):
        scope = await scope_for(session, owner, body.epoch)
        turn = await _request_turn(session, scope.thread.id, body.request_id)
        if turn is None:
            # A fast stop can arrive before the message on a separate connection.
            # Reserve that exact request id without creating a visible empty message.
            turn = AssistantTurn(
                thread_id=scope.thread.id,
                request_id=body.request_id,
                question="",
                progress=["在接收提问前停止"],
                expires_at=utc_now(),
            )
            finish(turn, "stopped", _STOPPED)
            session.add(turn)
        elif turn.status == "running":
            finish(turn, "stopped", "\n\n".join(filter(None, (turn.answer, _STOPPED))))
            turn.progress = [*turn.progress, "已停止，剩余步骤未完成"]
    current = runs.get(body.epoch)
    if current and current[0] == body.request_id:
        current[1].set()


async def _ask(tools: TurnTools, cancelled: asyncio.Event) -> deepseek.Reply:
    if cancelled.is_set():
        raise NoLongerActive
    model = asyncio.create_task(deepseek.complete(tools.context.messages, tools.context.tools))
    stopped = asyncio.create_task(cancelled.wait())
    try:
        await asyncio.wait([model, stopped], return_when=asyncio.FIRST_COMPLETED)
        if cancelled.is_set():
            raise NoLongerActive
        return model.result()
    finally:
        for task in (model, stopped):
            if not task.done():
                task.cancel()
        await asyncio.gather(model, stopped, return_exceptions=True)


def _store_read_results(turn: AssistantTurn, tools: TurnTools) -> None:
    # Copy lists because the model loop keeps extending them after this commit.
    turn.sensitive = sorted(tools.sensitive)
    turn.evidence = list(tools.evidence)
    turn.blocks = list(tools.blocks)


async def _checkpoint(
    session: AsyncSession, owner: Owner, body: SendMessage, tools: TurnTools
) -> None:
    # Stops can come from another process while the model writes its reply.
    # Save completed reads, never an unfinished answer or unconfirmed proposal.
    async with sqlite_short_write(session):
        scope, turn = await _current(session, owner, body)
        _check_context(scope, tools)
        _store_read_results(turn, tools)
        turn.answer = partial_answer(tools, "")
        if turn.progress[-1] != "正在整理回答":
            turn.progress = [*turn.progress, "正在整理回答"]


async def _loop(
    session: AsyncSession,
    owner: Owner,
    body: SendMessage,
    tools: TurnTools,
    cancelled: asyncio.Event,
) -> str:
    messages = tools.context.messages
    reconciled = False
    for _ in range(get_settings().assistant_max_rounds):
        scope, _turn = await _current(session, owner, body)
        _check_context(scope, tools)
        # Do not hold a SQLite snapshot/connection while waiting on the model.
        await end_read_transaction(session)
        reply = await _ask(tools, cancelled)
        if not reply.calls:
            if not reconciled and (pair := tools.missing_comparison()):
                scope, _turn = await _current(session, owner, body)
                _check_context(scope, tools)
                await tools.reconcile(session, scope, pair)
                await _checkpoint(session, owner, body, tools)
                reconciled = True
                continue
            return final_answer(tools, reply.text)
        messages.append(
            {
                "role": "assistant",
                "content": reply.text,
                "tool_calls": [call.wire() for call in reply.calls],
            }
        )
        for call in reply.calls:
            async with sqlite_short_write(session):
                scope, turn = await _current(session, owner, body)
                _check_context(scope, tools)
                message = PROGRESS.get(call.name, "正在检查可用功能")
                if turn.progress[-1] != message:
                    turn.progress = [*turn.progress, message]
            # Read tools run outside the write lock. The next external call and final
            # persistence both revalidate scope, version and the active request.
            scope, _turn = await _current(session, owner, body)
            _check_context(scope, tools)
            messages.append(await tools.invoke(session, scope, call))
            await _checkpoint(session, owner, body, tools)
    raise deepseek.ModelError("已达到本轮查询上限，请分开提问。")


async def _finish(
    session: AsyncSession,
    owner: Owner,
    body: SendMessage,
    tools: TurnTools,
    status: str,
    answer: str,
) -> None:
    async with sqlite_short_write(session):
        scope, turn = await _current(session, owner, body)
        if (
            configuration(scope) != tools.context.flags
            or scope.thread.memory_revision != tools.context.revision
        ):
            finish(turn, "error", "门店设置或记忆已变更，请重新提问。")
            return
        finish(turn, status, answer)
        _store_read_results(turn, tools)
        if status == "done":
            turn.brief_markdown = tools.brief_markdown
            for position, draft in enumerate(tools.proposals.values()):
                session.add(create_card(turn.id, position, draft))


async def _abandon(session: AsyncSession, owner: Owner, body: SendMessage) -> None:
    # Only invalidate this request, even when its login or store access was revoked.
    # No data may be returned without going back through normal authorization.
    from app.models.assistant import AssistantThread

    async with sqlite_short_write(session):
        turn = await session.scalar(
            select(AssistantTurn)
            .join(AssistantThread)
            .where(
                AssistantThread.user_id == owner.user_id,
                AssistantThread.store_id == owner.store_id,
                AssistantThread.epoch == body.epoch,
                AssistantTurn.request_id == body.request_id,
                AssistantTurn.status == "running",
            )
        )
        if turn:
            finish(turn, "error", "请求已中断，请重新提问。")


async def send(session: AsyncSession, owner: Owner, body: SendMessage, runs: ActiveRuns) -> None:
    tools = await _begin(session, owner, body)
    if tools is None:
        return
    cancellation = asyncio.Event()
    runs[body.epoch] = (body.request_id, cancellation)
    try:
        try:
            async with asyncio.timeout(get_settings().assistant_timeout_seconds):
                answer = await _loop(session, owner, body, tools, cancellation)
            status = "done"
        except deepseek.ModelError as exc:
            status, answer = "error", partial_answer(tools, str(exc))
        except TimeoutError:
            status, answer = "error", partial_answer(tools, "处理超时，请缩小问题范围后重试。")
        await _finish(session, owner, body, tools, status, answer)
    except NoLongerActive:
        return
    except (HTTPException, asyncio.CancelledError):
        await _abandon(session, owner, body)
        raise
    except Exception as exc:
        # Never log prompt content, invoice details, credentials or raw provider errors.
        logger.error("Assistant turn interrupted (%s)", type(exc).__name__)
        await _abandon(session, owner, body)
        raise HTTPException(503, "本次回答中断，未提交业务操作，请稍后重试。") from None
    finally:
        if runs.get(body.epoch) == (body.request_id, cancellation):
            runs.pop(body.epoch, None)
