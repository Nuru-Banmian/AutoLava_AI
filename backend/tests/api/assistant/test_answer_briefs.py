"""Exercise both Markdown and its accounting checks through authenticated turns."""

import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.models.assistant import AssistantTurn
from app.models.identity import Store

QUERY = ("query_analytics", {"start": "2025-12-28", "end": "2025-12-29"})
HEADLINE = "已知收入 **€290**（2025 年 12 月 28–29 日）"
GAP = "**12 月 28 日未录入**。"


async def test_verified_markdown_from_provider_and_history(site):
    await site.save("2025-12-29", 290)
    markdown = f"- {HEADLINE}\n- {GAP}"
    message = await site.send("收入多少", QUERY, markdown)
    tool = json.loads(site.model.sent[-1][0][-1]["content"])
    assert tool["reply_lines"] == [HEADLINE, GAP]
    assert tool["current"]["missing_dates"] == ["2025-12-28"]
    assert message["brief_markdown"] == markdown
    assert "经营日均" in message["text"] and "整笔计入" in message["text"]
    assert any(
        e["date"] == "2025-12-28" and not e["identity"]
        for e in message["evidence"]
        if e["kind"] == "ledger"
    )
    await site.save("2025-12-28", 25)
    history = (await site.get(client=site.mobile))["messages"]
    assert history[-1]["brief_markdown"] == markdown
    assert history[-2]["brief_markdown"] is None
    fresh = await site.send("现在呢", QUERY, "€290")
    assert fresh["brief_markdown"] == "收入 **€315**（2025 年 12 月 28–29 日）"


@pytest.mark.parametrize(
    "bad",
    [
        f"{HEADLINE}\n\n{GAP}\n\n已经保存。",
        f"{HEADLINE.replace('€290', '−€290')}\n\n{GAP}",
        f"{HEADLINE}\n\n**12 月 29 日未录入**。",
        HEADLINE,
        "[€290](https://example.com)",
    ],
)
async def test_changed_fact_dropped_gap_or_extra_claim_use_verified_fallback(site, bad):
    await site.save("2025-12-29", 290)
    message = await site.send("收入多少", QUERY, bad)
    assert message["brief_markdown"] == f"{HEADLINE}\n\n{GAP}"


async def test_unknown_unreported_real_zero_and_settlement(site):
    empty = await site.send("收入多少", QUERY, "0")
    assert "€0" not in empty["brief_markdown"] and "暂无收入数据" in empty["brief_markdown"]
    await site.save("2025-12-28", state="未统计")
    one = ("query_analytics", {"start": "2025-12-28", "end": "2025-12-28"})
    unknown = await site.send("收入多少", one, "0")
    assert "未统计" in unknown["brief_markdown"] and "€0" not in unknown["brief_markdown"]
    await site.save("2025-12-29", 0)
    zero = await site.send("收入多少", QUERY, "0")
    assert "**€0**" in zero["brief_markdown"] and "28 日未统计" in zero["brief_markdown"]
    invoice = await site.invoice("2025-12", 200)
    assert (
        await site.desktop.post(
            f"/api/settlements/1/records/{invoice['id']}/confirm",
            json={"revision": 1},
        )
    ).is_success
    mixed = await site.send("收入多少", QUERY, "0")
    assert "**€200**" in mixed["brief_markdown"] and "台账 €0" in mixed["brief_markdown"]
    assert "开票月" in mixed["brief_markdown"]
    average = await site.send("日均多少", QUERY, "200")
    assert "经营日均台账营业额 **€0**" in average["brief_markdown"]


async def test_chat_details_warnings_and_drafts(site):
    features = "1. **查账**，比较门店收入。\n2. **核对发票**，查看应收款。"
    assert (await site.send("你能做什么", features))["text"] == features
    fallback = await site.send("用 Markdown 说说你能做什么", "我可以帮你记账，已保存。")
    assert "**查账**" in fallback["text"] and "**记账**" in fallback["text"]
    assert "已保存" not in fallback["text"] and "二次确认" in fallback["text"]
    invented = "1. **收入** €999。"
    assert "999" not in (await site.send("收入多少", invented))["text"]
    chat = "可以先**列出目标**。\n\n- 分配任务\n- 跟进进展"
    assert (await site.send("如何组织工作", chat))["text"] == chat
    detail = await site.send("列出明细", QUERY, "总结")
    assert detail["brief_markdown"] is None
    warning = await site.send("收入多少", [QUERY, ("query_ledger", {"start": "x"})], "总结")
    assert not warning["brief_markdown"] and "核对提示" in warning["text"]
    save = ("prepare_ledger_save", {"date": "2025-12-29", "daily_revenue": 290})
    draft = await site.send("收入多少，29 日记 290", [QUERY, save], "已保存")
    assert draft["cards"] and not draft["brief_markdown"] and "尚未提交" in draft["text"]


async def test_brief_is_hidden_with_restricted_snapshot(site):
    await site.invoice("2025-11", 550)
    message = await site.send("待到账多少", ("query_settlements", {"status": "pending"}), "€55")
    assert "**€550**" in message["brief_markdown"]
    async with site.sessions.begin() as session:
        (await session.get(Store, 1)).company_settlement_enabled = False
    hidden = (await site.get())["messages"][-1]
    assert hidden["brief_markdown"] is None and not hidden["evidence"] and "隐藏" in hidden["text"]


async def test_legacy_summary_keeps_only_the_known_missing_count(site):
    await site.save("2025-12-29", 290)
    message = await site.send("收入多少", QUERY, "请核对漏记")
    async with site.sessions.begin() as session:
        turn = await session.scalar(select(AssistantTurn))
        turn.brief_markdown = None
    await site.save("2025-12-28", 100)
    historical = (await site.get())["messages"][-1]
    assert historical["text"] == message["text"]
    assert historical["brief_markdown"] == f"{HEADLINE}\n\n**1 天未录入**。"


async def test_polling_shows_a_verified_brief_but_never_hides_a_stop(site):
    await site.save("2025-12-29", 290)
    waiting = asyncio.Event()
    task = asyncio.create_task(site.send("收入多少", QUERY, waiting, request_id="brief"))
    async with asyncio.timeout(5):
        while len(site.model.sent) < 2:
            await asyncio.sleep(0.01)
    partial = (await site.get(client=site.mobile))["messages"][-1]
    assert partial["status"] == "running" and partial["brief_markdown"] == f"{HEADLINE}\n\n{GAP}"
    await site.mobile.post(site.base + "/stop", json={"epoch": site.epoch, "request_id": "brief"})
    stopped = await asyncio.wait_for(task, 5)
    assert stopped["status"] == "stopped" and not stopped["brief_markdown"]
    assert "已停止" in stopped["text"] and "€290" in stopped["text"]


async def test_explicit_details_and_operating_days_are_not_replaced_with_income(site):
    await site.save("2025-12-29", 290)
    detail = await site.send("收入明细", QUERY, "请核对漏记")
    assert detail["brief_markdown"] is None and "经营日均" in detail["text"]
    days = await site.send("营业了几天", QUERY, "两天")
    assert "经营 **1 天**" in days["brief_markdown"] and GAP in days["brief_markdown"]
    assert "€" not in days["brief_markdown"]


async def test_rest_day_and_truncated_dates_remain_visible(site):
    today = datetime.now(ZoneInfo("Europe/Rome")).date()
    await site.save(today.isoformat(), 0, state="休息")
    future = (today + timedelta(days=3)).isoformat()
    query = ("query_analytics", {"start": today.isoformat(), "end": future})
    message = await site.send("收入多少", query, "0")
    assert "**休息**" in message["brief_markdown"] and "**€0**" in message["brief_markdown"]
    assert f"只统计到 {today}" in message["brief_markdown"]
