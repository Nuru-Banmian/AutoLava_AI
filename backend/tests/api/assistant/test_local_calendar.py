"""The model phrases simple calendar answers using only local clock facts."""

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.assistant.calendar import calendar_facts
from app.models.identity import Store


async def test_weekday_uses_store_clock_without_history_tools_or_page_range(site):
    async with site.sessions.begin() as session:
        (await session.get(Store, 1)).timezone = "Pacific/Kiritimati"
    await site.send("你好", "之前的话题")
    message = await site.send(
        "今天是星期几？",
        "今天是**当地的周四**。",
        start="2025-11-01",
        end="2025-11-30",
        request_id="weekday",
    )
    messages, tools = site.model.sent[-1]
    assert not tools and "之前的话题" not in str(messages) and "2025-11-01" not in str(messages)
    assert message["status"] == "done" and message["text"] == "今天是**当地的周四**。"
    assert not message["cards"] and not message["evidence"] and not message["blocks"]
    thread = await site.get(client=site.mobile)
    assert thread["messages"][-1] == message
    date = datetime.fromisoformat(thread["messages"][-2]["created_at"]).astimezone(
        ZoneInfo("Pacific/Kiritimati")
    )
    facts = json.loads(messages[1]["content"].split("\n", 1)[1])
    assert facts["日期"] == date.date().isoformat()
    assert facts["星期"] == "星期" + "一二三四五六日"[date.weekday()]
    same = await site.send(
        "今天是星期几？", start="2025-11-01", end="2025-11-30", request_id="weekday"
    )
    assert same == message and len(site.model.sent) == 2


async def test_calendar_questions_are_narrow_and_keep_real_conversation_available(site):
    for question in ("请问今天周几呀？", "今天几月几号", "明天是礼拜几", "现在几点了？"):
        message = await site.send(question, "已按门店的时区核对。")
        assert not site.model.sent[-1][1] and message["status"] == "done"
    questions = ["你好", "哪天", "几号", "今天是星期几，今天营业额多少？", "今天比上周几多收了钱？"]
    for question in questions:
        await site.send(question, "我来看看。")
        assert site.model.sent[-1][0][-1]["content"] == question
        assert site.model.sent[-1][1]


def test_calendar_respects_midnight_store_timezone_and_year_rollover():
    moment = datetime(2025, 12, 31, 23, 30, tzinfo=UTC)
    assert calendar_facts("请问，今天是星期几？", moment, "Europe/Rome") == {
        "相对日期": "今天",
        "日期": "2026-01-01",
        "星期": "星期四",
    }
    assert calendar_facts("今天周几", moment, "America/New_York") == {
        "相对日期": "今天",
        "日期": "2025-12-31",
        "星期": "星期三",
    }
    assert calendar_facts("昨天是几号", moment, "Europe/Rome") == {
        "相对日期": "昨天",
        "日期": "2025-12-31",
        "星期": "星期三",
    }
    assert calendar_facts("现在几点了", moment, "Europe/Rome") == {"门店当地时间": "00:30"}
