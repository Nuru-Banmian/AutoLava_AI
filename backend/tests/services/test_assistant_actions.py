"""Exercise the same action boundary the assistant route calls, using only the test SQLite DB."""

import json
from dataclasses import dataclass
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.actions import (
    ACTION_TOOLS,
    execute_action,
    merge_ledger_arguments,
    prepare_action,
    revise_action,
)
from app.core.database import sqlite_short_write
from app.models.identity import Store, StoreMember, User
from app.models.ledger import IncomeCategory, LedgerBookkeepingEvent, StoreDailyRecord
from app.models.settlement import SettlementAuditEvent
from app.services.ledger import LedgerService
from app.services.settlement import SettlementCompanyService, SettlementRecordService

_DAY = "2025-11-12"
_NEXT = "2025-11-13"
_MATCH = {"company_name": "Fleet", "opening_month": "2025-11"}


@dataclass
class _Actions:
    db: AsyncSession
    actor_id: int
    store_id: int

    async def store(self) -> Store:
        return await self.db.get(Store, self.store_id)

    async def context(self) -> tuple:
        return self.db, await self.store(), await self.db.get(User, self.actor_id)

    async def prepare(self, kind="ledger_save", **arguments) -> dict:
        action = await prepare_action(*await self.context(), f"prepare_{kind}", arguments)
        # Cards round-trip through JSON between separate requests.
        return json.loads(json.dumps(action))

    async def edit(self, draft: dict, **fields) -> dict:
        action = await revise_action(*await self.context(), draft["kind"], draft["payload"], fields)
        return json.loads(json.dumps(action))

    async def confirm(self, draft: dict) -> dict:
        async with sqlite_short_write(self.db):
            return await execute_action(*await self.context(), draft["kind"], draft["payload"])

    async def ledger(self, day=_DAY) -> StoreDailyRecord:
        return await LedgerService(self.db).get(
            store=await self.store(), record_date=date.fromisoformat(day)
        )

    async def categories(self) -> tuple[int, int]:
        store = await self.store()
        store.income_items_enabled = True
        store.income_config_revision += 1
        cash = IncomeCategory(store_id=self.store_id, name="现金")
        other = IncomeCategory(store_id=self.store_id, name="券", include_in_total=False)
        self.db.add_all([cash, other])
        await self.db.commit()
        return cash.id, other.id

    async def invoices(self, count=1) -> tuple[SettlementRecordService, list[int]]:
        company = await SettlementCompanyService(
            self.db, store_id=self.store_id, actor_id=self.actor_id
        ).create("Fleet")
        service = SettlementRecordService(self.db, store=await self.store(), actor_id=self.actor_id)
        ids = []
        for _ in range(count):
            record = await service.create(
                company_id=company.id, opening_month="2025-11", amount=300
            )
            ids.append(record.id)
        return service, ids


@pytest.fixture
async def actions(db_session, user_factory, store_factory):
    actor = await user_factory(username="action-admin", password="unused", role="admin")
    store = await store_factory(name="测试店")
    store.company_settlement_enabled = True
    store.wash_count_enabled = False
    db_session.add(StoreMember(store_id=store.id, user_id=actor.id))
    await db_session.commit()
    return _Actions(db_session, actor.id, store.id)


def _line(draft, label):
    return next(line for line in draft["preview"]["lines"] if line["label"] == label)


def _fields(draft):
    return {field["key"]: field["value"] for field in draft["preview"]["fields"]}


async def test_unknown_date_preview_and_revision_are_read_only_until_one_atomic_write(actions):
    unknown = await actions.prepare(daily_revenue=520)
    assert not unknown["complete"] and _fields(unknown) == {"date": ""}
    draft = await actions.edit(unknown, date=_DAY)
    assert draft["complete"] and draft["payload"]["target_key"] == "ledger:" + _DAY
    assert _line(draft, "当日营业额")["before"] == "未录入"
    assert _line(draft, "当日营业额")["after"] == "€520"
    assert "wash_count" not in _fields(draft) and "洗车数量" not in str(draft["preview"])
    edited = await actions.edit(draft, daily_revenue="0", activity="测试", weather="晴")
    assert _line(edited, "当日营业额")["after"] == "€0"
    assert await actions.db.scalar(select(StoreDailyRecord)) is None
    # Losing the receipt before commit also rolls back the business write and original audit.
    with pytest.raises(RuntimeError, match="receipt"):
        async with sqlite_short_write(actions.db):
            await execute_action(*await actions.context(), edited["kind"], edited["payload"])
            raise RuntimeError("receipt failed")
    assert await actions.db.scalar(select(StoreDailyRecord)) is None
    assert await actions.db.scalar(select(LedgerBookkeepingEvent)) is None
    receipt = await actions.confirm(edited)
    assert "€0" in receipt["result"]
    record = await actions.ledger()
    assert record.identity == receipt["evidence"][0]["identity"]
    assert (record.daily_revenue, record.is_open, record.weather, record.activity) == (
        0,
        "营业",
        "晴",
        "测试",
    )
    assert record.weather_edited and record.updated_by == actions.actor_id
    for stale in (edited, draft):
        with pytest.raises(HTTPException) as conflict:
            await actions.confirm(stale)
        assert conflict.value.status_code == 409
    events = (await actions.db.scalars(select(LedgerBookkeepingEvent))).all()
    assert [(event.action, event.actor_id) for event in events] == [("created", actions.actor_id)]


async def test_only_selected_unreported_day_changes_and_date_edits_reload_the_new_day(actions):
    for day, note in ((_DAY, "设备维护"), (_NEXT, "另一天")):
        await actions.confirm(await actions.prepare(date=day, is_open="未统计", activity=note))
    draft = await actions.prepare(date=_DAY, daily_revenue=520)
    assert _line(draft, "当日营业额")["before"] == "未知"
    assert _line(draft, "营业状态")["after"] == "营业"
    assert _line(draft, "月度总收入")["after"] == "增加 €520"
    moved = await actions.edit(draft, date=_NEXT)
    assert _fields(moved)["activity"] == "另一天"
    assert moved["preview"]["evidence"][0]["identity"] == (await actions.ledger(_NEXT)).identity
    await actions.confirm(draft)
    first, second = await actions.ledger(), await actions.ledger(_NEXT)
    assert (first.daily_revenue, first.activity, first.is_open) == (520, "设备维护", "营业")
    assert (second.daily_revenue, second.activity, second.is_open) == (None, "另一天", "未统计")


async def test_classified_totals_need_details_and_preserve_historical_values_on_partial_edits(
    actions,
):
    cash, other = await actions.categories()
    (await actions.store()).wash_count_enabled = True
    await actions.db.commit()
    draft = await actions.prepare(
        date=_DAY, daily_revenue=520, is_open="提前休息", weather="中雨", activity="展会"
    )
    assert not draft["complete"] and "分类记账" in draft["preview"]["warning"]
    assert draft["payload"]["sensitive"] == ["wash"]
    assert _fields(draft)["wash_count"] == ""
    details = {f"item_{cash}": "519", f"item_{other}": "80"}
    partial = await actions.edit(draft, **details)
    assert not partial["complete"]
    mismatched = await actions.edit(partial, wash_count="0")
    assert not mismatched["complete"]
    with pytest.raises(HTTPException) as blocked:
        await actions.confirm(mismatched)
    assert blocked.value.status_code == 422
    complete = await actions.edit(mismatched, **{f"item_{cash}": "520"})
    assert complete["complete"]
    assert _line(complete, "券（其他数据）")["after"] == "€80"
    await actions.confirm(complete)
    store = await actions.store()
    store.income_items_enabled = False
    store.income_config_revision += 1
    category = await actions.db.get(IncomeCategory, cash)
    category.name, category.include_in_total = "新名称", False
    await actions.db.commit()
    change = await actions.prepare(date=_DAY, activity="演出")
    assert _line(change, "现金")["before"] == "€520"
    assert "分类记账" in change["preview"]["subtitle"]
    await actions.confirm(change)
    record = await actions.ledger()
    assert (record.daily_revenue, record.activity, record.wash_count, record.weather) == (
        520,
        "演出",
        0,
        "中雨",
    )
    assert record.is_open == "提前休息"
    assert {item.category_name: item.amount for item in record.items} == {"现金": 520, "券": 80}
    patch = await actions.prepare(date=_DAY, items=[{"category_id": cash, "amount": 620}])
    await actions.confirm(patch)
    changed = await actions.ledger()
    assert changed.daily_revenue == 620
    assert {item.category_name: item.amount for item in changed.items} == {"现金": 620, "券": 80}


@pytest.mark.parametrize("status", ["休息", "未统计"])
async def test_destructive_status_preview_refills_only_explicit_numbers(actions, status):
    cash, other = await actions.categories()
    (await actions.store()).wash_count_enabled = True
    await actions.db.commit()
    items = [{"category_id": cash, "amount": 90}, {"category_id": other, "amount": 8}]
    await actions.confirm(
        await actions.prepare(date=_DAY, items=items, wash_count=3, weather="晴", activity="早市")
    )
    draft = await actions.prepare(date=_DAY, is_open=status)
    assert draft["preview"]["requires_review"]
    assert ("清除" if status == "未统计" else "归零") in draft["preview"]["warning"]
    assert _line(draft, "当日营业额")["before"] == "€90"
    assert _line(draft, "当日营业额")["after"] == ("未知" if status == "未统计" else "€0")
    assert _line(draft, "券（其他数据）")["before"] == "€8"
    assert _line(draft, "洗车数量")["before"] == "3 辆"
    assert _line(draft, "月度总收入")["after"] == "减少 €90"
    await actions.confirm(draft)
    record = await actions.ledger()
    assert (record.weather, record.activity) == ("晴", "早市")
    if status == "未统计":
        assert record.daily_revenue is record.wash_count is None and not record.items
    else:
        assert record.daily_revenue == record.wash_count == 0
        assert [item.amount for item in record.items] == [0, 0]
    refill = await actions.prepare(date=_DAY, is_open="营业")
    assert not refill["complete"]
    assert _fields(refill)[f"item_{cash}"] == _fields(refill)["wash_count"] == ""
    refill = await actions.edit(
        refill, wash_count="0", **{f"item_{cash}": "0", f"item_{other}": "0"}
    )
    assert refill["complete"]
    await actions.confirm(refill)
    assert (await actions.ledger()).daily_revenue == 0


async def test_delete_preview_has_complete_impact_and_rebuilt_day_is_never_retargeted(actions):
    await actions.confirm(
        await actions.prepare(date=_DAY, daily_revenue=1200, weather="阴", activity="路修")
    )
    old = await actions.prepare(date=_DAY, daily_revenue=1300)
    draft = await actions.prepare("ledger_delete", date=_DAY)
    assert draft["preview"]["requires_review"]
    assert _line(draft, "记录天气")["before"] == "阴"
    assert _line(draft, "事件")["before"] == "路修"
    assert _line(draft, "营业状态")["after"] == "未录入"
    assert _line(draft, "月度总收入")["after"] == "减少 €1.200"
    assert _line(draft, "经营日")["after"] == "减少 1 天"
    assert (await actions.ledger()).daily_revenue == 1200
    receipt = await actions.confirm(draft)
    assert "identity" not in receipt["evidence"][0]
    assert await actions.db.scalar(select(StoreDailyRecord)) is None
    await actions.confirm(await actions.prepare(date=_DAY, daily_revenue=1200))
    for obsolete in (old, draft):
        with pytest.raises(HTTPException) as stale:
            await actions.confirm(obsolete)
        assert stale.value.status_code == 409
        with pytest.raises(HTTPException) as stale:
            await actions.edit(obsolete)
        assert stale.value.status_code == 409
    assert (await actions.ledger()).daily_revenue == 1200


async def test_stale_edit_requires_explicit_refresh_and_shows_latest_diff(actions):
    await actions.confirm(await actions.prepare(date=_DAY, daily_revenue=20))
    patch = await actions.prepare(date=_DAY, activity="集市")
    await actions.confirm(await actions.prepare(date=_DAY, daily_revenue=30))
    with pytest.raises(HTTPException) as conflict:
        await actions.confirm(patch)
    assert conflict.value.status_code == 409
    with pytest.raises(HTTPException) as conflict:
        await actions.edit(patch, activity="改动")
    assert conflict.value.status_code == 409
    fresh = await actions.edit(patch)
    diff = _line(fresh, "原账变化 · 当日营业额")
    assert (diff["before"], diff["after"]) == ("€20", "€30")
    assert _fields(fresh)["daily_revenue"] == "30"
    await actions.confirm(fresh)
    assert (await actions.ledger()).activity == "集市"
    assert (await actions.ledger()).daily_revenue == 30


async def test_income_config_conflicts_cover_missing_day_and_delete(actions):
    await actions.confirm(await actions.prepare(date=_DAY, daily_revenue=70))
    draft = await actions.prepare(date=_NEXT, daily_revenue=50)
    removal = await actions.prepare("ledger_delete", date=_DAY)
    await actions.categories()
    for action in (draft, removal):
        with pytest.raises(HTTPException) as conflict:
            await actions.confirm(action)
        assert conflict.value.status_code == 409
    refresh = await actions.edit(draft)
    assert not refresh["complete"]
    assert "分类记账" in refresh["preview"]["subtitle"]
    assert _line(refresh, "收入配置")["after"] == "版本 2"
    assert (await actions.ledger()).daily_revenue == 70


async def test_legacy_weather_must_be_fixed_unless_preserved_during_clear(actions):
    await actions.confirm(await actions.prepare(date=_DAY, daily_revenue=120))
    record = await actions.ledger()
    record.weather = "历史旧值"
    await actions.db.commit()
    draft = await actions.prepare(date=_DAY, activity="补记")
    assert not draft["complete"]
    assert "历史旧值" in draft["preview"]["warning"]
    clear = await actions.prepare(date=_DAY, is_open="未统计")
    await actions.confirm(clear)
    assert (await actions.ledger()).weather == "历史旧值"
    refill = await actions.prepare(date=_DAY, daily_revenue=0)
    valid = await actions.edit(refill, weather="")
    await actions.confirm(valid)
    assert (await actions.ledger()).weather is None


async def test_disabled_wash_count_stays_private_and_unchanged_during_an_edit(actions):
    (await actions.store()).wash_count_enabled = True
    await actions.db.commit()
    await actions.confirm(await actions.prepare(date=_DAY, daily_revenue=80, wash_count=4))
    old = await actions.prepare(date=_DAY, daily_revenue=60)
    (await actions.store()).wash_count_enabled = False
    await actions.db.commit()
    with pytest.raises(HTTPException) as blocked:
        await actions.confirm(old)
    assert blocked.value.status_code == 403
    draft = await actions.prepare(date=_DAY, activity="正常")
    assert "wash_count" not in _fields(draft)
    assert "洗车数量" not in str(draft["preview"])
    await actions.confirm(draft)
    assert (await actions.ledger()).wash_count == 4


async def test_two_equal_invoices_require_a_user_choice_and_affect_only_the_opening_month(actions):
    service, (first, second) = await actions.invoices(count=2)
    draft = await actions.prepare("settlement_confirm", **_MATCH, amount=300)
    assert draft["payload"]["sensitive"] == ["settlement"]
    assert not draft["complete"] and _fields(draft) == {"record_id": ""}
    options = draft["preview"]["fields"][0]["options"]
    assert {option["value"] for option in options} == {str(first), str(second)}
    assert len({item["label"] for item in options}) == 2
    for option in options:
        assert all(value in option["label"] for value in ("待到账", "Fleet", "2025-11", "€300"))
    with pytest.raises(HTTPException) as blocked:
        await actions.confirm(draft)
    assert blocked.value.status_code == 422
    with pytest.raises(HTTPException) as invalid:
        await actions.edit(draft, record_id="99")
    assert invalid.value.status_code == 422
    selected = await actions.edit(draft, record_id=str(second))
    assert selected["complete"]
    assert "部分到账" in selected["preview"]["warning"]
    assert _line(selected, "2025-11 月度总收入")["after"] == "增加 €300"
    assert (await service.month("2025-11"))["monthly_total"] == 0
    identity = (await service.get(second)).reminder_identity
    result = await actions.confirm(selected)
    assert result["evidence"] == selected["preview"]["evidence"]
    assert result["evidence"][0]["identity"] == identity
    assert result["evidence"][0]["record_id"] == second
    with pytest.raises(HTTPException) as duplicate:
        await actions.confirm(selected)
    assert duplicate.value.status_code == 409
    assert (await service.get(first)).status == "pending"
    assert (await service.get(second)).status == "confirmed"
    assert (await service.month("2025-11"))["monthly_total"] == 300
    assert (await service.month("2025-12"))["monthly_total"] == 0
    revoke = await actions.prepare("settlement_revoke", **_MATCH)
    assert revoke["complete"] and _line(revoke, "2025-11 月度总收入")["after"] == "减少 €300"
    await actions.confirm(revoke)
    assert (await service.month("2025-11"))["monthly_total"] == 0
    assert (await service.get(second)).status == "pending"
    assert await actions.db.scalar(select(StoreDailyRecord)) is None
    audit = list(
        await actions.db.scalars(
            select(SettlementAuditEvent)
            .where(
                SettlementAuditEvent.entity_type == "settlement_record",
                SettlementAuditEvent.entity_id == second,
            )
            .order_by(SettlementAuditEvent.id)
        )
    )
    assert [(entry.action, entry.actor_id) for entry in audit] == [
        ("settlement_record.create", actions.actor_id),
        ("settlement_record.confirm", actions.actor_id),
        ("settlement_record.revoke_confirmation", actions.actor_id),
    ]


async def test_invoice_revision_amount_and_reused_id_are_checked_before_the_transition(actions):
    service, (record_id,) = await actions.invoices()
    with pytest.raises(HTTPException) as partial:
        await actions.prepare("settlement_confirm", **_MATCH, amount=100)
    assert partial.value.status_code == 422
    draft = await actions.prepare("settlement_confirm", **_MATCH)
    exact = await actions.prepare("settlement_confirm", **_MATCH, amount=300)
    await service.update(record_id, company_id=None, amount=320, revision=1)
    for stale in (draft, exact):
        with pytest.raises(HTTPException) as conflict:
            await actions.confirm(stale)
        assert conflict.value.status_code == 409
        assert "€300" in conflict.value.detail and "€320" in conflict.value.detail
    fresh = await actions.edit(draft)
    assert "€300" in fresh["preview"]["warning"]
    assert _line(fresh, "整笔金额")["after"] == "€320"
    with pytest.raises(HTTPException):
        await actions.edit(exact)
    company_id = (await service.get(record_id)).company_id
    await service.delete(record_id, revision=2)
    rebuilt = await service.create(company_id=company_id, opening_month="2025-11", amount=300)
    assert rebuilt.id == record_id
    assert rebuilt.reminder_identity != draft["preview"]["evidence"][0]["identity"]
    with pytest.raises(HTTPException) as stale:
        await actions.confirm(draft)
    assert stale.value.status_code == 409
    assert (await service.get(record_id)).status == "pending"


async def test_new_invoice_matching_a_unique_draft_requires_selection_again(actions):
    service, (record_id,) = await actions.invoices()
    draft = await actions.prepare("settlement_confirm", **_MATCH)
    company_id = (await service.get(record_id)).company_id
    second = await service.create(company_id=company_id, opening_month="2025-11", amount=300)
    second_id = second.id
    with pytest.raises(HTTPException) as conflict:
        await actions.confirm(draft)
    assert conflict.value.status_code == 409
    fresh = await actions.edit(draft)
    assert not fresh["complete"] and _fields(fresh)["record_id"] == ""
    await service.update(second_id, company_id=None, amount=450, revision=1)
    with pytest.raises(HTTPException) as stale:
        await actions.edit(fresh, record_id=str(second_id))
    assert stale.value.status_code == 409
    assert (await service.month("2025-11"))["pending_amount"] == 750


async def test_invoice_feature_disabled_blocks_existing_and_new_actions(actions):
    await actions.invoices()
    draft = await actions.prepare("settlement_confirm", **_MATCH)
    (await actions.store()).company_settlement_enabled = False
    await actions.db.commit()
    with pytest.raises(HTTPException) as blocked:
        await actions.confirm(draft)
    assert blocked.value.status_code == 403
    with pytest.raises(HTTPException) as disabled:
        await actions.prepare("settlement_confirm", **_MATCH)
    assert disabled.value.status_code == 403
    assert "Fleet" not in disabled.value.detail


@pytest.mark.parametrize("cause", ["archive", "revoke", "role"])
async def test_access_rechecked_at_write_boundary(actions, cause):
    draft = await actions.prepare(date=_DAY, daily_revenue=100)
    if cause == "archive":
        (await actions.store()).is_active = False
    elif cause == "role":
        (await actions.db.get(User, actions.actor_id)).role = "user"
    else:
        await actions.db.execute(delete(StoreMember).where(StoreMember.user_id == actions.actor_id))
    await actions.db.commit()
    with pytest.raises(HTTPException) as blocked:
        await actions.confirm(draft)
    assert blocked.value.status_code in (403, 404)
    assert await actions.db.scalar(select(func.count()).select_from(StoreDailyRecord)) == 0


async def test_cross_account_store_and_kind_replay_is_forbidden(
    actions, store_factory, user_factory
):
    other = await store_factory(name="其他门店")
    admin = await user_factory(username="other-admin", password="unused", role="admin")
    other_id, admin_id = other.id, admin.id
    actions.db.add_all(
        [
            StoreMember(store_id=other_id, user_id=actions.actor_id),
            StoreMember(store_id=actions.store_id, user_id=admin_id),
        ]
    )
    await actions.db.commit()
    draft = await actions.prepare(date=_DAY, daily_revenue=120)
    for actor_id, store_id in ((actions.actor_id, other_id), (admin_id, actions.store_id)):
        with pytest.raises(HTTPException) as blocked:
            await _Actions(actions.db, actor_id, store_id).confirm(draft)
        assert blocked.value.status_code == 403
    with pytest.raises(HTTPException) as blocked:
        await actions.confirm(draft | {"kind": "ledger_delete"})
    assert blocked.value.status_code == 403
    assert await actions.db.scalar(select(StoreDailyRecord)) is None


@pytest.mark.parametrize(
    "arguments",
    [
        {"store_id": 12},
        {"user_id": 100},
        {"confirm_clear_values": True},
        {"expected_identity": "other"},
        {"expected_revision": 1},
        {"weather_edited": False},
        {"is_open": "未录入"},
        {"weather": "雨"},
        {"activity": "x" * 2001},
        {"wash_count": 0},
        {"date": "2999-12-31"},
        {"date": "2025-02-29"},
        {"daily_revenue": True},
        {"daily_revenue": "1"},
        {"daily_revenue": 1.5},
        {"daily_revenue": -1},
        {"daily_revenue": 10_000_000_000},
        {"is_open": "未统计", "daily_revenue": 0},
        {"is_open": "休息", "daily_revenue": 5},
        {"items": [{"category_id": 10, "amount": 2}]},
        {"items": [{"category_id": 10, "amount": 2, "name": "跨店"}]},
        {"items": [{"category_id": 10, "amount": 2}] * 2},
    ],
)
async def test_invalid_or_unowned_model_fields_are_rejected(actions, arguments):
    with pytest.raises(HTTPException) as blocked:
        await actions.prepare(**({"date": _DAY} | arguments))
    assert blocked.value.status_code == 422
    assert await actions.db.scalar(select(StoreDailyRecord)) is None


@pytest.mark.parametrize(
    "kind,arguments",
    [
        ("settlement_confirm", _MATCH | {"record_id": 1}),
        ("settlement_confirm", _MATCH | {"partial": True}),
        ("settlement_confirm", _MATCH | {"status": "confirmed"}),
        ("settlement_revoke", {"opening_month": "2025-11"}),
        ("settlement_delete", _MATCH),
        ("ledger_delete", {"dates": [_DAY, _NEXT]}),
        ("ledger_save_all", {"date": _DAY}),
    ],
)
async def test_only_allowlisted_single_day_or_invoice_proposals_exist(actions, kind, arguments):
    with pytest.raises(HTTPException) as blocked:
        await actions.prepare(kind, **arguments)
    assert blocked.value.status_code == 422


async def test_edits_are_strings_for_exposed_fields_only(actions):
    draft = await actions.prepare(date=_DAY, daily_revenue=73)
    for fields in (
        {"daily_revenue": 42},
        {"daily_revenue": "1.2"},
        {"daily_revenue": "1", "is_open": "休息"},
        {"daily_revenue": "0", "is_open": "未统计"},
        {"daily_revenue": "-3"},
        {"weather": "天气预报"},
        {"wash_count": "0"},
        {"expected_revision": "1"},
        {"is_open": "关门"},
        {"item_1": "0"},
        {"confirm_clear_values": "true"},
        {"date": "20251112"},
    ):
        with pytest.raises(HTTPException) as rejected:
            await actions.edit(draft, **fields)
        assert rejected.value.status_code == 422
    assert await actions.db.scalar(select(StoreDailyRecord)) is None


async def test_rest_day_accepts_an_explicit_zero_in_the_proposal_or_edited_fields(actions):
    draft = await actions.prepare(date=_DAY, is_open="休息", daily_revenue=0)
    assert draft["complete"] and _line(draft, "当日营业额")["after"] == "€0"
    other = await actions.prepare(date=_NEXT, daily_revenue=80)
    updated = await actions.edit(other, is_open="休息", daily_revenue="0")
    assert updated["complete"] and _line(updated, "营业状态")["after"] == "休息"
    await actions.confirm(updated)
    assert (await actions.ledger(_NEXT)).daily_revenue == 0


def test_openai_tool_schemas_and_merging_never_introduce_approval_or_conflicting_values():
    tools = {tool["function"]["name"]: tool["function"]["parameters"] for tool in ACTION_TOOLS}
    assert set(tools) == {
        "prepare_ledger_save",
        "prepare_ledger_delete",
        "prepare_settlement_confirm",
        "prepare_settlement_revoke",
    }
    assert all(schema["additionalProperties"] is False for schema in tools.values())
    assert all("confirm" not in schema["properties"] for schema in tools.values())
    assert "record_id" not in tools["prepare_settlement_confirm"]["properties"]
    first = {"date": _DAY, "activity": "农贸市场", "items": [{"category_id": 1, "amount": 24}]}
    second = {"date": _DAY, "wash_count": 2, "items": [{"category_id": 2, "amount": 8}]}
    merged = merge_ledger_arguments(first, second)
    assert merged == {**first, "wash_count": 2, "items": first["items"] + second["items"]}
    assert merge_ledger_arguments(first, first) == first
    for conflict in (
        {"date": _NEXT},
        {"date": _DAY, "activity": "另一场活动"},
        {"date": _DAY, "items": [{"category_id": 1, "amount": 5}]},
        {"date": _DAY, "is_open": "休息"},
        {"date": _DAY, "wash_count": False},
    ):
        with pytest.raises(HTTPException) as rejected:
            merge_ledger_arguments(first, conflict)
        assert rejected.value.status_code == 422
