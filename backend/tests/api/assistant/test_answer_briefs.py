"""The model writes the conversation. The original snapshot remains independently available."""

import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.models.assistant import AssistantTurn
from app.models.identity import Store

QUERY = ("query_analytics", {"start": "2025-12-28", "end": "2025-12-29"})


@pytest.mark.parametrize(
    "markdown", ["记上了 **€290** 的收入，28 日还空着。", "这两天共 €290。", "**€290**"]
)
async def test_provider_controls_wording_and_level_of_detail(site, markdown):
    await site.save("2025-12-29", 290)
    message = await site.send("收入多少", QUERY, markdown)
    messages = site.model.sent[-1][0]
    tool = site.model.last_tool_result()
    assert "reply_lines" not in tool and "reply_lines" not in messages[0]["content"]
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
    fresh = await site.send("现在呢", QUERY, "补上之后共 **€315**。")
    assert fresh["brief_markdown"] == "补上之后共 **€315**。"
    assert "€315" in fresh["text"]


async def test_followup_gets_the_visible_conversation_and_fresh_comparison(site):
    await site.save("2025-11-01", 300)
    await site.save("2025-11-02", 500)
    await site.save("2025-12-01", 900)
    dec = {"start": "2025-12-01", "end": "2025-12-29"}
    nov = {"start": "2025-11-01", "end": "2025-11-30"}
    pair = {**dec, "compare_start": nov["start"], "compare_end": nov["end"]}
    answers = ["12 月录了 **€900**。", "11 月是 €800。", "这个月多了 **€100**。"]
    questions = ["这个月收入多少？", "上个月呢？", "这两个月收入相差多少？"]
    for question, args, answer in zip(questions, [dec, nov, pair], answers, strict=True):
        msg = await site.send(question, ("query_analytics", args), answer)
        assert msg["brief_markdown"] == answer
    why = "关键在**日均营业额**。12 月只记了一天，却收了 €900，11 月平均每天 €400。"
    reply = await site.send("为什么？", ("query_analytics", pair), why, client=site.mobile)
    messages = site.model.sent[-1][0]
    history = json.loads(messages[1]["content"].split("\n", 1)[1])["历史摘要_非当前事实"]
    assert [m["answer"] for m in history] == answers
    assert history[-1]["query_range"] == pair
    assert "为什么" in messages[0]["content"]
    assert sum("页面的回复偏好" in m["content"] for m in messages) == 1
    assert site.model.last_tool_result()["previous"]["average_revenue"] == 400
    assert reply["brief_markdown"] == why
    assert "总收入差额 +€100" in reply["text"]


async def test_chat_warnings_and_drafts_keep_model_wording_with_real_controls(site):
    features = "1. **查账**，比较门店收入。\n2. **核对发票**，查看应收款。"
    assert (await site.send("你能做什么", features))["text"] == features
    help_text = "我可以帮你记账、查收入，每一笔都需要你点卡片确认。"
    assert (await site.send("可以做什么", help_text))["text"] == help_text
    help_text = "我能查最近 7 天的收入、已确认到账和待到账的记录，也能帮你准备修改草稿。"
    assert (await site.send("你能做什么", help_text))["text"] == help_text
    invented = "1. **收入** €999。"
    assert "999" not in (await site.send("收入多少", invented))["text"]
    chat = "可以先**列出目标**。\n\n- 分配任务\n- 跟进进展"
    assert (await site.send("如何组织工作", chat))["text"] == chat
    warning = await site.send("收入多少", [QUERY, ("query_ledger", {"start": "x"})], "明细没查全。")
    assert warning["brief_markdown"] == "明细没查全。" and "核对提示" in warning["text"]
    save = ("prepare_ledger_save", {"date": "2025-12-29", "daily_revenue": 290})
    explanation = "已准备好修改草稿，核对后点**确认**才会生效。"
    draft = await site.send("收入多少，29 日记 290", [QUERY, save], explanation)
    assert draft["cards"] and draft["brief_markdown"] == explanation
    unsafe = await site.send("29 日记 290", save, "已保存")
    assert unsafe["cards"] and not unsafe["brief_markdown"] and "尚未提交" in unsafe["text"]


async def test_brief_is_hidden_with_restricted_snapshot(site):
    await site.invoice("2025-11", 550)
    message = await site.send(
        "待到账多少", ("query_settlements", {"status": "pending"}), "还有 **€550** 待到账。"
    )
    assert "**€550**" in message["brief_markdown"]
    async with site.sessions.begin() as session:
        (await session.get(Store, 1)).company_settlement_enabled = False
    hidden = (await site.get())["messages"][-1]
    assert hidden["brief_markdown"] is None and not hidden["evidence"] and "隐藏" in hidden["text"]


async def test_legacy_snapshot_does_not_regenerate_an_answer(site):
    await site.save("2025-12-29", 290)
    message = await site.send("收入多少", QUERY, "请核对漏记")
    async with site.sessions.begin() as session:
        turn = await session.scalar(select(AssistantTurn))
        turn.brief_markdown = None
    await site.save("2025-12-28", 100)
    historical = (await site.get())["messages"][-1]
    assert historical["text"] == message["text"]
    assert historical["brief_markdown"] is None


async def test_polling_has_no_substitute_reply_and_stopping_keeps_snapshot(site):
    await site.save("2025-12-29", 290)
    waiting = asyncio.Event()
    task = asyncio.create_task(site.send("收入多少", QUERY, waiting, request_id="brief"))
    async with asyncio.timeout(5):
        while len(site.model.sent) < 2:
            await asyncio.sleep(0.01)
    partial = (await site.get(client=site.mobile))["messages"][-1]
    assert partial["status"] == "running" and not partial["brief_markdown"]
    assert "€290" in partial["text"]
    await site.mobile.post(site.base + "/stop", json={"epoch": site.epoch, "request_id": "brief"})
    stopped = await asyncio.wait_for(task, 5)
    assert stopped["status"] == "stopped" and not stopped["brief_markdown"]
    assert "已停止" in stopped["text"] and "€290" in stopped["text"]


async def test_rest_day_and_truncated_dates_remain_available_to_the_model(site):
    today = datetime.now(ZoneInfo("Europe/Rome")).date()
    await site.save(today.isoformat(), 0, state="休息")
    future = (today + timedelta(days=3)).isoformat()
    query = ("query_analytics", {"start": today.isoformat(), "end": future})
    message = await site.send("收入多少", query, "今天休息。")
    result = site.model.last_tool_result()
    assert result["current"]["end"] == today.isoformat()
    assert message["brief_markdown"] == "今天休息。"
    assert "休息" in message["text"] or "€0" in message["text"]
