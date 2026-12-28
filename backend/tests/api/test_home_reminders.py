from datetime import date

import pytest
from sqlalchemy import select

from app.models.identity import StoreMember
from app.models.ledger import StoreDailyRecord
from app.models.operations import IgnoredReminder
from app.models.settlement import SettlementCompany, SettlementRecord
from app.services import reminders


async def login(client, username):
    response = await client.post(
        "/api/auth/login", json={"username": username, "password": "secret"}
    )
    assert response.status_code == 200


@pytest.fixture
async def scope(client, user_factory, store_factory, db_session, monkeypatch):
    monkeypatch.setattr(reminders, "local_today", lambda store: date(2026, 7, 1))
    user = await user_factory(username="mira", password="secret")
    peer = await user_factory(username="sara", password="secret")
    store = await store_factory(name="South")
    other = await store_factory(name="North")
    store.company_settlement_enabled = True
    for account, shop in [(user, store), (peer, store), (user, other)]:
        db_session.add(StoreMember(store_id=shop.id, user_id=account.id))
    await db_session.commit()
    await login(client, "mira")
    return user.id, store.id, other.id


def ledger(user, store, day, status="营业"):
    return StoreDailyRecord(
        store_id=store,
        date=date.fromisoformat(day),
        is_open=status,
        daily_revenue=None if status == "未统计" else 0,
        created_by=user,
        updated_by=user,
    )


def url(store):
    return f"/api/dashboard/{store}/reminders"


async def items(client, store):
    response = await client.get(url(store))
    assert response.status_code == 200
    return response.json()


async def choose(client, store, key, ignored=True):
    return await client.put(url(store), json={"key": key, "ignored": ignored})


async def test_window_scoping_state_and_restore(client, db_session, scope):
    user, store, other = scope
    assert await items(client, store) == []
    db_session.add_all(
        [
            ledger(user, store, "2026-05-01"),
            ledger(user, store, "2026-06-02"),
            ledger(user, store, "2026-06-03", "未统计"),
            ledger(user, store, "2026-07-01", "未统计"),
            ledger(user, other, "2026-06-29"),
        ]
    )
    await db_session.commit()
    result = await items(client, store)
    assert len(result) == 29
    assert result[-1]["date"] == "2026-06-01" and result[-2]["kind"] == "unreported"
    assert result[0]["date"] == "2026-06-30"
    key = result[0]["key"]
    for _ in range(2):
        assert (await choose(client, store, key)).status_code == 204
    assert sum(r["ignored"] for r in await items(client, store)) == 1
    assert [r["ignored"] for r in await items(client, other)] == [False]
    await login(client, "sara")
    assert not any(r["ignored"] for r in await items(client, store))
    assert (await client.get(url(other))).status_code == 404
    assert (await choose(client, other, key)).status_code == 404
    await login(client, "mira")
    assert (await items(client, store))[0]["ignored"]
    db_session.add(ledger(user, store, "2026-06-30", "未统计"))
    await db_session.commit()
    current = (await items(client, store))[0]
    assert current["kind"] == "unreported" and not current["ignored"]
    assert (await choose(client, store, key)).status_code == 409
    for _ in range(2):
        assert (await choose(client, store, key, False)).status_code == 204
    assert not (await db_session.scalars(select(IgnoredReminder))).all()
    assert (await choose(client, store, "missing:2026-07-01")).status_code == 409
    assert (await choose(client, store, "unknown")).status_code == 422


async def test_invoice_identity_permissions_and_reuse(client, db_session, scope):
    from app.models.identity import Store

    user, store, other = scope
    company = SettlementCompany(
        name="Company", normalized_name="company", store_id=store, created_by=user, updated_by=user
    )
    db_session.add(company)
    await db_session.flush()
    company_id = company.id

    def invoice():
        return SettlementRecord(
            store_id=store,
            company_id=company_id,
            company_name="Company",
            amount=100,
            opening_month=date(2024, 11, 1),
            created_by=user,
            updated_by=user,
        )

    first, second = invoice(), invoice()
    db_session.add_all([first, second])
    await db_session.commit()
    second_id = second.id
    a, b = await items(client, store)
    assert a["key"] != b["key"] and b["date"] == "2024-11-01"
    assert (await choose(client, other, b["key"])).status_code == 403
    assert (await choose(client, store, b["key"])).status_code == 204
    assert [r["ignored"] for r in await items(client, store)] == [False, True]
    existing = await db_session.get(SettlementRecord, second_id)
    assert existing.status == "pending" and existing.revision == 1 and existing.amount == 100
    existing.status = "confirmed"
    await db_session.commit()
    assert len(await items(client, store)) == 1
    assert (await choose(client, store, b["key"])).status_code == 409
    await db_session.delete(await db_session.get(SettlementRecord, second_id))
    await db_session.flush()
    replacement = invoice()
    replacement.id = second_id
    db_session.add(replacement)
    await db_session.commit()
    latest = (await items(client, store))[1]
    assert not latest["ignored"] and latest["key"] != b["key"]
    assert (await choose(client, store, b["key"])).status_code == 409
    shop = await db_session.get(Store, store)
    shop.company_settlement_enabled = False
    await db_session.commit()
    assert await items(client, store) == []
    assert (await choose(client, store, a["key"])).status_code == 403
    shop = await db_session.get(Store, store)
    shop.is_active = False
    await db_session.commit()
    assert (await client.get(url(store))).status_code == 404
    assert (await choose(client, store, a["key"])).status_code == 404
