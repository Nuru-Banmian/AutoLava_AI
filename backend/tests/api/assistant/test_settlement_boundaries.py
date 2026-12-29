from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.models.assistant import AssistantOperation
from app.models.identity import Store
from app.models.settlement import SettlementRecord


def confirm(name, amount=None):
    args = {"company_name": name, "opening_month": "2025-11"}
    if amount is not None:
        args["amount"] = amount
    return ("prepare_settlement_confirm", args)


async def test_partial_or_conflicting_receipts_never_create_a_whole_payment_card(site):
    await site.invoice("2025-11", 300)
    for text in (
        "Fleet 这张 300 欧先收到 100 欧，还差 200",
        "Fleet 只收到了 100 欧",
        "Fleet 尚余 200 欧",
        "Fleet 这笔还有 200 欧欠款",
        "Fleet 发票 300 欧，实收 100 欧，确认到账",
        "Fleet 300 欧到账 100 欧",
        "Fleet 这张300实收100",
        "Fleet 收到 €100",
        "Fleet 收到一部分",
        "Fleet 货款未收齐，请确认到账",
    ):
        reply = await site.send(text, confirm("Fleet", 300), "已到账 €300")
        assert "整笔" in reply["text"] and "已到账 €300" not in reply["text"]
        assert not reply["cards"], text
    omitted = await site.send("Fleet 实收 200 欧", confirm("Fleet"), "请确认")
    assert not omitted["cards"]
    month = await site.get(path="/api/settlements/1/months/2025-11")
    assert month["pending_amount"] == 300 and month["confirmed_settlement_income"] == 0


async def test_independent_full_receipts_have_independent_previews(site):
    await site.invoice("2025-11", 300)
    await site.invoice("2025-11", 1200, "Blue")
    for text in (
        "Fleet 300 欧和 Blue 1.200 欧两笔都已全额到账",
        "Fleet 收到 300 欧，Blue 到账 €1.200",
    ):
        previews = await site.send(text, [confirm("fleet", 300), confirm("blue", 1200)], "请核对")
        assert [c["status"] for c in previews["cards"]] == ["pending", "pending"]
    month = await site.get(path="/api/settlements/1/months/2025-11")
    assert month["pending_amount"] == 1500 and month["confirmed_settlement_income"] == 0


async def test_invoice_and_company_maintenance_have_an_authorized_local_page_only(site):
    async with site.sessions() as session:
        zone = ZoneInfo((await session.get(Store, 1)).timezone)
    for text in (
        "登记发票",
        "请新增结算公司 Fleet",
        "发票金额改成 200",
        "删除一笔开票记录",
        "请把结算公司改名",
    ):
        response = await site.send(text, "这项请在发票页面手动处理。")
        assert not response["cards"] and "请在发票页面" in response["text"]
        (link,) = response["evidence"]
        assert link["kind"] == "settlement" and link["record_id"] is None
        assert link["month"] == datetime.now(zone).strftime("%Y-%m")
    assert all(not tools for _, tools in site.model.sent)
    async with site.sessions.begin() as session:
        assert await session.scalar(select(func.count()).select_from(SettlementRecord)) == 0
        assert await session.scalar(select(func.count()).select_from(AssistantOperation)) == 0
        (await session.get(Store, 1)).company_settlement_enabled = False
    hidden = await site.get()
    assert all(not msg["evidence"] for msg in hidden["messages"])
    unavailable = await site.send("登记发票", "本店未启用公司结算。")
    assert "未启用" in unavailable["text"] and not unavailable["evidence"]
    async with site.sessions.begin() as session:
        store = await session.get(Store, 1)
        store.company_settlement_enabled = True
        store.is_active = False
    archived = await site.send("新增结算公司", "门店已归档。")
    assert "归档" in archived["text"] and not archived["evidence"]


async def test_invoice_question_and_confirmation_are_not_maintenance_requests(site):
    await site.invoice("2025-11", 300)
    lookup = await site.send("不要登记发票，只查发票是否到账", ("query_settlements", {}), "待到账")
    assert "待到账 €300" in lookup["text"] and lookup["evidence"][0]["record_id"]
    draft = await site.send("已登记的 Fleet 发票到账确认", confirm("Fleet"), "核对")
    assert draft["cards"][0]["kind"] == "settlement_confirm"
