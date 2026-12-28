from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import Store
from app.models.ledger import StoreDailyRecord as Ledger
from app.models.operations import IgnoredReminder
from app.models.settlement import SettlementRecord as Invoice


class Reminder(BaseModel):
    key: str
    kind: Literal["missing", "unreported", "invoice"]
    date: date
    ignored: bool
    company: str | None = None
    amount: int | None = None
    invoice_id: int | None = None


def local_today(store: Store) -> date:
    return datetime.now(ZoneInfo(store.timezone)).date()


async def ledger_items(session: AsyncSession, store: Store) -> dict[str, date]:
    today = local_today(store)
    first = await session.scalar(select(func.min(Ledger.date)).where(Ledger.store_id == store.id))
    if first is None or first >= today:
        return {}
    start = max(first, today - timedelta(days=30))
    records = dict(
        (
            await session.execute(
                select(Ledger.date, Ledger.is_open).where(
                    Ledger.store_id == store.id, Ledger.date >= start, Ledger.date < today
                )
            )
        ).all()
    )
    result = {}
    for offset in range(1, (today - start).days + 1):
        day = today - timedelta(days=offset)
        if day not in records:
            result[f"missing:{day}"] = day
        elif records[day] == "未统计":
            result[f"unreported:{day}"] = day
    return result


async def list_reminders(session: AsyncSession, store: Store, user_id: int) -> list[Reminder]:
    hidden = set(
        await session.scalars(
            select(IgnoredReminder.item_key).where(
                IgnoredReminder.user_id == user_id, IgnoredReminder.store_id == store.id
            )
        )
    )
    items = [
        Reminder(
            key=key,
            kind="missing" if key.startswith("missing:") else "unreported",
            date=day,
            ignored=key in hidden,
        )
        for key, day in (await ledger_items(session, store)).items()
    ]
    if store.company_settlement_enabled:
        invoices = await session.scalars(
            select(Invoice)
            .where(Invoice.store_id == store.id, Invoice.status == "pending")
            .order_by(Invoice.opening_month, Invoice.id)
        )
        for invoice in invoices:
            key = f"invoice:{invoice.reminder_identity}"
            items.append(
                Reminder(
                    key=key,
                    kind="invoice",
                    date=invoice.opening_month,
                    company=invoice.company_name,
                    amount=invoice.amount,
                    invoice_id=invoice.id,
                    ignored=key in hidden,
                )
            )
    return items


async def set_ignored(
    session: AsyncSession, store: Store, user_id: int, key: str, ignored: bool
) -> None:
    if not ignored:
        # An item can be resolved while the restore dialog is open.
        await session.execute(
            delete(IgnoredReminder).where(
                IgnoredReminder.user_id == user_id,
                IgnoredReminder.store_id == store.id,
                IgnoredReminder.item_key == key,
            )
        )
        return

    invoice_id = None
    if key.startswith("invoice:"):
        invoice_id = await session.scalar(
            select(Invoice.id).where(
                Invoice.store_id == store.id,
                Invoice.status == "pending",
                Invoice.reminder_identity == key.removeprefix("invoice:"),
            )
        )
        current = invoice_id is not None
    else:
        current = key in await ledger_items(session, store)
    if not current:
        raise HTTPException(409, "提醒已变化，请刷新后重试")
    await session.execute(
        insert(IgnoredReminder)
        .values(user_id=user_id, store_id=store.id, item_key=key, settlement_id=invoice_id)
        .on_conflict_do_nothing()
    )
