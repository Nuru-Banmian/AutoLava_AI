"""Real providers may split a comparison or lose the topic after a confirmation."""

import asyncio
import json

import pytest

from app.models.identity import Store

OCT = {"start": "2025-10-01", "end": "2025-10-31"}
NOV = {"start": "2025-11-01", "end": "2025-11-30"}
YEAR_END = {"start": "2025-12-01", "end": "2025-12-31"}
PAIR = ("query_analytics", {**NOV, "compare": "last_month", "display": "bar"})
DRAFT = ("prepare_ledger_save", {"date": "2025-11-12", "daily_revenue": 520})


async def seed(site):
    await site.save("2025-10-01", 9000)
    await site.save("2025-11-01", 8100)
    for day in ("2025-11-12", "2025-11-13"):
        await site.save(day, state="未统计")


@pytest.mark.parametrize("first,second", [(OCT, NOV), (NOV, OCT)])
async def test_two_independent_reads_get_one_consistent_income_comparison(site, first, second):
    await seed(site)
    answer = await site.send(
        "11 月的总收入为什么比 10 月少？画一张对比柱状图，列出未统计日期。",
        [("query_analytics", first), ("query_analytics", second)],
        [
            ("query_ledger", {**NOV, "status": "未统计"}),
            ("show_chart", {"snapshot_id": "q1", "display": "bar"}),
            ("show_chart", {"snapshot_id": "q2", "display": "bar"}),
        ],
        "差额 99999 欧",
        "11 月比 10 月少了 **€900**。",
        **NOV,
    )
    assert "总收入差额 −€900" in answer["text"] and "99999" not in answer["text"]
    assert answer["brief_markdown"] == "11 月比 10 月少了 **€900**。"
    messages = site.model.sent[-1][0]
    assert messages[-2]["tool_calls"][0]["id"] == messages[-1]["tool_call_id"]
    assert site.model.last_tool_result()["delta"]["total_income"] == -900
    assert "未统计日期为 2025-11-12、2025-11-13" in answer["text"]
    (chart,) = answer["blocks"]
    assert chart["title"] == "收入对比" and [r[1] for r in chart["rows"]] == [9000, 8100]
    assert [e["start"] for e in answer["evidence"] if e["kind"] == "analysis"] == [
        NOV["start"],
        OCT["start"],
    ]


async def test_stop_during_final_model_reply_keeps_reconciled_comparison(site):
    await seed(site)
    singles = [("query_analytics", period) for period in (OCT, NOV)]
    waiting = asyncio.Event()
    running = asyncio.create_task(
        site.send("11 月和 10 月相差多少？", singles, "待复核", waiting, request_id="recheck")
    )
    async with asyncio.timeout(5):
        while len(site.model.sent) < 3:
            await asyncio.sleep(0.01)
    await site.mobile.post(site.base + "/stop", json={"epoch": site.epoch, "request_id": "recheck"})
    stopped = await asyncio.wait_for(running, 5)
    assert stopped["status"] == "stopped" and not stopped["brief_markdown"]
    assert "总收入差额 −€900" in stopped["text"] and "待复核" not in stopped["text"]


@pytest.mark.parametrize("question", ["现在差多少？", "现在呢"])
async def test_recompute_after_card_even_if_model_only_replies_in_prose(site, question):
    await seed(site)
    await site.invoice("2025-11", 400, name="PrivateFleet")
    original = await site.send(
        "比较收入和应收款", [PAIR, ("query_settlements", {"status": "pending"})], "已核对"
    )
    assert "PrivateFleet" in original["text"]
    card = (await site.send("补记 12 号", DRAFT, "请核对"))["cards"][0]
    calls = len(site.model.sent)
    ack = await site.send("好", "卡片尚未提交，需要你点一下。")
    assert "卡片" in ack["text"] and "尚未提交" in ack["text"]
    assert len(site.model.sent) == calls + 1 and not site.model.sent[-1][1] and not ack["cards"]
    await site.decide(card, client=site.mobile)
    result = await site.send(question, "请说清要比较的月份。", "补记后就差 **€380** 了。")
    assert result["brief_markdown"] == "补记后就差 **€380** 了。"
    context = json.loads(site.model.sent[-1][0][1]["content"].split("\n", 1)[1])
    assert "PrivateFleet" not in str(context) and "8100" not in str(context)
    assert context["上次收入对比区间"]["compare_start"] == OCT["start"]
    assert "总收入差额 −€380" in result["text"] and "€8.620" in result["text"]
    assert "未统计日期为 2025-11-13" in result["text"]
    assert result["blocks"][0]["rows"][-1][1] == 8620
    assert (await site.get())["messages"][1]["blocks"] == original["blocks"]
    assert all("comparison" not in e for e in original["evidence"])


async def test_no_implicit_pair_for_separate_or_ambiguous_queries(site):
    await seed(site)
    singles = [("query_analytics", period) for period in (OCT, NOV)]
    separate = await site.send("两个月各自的收入是多少", singles, "已查")
    assert "总收入差额" not in separate["text"]
    ambiguous = await site.send("比较三个月", singles + [("query_analytics", YEAR_END)], "已查")
    assert "总收入差额" not in ambiguous["text"]
    no_pair = await site.send("现在差多少？", "请明确日期。")
    assert not no_pair["evidence"]


async def test_advice_followup_can_see_both_periods_after_two_separate_tables(site):
    await seed(site)
    await site.send("本月收入", ("query_analytics", YEAR_END), "十二月")
    tables = [("query_analytics", {**period, "display": "table"}) for period in (OCT, NOV)]
    await site.send("把 10、11 月的收入分别做成表格", tables, "请看两月表格。")
    advice = "先查 **11 月 12 日和 13 日** 的未统计记录。"
    reply = await site.send("只用一句话告诉我，应该先核对什么？", PAIR, advice)
    context = json.loads(site.model.sent[-1][0][1]["content"].split("\n", 1)[1])
    assert context["最近核对的日期范围（供理解追问）"] == [OCT, NOV]
    assert reply["brief_markdown"] == advice


async def test_home_filter_on_another_device_does_not_replace_confirmed_comparison(site):
    await seed(site)
    await site.send("比较收入", PAIR, "已核对", **NOV)
    card = (
        await site.send(
            "补记 12 号",
            [("query_ledger", {**NOV, "status": "未统计"}), DRAFT],
            "请核对",
        )
    )["cards"][0]
    await site.send("好", "请点击卡片。")
    await site.decide(card, client=site.mobile)
    answer = await site.send(
        "现在差多少？",
        ("query_analytics", {**YEAR_END, "compare": "last_month"}),
        "已核对",
        "11 月现比 10 月少 €380。",
        client=site.mobile,
        **YEAR_END,
    )
    assert "总收入差额 −€380" in answer["text"] and "2025-12" not in answer["text"]
    assert answer["blocks"][0]["rows"][-1][1] == 8620
    explicit = await site.send(
        "12 月比 11 月差多少", ("query_analytics", {**YEAR_END, "compare": "last_month"}), "已核对"
    )
    assert "2025-12-01" in explicit["text"] and "2025-10-01" not in explicit["text"]


async def test_unrelated_confirmed_day_cannot_override_a_new_filter(site):
    await seed(site)
    await site.send("比较收入", PAIR, "已核对")
    card = (
        await site.send(
            "补记 9 月 1 日",
            ("prepare_ledger_save", {"date": "2025-09-01", "daily_revenue": 20}),
            "核对",
        )
    )["cards"][0]
    await site.decide(card)
    answer = await site.send("现在差多少？", "请明确日期。", **YEAR_END)
    assert not answer["evidence"]


async def test_hidden_or_unrelated_history_and_another_page_cannot_drive_requery(site):
    await seed(site)
    await site.send("比较收入和发票", [PAIR, ("query_settlements", {})], "好")
    async with site.sessions.begin() as db:
        (await db.get(Store, 1)).company_settlement_enabled = False
    assert not (await site.send("现在差多少", "请明确日期。"))["evidence"]
    await site.send("比较收入", PAIR, "好")
    assert not (await site.send("现在差多少", "请明确日期。", **YEAR_END))["evidence"]
    await site.send("比较收入", PAIR, "好")
    await site.send("你好", "你好！")
    assert not (await site.send("现在呢", "你好！"))["evidence"]
    await site.send("比较收入", PAIR, "好")
    assert not (await site.send("现在欠款差多少？", "请明确公司。"))["evidence"]
