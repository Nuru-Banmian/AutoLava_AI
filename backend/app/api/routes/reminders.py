from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import Session, StoreAccess, require_capability, require_store_access
from app.core.database import sqlite_short_write
from app.services.access import require_fresh_store_access
from app.services.reminders import Reminder, list_reminders, set_ignored

router = APIRouter(
    prefix="/dashboard/{store_id}/reminders",
    tags=["dashboard"],
    dependencies=[Depends(require_capability("ledger.view"))],
)


class ReminderChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(
        max_length=48, pattern=r"^((missing|unreported):\d{4}-\d\d-\d\d|invoice:[a-f0-9]{32})$"
    )
    ignored: bool = Field(strict=True)


@router.get("")
async def get_reminders(
    session: Session, access: StoreAccess = Depends(require_store_access)
) -> list[Reminder]:
    return await list_reminders(session, access.store, access.user.id)


@router.put("", status_code=204)
async def update_reminder(
    choice: ReminderChoice, session: Session, access: StoreAccess = Depends(require_store_access)
) -> None:
    user_id, store_id = access.user.id, access.store.id
    async with sqlite_short_write(session):
        _, store = await require_fresh_store_access(
            session, user_id=user_id, store_id=store_id, capability="ledger.view"
        )
        if choice.key.startswith("invoice:") and not store.company_settlement_enabled:
            raise HTTPException(403, "当前门店未启用公司结算")
        await set_ignored(session, store, user_id, choice.key, choice.ignored)
