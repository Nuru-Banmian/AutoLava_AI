from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import sqlite_short_write
from app.events.ledger import LedgerChanged
from app.models.identity import Store
from app.models.ledger import (
    DailyIncomeItem,
    IncomeCategory,
    LedgerBookkeepingEvent,
    StoreDailyRecord,
)
from app.models.operations import UTC_TIMESTAMP_CONTRACT
from app.services.access import require_fresh_store_access
from app.services.income_config import IncomeConfigService
from app.services.record_payload import record_payload
from app.services.weather import RECORD_WEATHER_VALUES, is_legacy_weather

_MAX_MONEY = 9_999_999_999


@dataclass(frozen=True)
class _IncomeItemSnapshot:
    category_name: str
    include_in_total: bool
    sort_order: int


@dataclass(frozen=True)
class LedgerWriteResult:
    record: StoreDailyRecord
    created: bool
    event: LedgerChanged

    def __iter__(self):
        yield self.record
        yield self.created


class LedgerService:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _check_expected(record: StoreDailyRecord | None, identity: str | None, revision: int | None) -> None:
        if record is None and identity is None and revision is None:
            return
        if record is not None and record.identity == identity and record.revision == revision:
            return
        raise HTTPException(409, {
            "code": "ledger_revision_conflict",
            "message": "每日台账已变化，请核对最新记录后重新操作",
            "current": jsonable_encoder(record_payload(record)) if record is not None else None,
        })

    @staticmethod
    def _local_today(store: Store) -> date:
        return datetime.now(ZoneInfo(store.timezone)).date()

    async def _find_record(
        self, *, store_id: int, record_date: date
    ) -> StoreDailyRecord | None:
        return await self.session.scalar(
            select(StoreDailyRecord)
            .where(
                StoreDailyRecord.store_id == store_id,
                StoreDailyRecord.date == record_date,
            )
            .options(selectinload(StoreDailyRecord.items))
            .execution_options(populate_existing=True)
        )

    async def _active_categories(self, *, store_id: int) -> list[IncomeCategory]:
        return list(
            await self.session.scalars(
                select(IncomeCategory)
                .where(
                    IncomeCategory.store_id == store_id,
                    IncomeCategory.archived_at.is_(None),
                    IncomeCategory.is_active.is_(True),
                )
                .order_by(IncomeCategory.sort_order, IncomeCategory.id)
                .execution_options(populate_existing=True)
            )
        )

    async def get(self, *, store: Store, record_date: date) -> StoreDailyRecord:
        record = await self._find_record(store_id=store.id, record_date=record_date)
        if record is None:
            raise HTTPException(404, "Record not found")
        return record

    async def recent(self, *, store: Store, days: int = 7) -> list[StoreDailyRecord]:
        today = self._local_today(store)
        first_date = today - timedelta(days=days - 1)
        records = await self.session.scalars(
            select(StoreDailyRecord)
            .where(
                StoreDailyRecord.store_id == store.id,
                StoreDailyRecord.date >= first_date,
                StoreDailyRecord.date <= today,
            )
            .options(selectinload(StoreDailyRecord.items))
            .order_by(StoreDailyRecord.date.desc(), StoreDailyRecord.id.desc())
        )
        return list(records)

    async def form_config(self, *, store: Store, record_date: date) -> dict[str, Any]:
        _, config = await self.form_state(store=store, record_date=record_date)
        return config

    async def form_state(
        self, *, store: Store, record_date: date
    ) -> tuple[StoreDailyRecord | None, dict[str, Any]]:
        """Read the record and derive its form from the same historical snapshots."""
        record = await self._find_record(store_id=store.id, record_date=record_date)
        if record is not None:
            items = [
                {
                    "category_id": item.category_id,
                    "name": item.category_name,
                    "include_in_total": item.include_in_total,
                    "is_active": True,
                    "sort_order": item.sort_order,
                }
                for item in record.items
            ]
            recorded_ids = {item["category_id"] for item in items}
            items.extend(
                {
                    "category_id": category.id,
                    "name": category.name,
                    "include_in_total": category.include_in_total,
                    "is_active": True,
                    "sort_order": category.sort_order,
                }
                for category in await self._active_categories(store_id=store.id)
                if category.id not in recorded_ids
            )
            return record, {
                "store_id": store.id,
                "config_revision": store.income_config_revision,
                "identity": record.identity,
                "revision": record.revision,
                "enabled": record.income_mode == "composed",
                "items": sorted(
                    items, key=lambda item: (item["sort_order"], item["category_id"])
                ),
            }
        categories = list(
            await self.session.scalars(
                select(IncomeCategory)
                .where(
                    IncomeCategory.store_id == store.id,
                    IncomeCategory.archived_at.is_(None),
                )
                .order_by(IncomeCategory.sort_order, IncomeCategory.id)
                .execution_options(populate_existing=True)
            )
        )
        return record, {
            "store_id": store.id,
            "config_revision": store.income_config_revision,
            "identity": None,
            "revision": None,
            "enabled": store.income_items_enabled,
            "items": [
                {
                    "category_id": item.id,
                    "name": item.name,
                    "include_in_total": item.include_in_total,
                    "is_active": item.is_active,
                    "sort_order": item.sort_order,
                }
                for item in categories
            ],
        }

    @staticmethod
    def _amount(value: Any, *, field: str, rest_day: bool) -> int:
        if type(value) is not int or not 0 <= value <= _MAX_MONEY:
            raise HTTPException(
                422, f"{field} must be an integer between 0 and {_MAX_MONEY}"
            )
        return 0 if rest_day else value

    async def _upsert_locked(
        self,
        *,
        store: Store,
        record_date: date,
        payload: dict[str, Any],
        actor_id: int,
    ) -> tuple[bool, int, date]:
        record = await self._find_record(store_id=store.id, record_date=record_date)
        if payload["expected_config_revision"] != store.income_config_revision:
            raise HTTPException(409, {
                "code": "income_config_revision_conflict",
                "message": "收入配置已变化，请核对最新配置和记录后重试",
                "current_config": jsonable_encoder(await IncomeConfigService(self.session).current(store.id)),
                "current_record": jsonable_encoder(record_payload(record)) if record is not None else None,
            })
        self._check_expected(record, payload["expected_identity"], payload["expected_revision"])
        if (
            payload["is_open"] == "未统计"
            and record is not None
            and record.is_open != "未统计"
            and not payload.get("confirm_clear_values", False)
        ):
            raise HTTPException(409, {
                "code": "clear_values_confirmation_required",
                "message": "改为未统计将清除金额、洗车数量和分类明细，请核对后确认",
                "current": jsonable_encoder(record_payload(record)),
            })
        created = record is None
        if record is not None and is_legacy_weather(record.weather) and "weather" not in payload and payload["is_open"] != "未统计":
            raise HTTPException(422, "Historical weather must be corrected or cleared")
        income_mode = (
            "composed" if store.income_items_enabled else "legacy_total"
        ) if record is None else record.income_mode
        rest_day = payload["is_open"] == "休息"
        unreported = payload["is_open"] == "未统计"
        if (
            record is not None and record.is_open == "未统计"
            and payload["is_open"] in {"营业", "提前休息"}
            and store.wash_count_enabled and payload.get("wash_count") is None
        ):
            raise HTTPException(422, "切回经营状态需要重新填写洗车数量；已知零请明确填写 0")
        items = payload.get("items", [])
        category_ids = [item["category_id"] for item in items]
        if len(category_ids) != len(set(category_ids)):
            raise HTTPException(422, "Duplicate income categories are not allowed")

        snapshots: dict[int, _IncomeItemSnapshot] = {}
        item_values: list[tuple[int, int]] = []
        if unreported:
            if payload.get("daily_revenue") is not None or payload.get("wash_count") is not None or items:
                raise HTTPException(422, "未统计不能提交金额、洗车数量或收入分类明细")
            daily_revenue = None
        elif income_mode == "legacy_total":
            if items:
                raise HTTPException(422, "Total revenue mode does not accept income items")
            if payload.get("daily_revenue") is None:
                raise HTTPException(422, "Daily revenue is required")
            daily_revenue = self._amount(
                payload["daily_revenue"], field="Daily revenue", rest_day=rest_day
            )
        else:
            if payload.get("daily_revenue") is not None:
                raise HTTPException(422, "Composed revenue mode does not accept daily revenue")
            if record is None:
                categories = await self._active_categories(store_id=store.id)
                snapshots = {
                    category.id: _IncomeItemSnapshot(
                        category_name=category.name,
                        include_in_total=category.include_in_total,
                        sort_order=category.sort_order,
                    )
                    for category in categories
                }
            else:
                snapshots = {
                    item.category_id: _IncomeItemSnapshot(
                        category_name=item.category_name,
                        include_in_total=item.include_in_total,
                        sort_order=item.sort_order,
                    )
                    for item in record.items
                }
                for category in await self._active_categories(store_id=store.id):
                    snapshots.setdefault(
                        category.id,
                        _IncomeItemSnapshot(
                            category_name=category.name,
                            include_in_total=category.include_in_total,
                            sort_order=category.sort_order,
                        ),
                    )
            if set(category_ids) != set(snapshots) or len(items) != len(snapshots):
                raise HTTPException(
                    422, "Every active income item must be provided exactly once"
                )
            item_values = [
                (
                    item["category_id"],
                    self._amount(
                        item["amount"], field="Income amount", rest_day=rest_day
                    ),
                )
                for item in items
            ]
            daily_revenue = sum(
                amount
                for category_id, amount in item_values
                if snapshots[category_id].include_in_total
            )
            if daily_revenue > _MAX_MONEY:
                raise HTTPException(422, "Daily revenue exceeds integer capacity")

        if record is None:
            record = StoreDailyRecord(
                store_id=store.id,
                date=record_date,
                created_by=actor_id,
                updated_by=actor_id,
                income_mode=income_mode,
            )
            self.session.add(record)
        else:
            record.updated_by = actor_id
            record.revision += 1
            record.items.clear()
            await self.session.flush()

        record.is_open = payload["is_open"]
        record.daily_revenue = daily_revenue
        if unreported:
            record.wash_count = None
        elif rest_day:
            record.wash_count = 0
        elif store.wash_count_enabled:
            submitted_wash_count = payload.get("wash_count")
            record.wash_count = (
                0 if created and "wash_count" not in payload else submitted_wash_count
            )
        elif created:
            record.wash_count = None
        previous_weather = record.weather
        previous_edited = record.weather_edited
        if "weather" in payload or created:
            record.weather = payload.get("weather")
        record.weather_edited = (
            previous_edited
            or payload.get("weather_edited", False)
            or (
                not created
                and "weather" in payload
                and (record.weather is None or record.weather != previous_weather)
            )
        )
        # This is committed with the ledger write, including historical dates.
        # A cancelled process can discover the work again after restart.
        record.weather_refresh_due_at = datetime.now(UTC).replace(tzinfo=None)
        record.weather_refresh_finished = record.weather_edited
        for field in (
            "weather_auto",
            "weather_code",
            "temperature_max",
            "temperature_min",
            "precipitation",
        ):
            if field in payload:
                setattr(record, field, payload[field])
        if not record.weather_edited and not record.weather and record.weather_auto in RECORD_WEATHER_VALUES:
            record.weather = record.weather_auto
        if created or "activity" in payload:
            record.activity = payload.get("activity")
        if "scanned" in payload:
            record.scanned = bool(payload["scanned"])
        record.items = [
            DailyIncomeItem(
                category_id=category_id,
                category_name=snapshots[category_id].category_name,
                include_in_total=snapshots[category_id].include_in_total,
                sort_order=snapshots[category_id].sort_order,
                amount=amount,
            )
            for category_id, amount in item_values
        ]
        await self.session.flush()
        self.session.add(
            LedgerBookkeepingEvent(
                store_id=store.id,
                record_id=record.id,
                actor_id=actor_id,
                action="created" if created else "updated",
                occurred_at=datetime.now(UTC).replace(tzinfo=None),
                timestamp_contract=UTC_TIMESTAMP_CONTRACT,
            )
        )
        return created, record.id, record.date

    async def upsert_in_transaction(
        self,
        *,
        store_id: int,
        record_date: date,
        payload: dict[str, Any],
        actor_id: int,
    ) -> tuple[bool, int, date]:
        """Apply the ledger change inside the caller's sqlite_short_write."""
        _, fresh_store = await require_fresh_store_access(
            self.session, user_id=actor_id, store_id=store_id, capability="ledger.edit"
        )
        if record_date > self._local_today(fresh_store):
            raise HTTPException(422, "Future ledger dates are not allowed")
        return await self._upsert_locked(
            store=fresh_store, record_date=record_date, payload=payload, actor_id=actor_id
        )

    async def upsert(
        self,
        *,
        store_id: int,
        record_date: date,
        payload: dict[str, Any],
        actor_id: int,
    ) -> LedgerWriteResult:
        async with sqlite_short_write(self.session, begin_immediate=True):
            created, record_id, canonical_date = await self.upsert_in_transaction(
                store_id=store_id,
                record_date=record_date,
                payload=payload,
                actor_id=actor_id,
            )
        canonical = await self._find_record(
            store_id=store_id, record_date=record_date
        )
        assert canonical is not None
        return LedgerWriteResult(
            record=canonical,
            created=created,
            event=LedgerChanged(
                store_id=store_id,
                record_id=record_id,
                record_date=canonical_date,
                operation="created" if created else "updated",
                actor_id=actor_id,
            ),
        )

    async def delete(
        self,
        *,
        store_id: int,
        record_date: date,
        actor_id: int,
        expected_identity: str,
        expected_revision: int,
    ) -> LedgerChanged:
        async with sqlite_short_write(self.session, begin_immediate=True):
            return await self.delete_in_transaction(
                store_id=store_id,
                record_date=record_date,
                actor_id=actor_id,
                expected_identity=expected_identity,
                expected_revision=expected_revision,
            )

    async def delete_in_transaction(
        self,
        *,
        store_id: int,
        record_date: date,
        actor_id: int,
        expected_identity: str,
        expected_revision: int,
    ) -> LedgerChanged:
        """Delete only the reviewed revision inside the caller's sqlite_short_write."""
        await require_fresh_store_access(
            self.session, user_id=actor_id, store_id=store_id, capability="ledger.delete"
        )
        record = await self._find_record(store_id=store_id, record_date=record_date)
        self._check_expected(record, expected_identity, expected_revision)
        assert record is not None
        event = LedgerChanged(
            store_id=store_id,
            record_id=record.id,
            record_date=record.date,
            operation="deleted",
            actor_id=actor_id,
        )
        await self.session.delete(record)
        return event
