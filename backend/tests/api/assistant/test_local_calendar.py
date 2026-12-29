"""Short local questions must never wait for the network or open the ledger."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.assistant.calendar import calendar_answer
from app.assistant.deepseek import ModelError
from app.models.identity import Store


async def test_weekday_uses_server_time_without_model_or_query_even_with_page_range(site):
    async with site.sessions.begin() as session:
        (await session.get(Store, 1)).timezone = "Pacific/Kiritimati"
    message = await site.send(
        "今天是星期几？",
        ModelError("无法连接到 DeepSeek，请稍后重试。"),
        start="2025-11-01",
        end="2025-11-30",
        request_id="weekday",
    )
    assert message["status"] == "done"
    assert not site.model.sent
    assert not message["cards"] and not message["evidence"] and not message["blocks"]
    thread = await site.get(client=site.mobile)
    assert thread["messages"][-1] == message
    date = datetime.fromisoformat(thread["messages"][-2]["created_at"]).astimezone(
        ZoneInfo("Pacific/Kiritimati")
    )
    assert f"{date.year}年{date.month}月{date.day}日" in message["text"]
    assert "星期" + "一二三四五六日"[date.weekday()] in message["text"]
    same = await site.send(
        "今天是星期几？", start="2025-11-01", end="2025-11-30", request_id="weekday"
    )
    assert same == message and len((await site.get())["messages"]) == 2


async def test_calendar_questions_are_narrow_and_keep_real_conversation_available(site):
    for question in ("请问今天周几呀？", "今天几月几号", "明天是礼拜几", "现在几点了？"):
        message = await site.send(question, ModelError("模型不可用"))
        assert not site.model.sent and message["status"] == "done"
    site.model.replies.clear()
    questions = ["你好", "哪天", "几号", "今天是星期几，今天营业额多少？", "今天比上周几多收了钱？"]
    for question in questions:
        await site.send(question, "我来看看。")
        assert site.model.sent[-1][0][-1]["content"] == question
    assert len(site.model.sent) == len(questions)


def test_calendar_respects_midnight_store_timezone_and_year_rollover():
    moment = datetime(2025, 12, 31, 23, 30, tzinfo=UTC)
    assert calendar_answer("请问，今天是星期几？", moment, "Europe/Rome") == (
        "按门店当地时间，今天是 2026年1月1日，星期四。"
    )
    assert calendar_answer("今天周几", moment, "America/New_York") == (
        "按门店当地时间，今天是 2025年12月31日，星期三。"
    )
    assert calendar_answer("昨天是几号", moment, "Europe/Rome") == (
        "按门店当地时间，昨天是 2025年12月31日，星期三。"
    )
    assert calendar_answer("现在几点了", moment, "Europe/Rome") == "门店当地时间是 00:30。"
