"""Chat and explicit human decisions use separate authenticated endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.deps import Session, require_admin
from app.api.routes.ledger import _safely_refresh_briefing
from app.assistant.cards import decide
from app.assistant.memory import remove_memory
from app.assistant.runner import send, stop
from app.assistant.threads import Owner, open_thread, read_thread, reset_thread
from app.models.identity import User
from app.schemas.assistant import AssistantThreadView, CardCommand, EpochBody, SendMessage, TurnKey

router = APIRouter(prefix="/assistant/{store_id}", tags=["assistant"])


async def current_owner(
    store_id: int, user: Annotated[User, Depends(require_admin)], response: Response
) -> Owner:
    response.headers["Cache-Control"] = "private, no-store"
    return Owner(user_id=user.id, store_id=store_id)


CurrentOwner = Annotated[Owner, Depends(current_owner)]


@router.get("")
async def assistant_history(
    session: Session,
    owner: CurrentOwner,
    limit: Annotated[int, Query(ge=2, le=200)] = 40,
    before: Annotated[str | None, Query(max_length=100)] = None,
) -> AssistantThreadView:
    await open_thread(session, owner)
    return await read_thread(session, owner, limit=limit, before=before)


@router.post("/messages")
async def send_assistant_message(
    session: Session, owner: CurrentOwner, body: SendMessage, request: Request
) -> AssistantThreadView:
    await send(session, owner, body, request.app.state.assistant_runs)
    return await read_thread(session, owner)


@router.post("/stop")
async def stop_assistant_message(
    session: Session, owner: CurrentOwner, body: TurnKey, request: Request
) -> AssistantThreadView:
    await stop(session, owner, body, request.app.state.assistant_runs)
    return await read_thread(session, owner)


@router.post("/clear")
async def clear_assistant_history(
    session: Session, owner: CurrentOwner, body: EpochBody, request: Request
) -> AssistantThreadView:
    await reset_thread(session, owner, body.epoch)
    pending = request.app.state.assistant_runs.get(body.epoch)
    if pending:
        pending[1].set()
    return await read_thread(session, owner)


@router.post("/cards/{card_id}")
async def decide_assistant_card(
    session: Session, owner: CurrentOwner, body: CardCommand, card_id: str, request: Request
) -> AssistantThreadView:
    effect = await decide(session, owner, card_id, body)
    if effect:
        if effect.deleted_on:
            await _safely_refresh_briefing(
                request,
                session,
                actor_id=owner.user_id,
                store_id=owner.store_id,
                location=effect.location,
                capability="ledger.delete",
                record_date=effect.deleted_on,
                weather_overrides={effect.deleted_on: "天气暂时不可用"},
            )
        else:
            request.app.state.pending_weather_refresh.wake()
    return await read_thread(session, owner)


@router.post("/memories/{memory_id}/remove")
async def remove_assistant_memory(
    session: Session,
    owner: CurrentOwner,
    body: EpochBody,
    memory_id: str,
) -> AssistantThreadView:
    await remove_memory(session, owner, body.epoch, memory_id)
    return await read_thread(session, owner)
