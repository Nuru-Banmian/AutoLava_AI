import json

import pytest
from sqlalchemy import select

from app.assistant import threads
from app.models.assistant import AssistantTurn
from app.models.identity import Store


def history(site):
    reference = site.model.sent[-1][0][1]["content"].split("\n", 1)[1]
    return str(json.loads(reference)["历史摘要_非当前事实"])


async def test_same_store_account_switch_rejects_previous_owners_epoch_and_text(site):
    assert (await site.get())["owner_id"] == 2
    assert (await site.get(client=site.owner))["owner_id"] == 1
    body = {"epoch": site.epoch, "request_id": "old-input", "text": "旧账号的输入"}
    refused = await site.owner.post(site.base + "/messages", json=body)
    assert refused.status_code == 409 and not site.model.sent
    assert not (await site.get(client=site.owner))["messages"]
    assert not (await site.get())["messages"]


@pytest.mark.parametrize(
    ("flag", "query", "marker"),
    [
        ("company_settlement_enabled", ("query_settlements", {}), "BlueFleet"),
        ("wash_count_enabled", ("query_ledger", {"include_wash": True}), "洗车备注甲"),
    ],
)
async def test_disabled_detail_and_its_followup_are_private_but_unrelated_turns_survive(
    site, flag, query, marker
):
    memory = ("propose_memory", {"text": "先讲结论", "category": "preference"})
    card = (await site.send("我想先听结论", memory, "请核对"))["cards"][0]
    await site.decide(card)
    await site.invoice("2025-03", 300, name="BlueFleet")
    async with site.sessions.begin() as db:
        (await db.get(Store, 1)).wash_count_enabled = flag == "wash_count_enabled"
    await site.send("请查 " + marker, query, "已核对")
    echo = await site.send("刚才提到的叫什么", "刚才提到的是 " + marker)
    assert marker in history(site) and marker in echo["text"]
    await site.send("无关闲聊", "下午好")
    assert marker not in history(site)
    async with site.sessions.begin() as db:
        setattr(await db.get(Store, 1), flag, False)
    view = await site.get(client=site.mobile)
    assert marker not in str(view)
    assert "隐藏" in view["messages"][-3]["text"]
    assert view["messages"][-1]["text"] == "下午好"
    assert view["memories"][0]["text"] == "先讲结论"
    await site.send("还有什么", "很高兴见到你")
    assert "无关闲聊" in history(site) and marker not in str(site.model.sent[-1][0])


async def test_card_and_memory_scopes_stay_independent_of_restricted_prose(site):
    await site.invoice("2025-11", 500)
    await site.send("Fleet 的应收款", ("query_settlements", {}), "请核对")
    ledger = ("prepare_ledger_save", {"date": "2025-11-01", "daily_revenue": 52})
    draft = (await site.send("另记一笔", ledger, "草稿"))["cards"][0]
    async with site.sessions.begin() as db:
        (await db.get(Store, 1)).company_settlement_enabled = False
    message = (await site.get())["messages"][-1]
    assert "隐藏" in message["text"] and message["cards"] == [draft]
    assert (await site.decide(draft))["status"] == "done"


async def test_history_cannot_mix_another_accounts_card_after_clear_and_id_reuse(site, monkeypatch):
    await site.send("原消息", "原答复", request_id="original")
    other = await site.get(client=site.owner)
    async with site.sessions() as db:
        old = await db.scalar(select(AssistantTurn))
    original_cards_for = threads.cards_for

    async def clear_between_messages_and_cards(session, turns):
        if turns and turns[0].request_id == "original":
            monkeypatch.setattr(threads, "cards_for", original_cards_for)
            cleared = await site.mobile.post(site.base + "/clear", json={"epoch": site.epoch})
            assert cleared.status_code == 200
            site.model.queue(
                ("prepare_ledger_save", {"date": "2025-11-01", "daily_revenue": 77}),
                "核对",
            )
            data = {"epoch": other["epoch"], "request_id": "another", "text": "其他账号"}
            new = await site.owner.post(site.base + "/messages", json=data)
            assert new.json()["messages"][-1]["cards"]
        return await original_cards_for(session, turns)

    monkeypatch.setattr(threads, "cards_for", clear_between_messages_and_cards)
    page = await site.get()
    assert page["epoch"] == site.epoch and page["messages"][-1]["text"] == "原答复"
    assert not page["messages"][-1]["cards"]
    assert (await site.get())["messages"] == []
    async with site.sessions() as db:
        assert await db.scalar(select(AssistantTurn.id)) == old.id
        assert await threads.cards_for(db, [old]) == {old.id: []}
