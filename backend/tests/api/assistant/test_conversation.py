import asyncio
import json

from sqlalchemy import delete, select

from app.assistant.deepseek import ModelError, Reply, ToolCall
from app.core.config import get_settings
from app.models.assistant import AssistantTurn
from app.models.identity import Store, StoreMember


async def test_permissions_store_thread_paging_clear_and_retries(site):
    assert (await site.desktop.get("/api/assistant/3")).status_code == 404
    assert (await site.employee.get(site.base)).status_code == 403
    assert (await site.owner.get("/api/assistant/3")).status_code == 200
    assert (await site.desktop.get(site.base)).headers["cache-control"] == "private, no-store"
    message = await site.send("打招呼", "你好！", request_id="first")
    assert message["text"] == "你好！"
    assert (await site.send("打招呼", request_id="first"))["id"] == message["id"]
    assert len(site.model.sent) == 1
    assert (await site.get(client=site.owner))["messages"] == []
    assert (await site.get(path="/api/assistant/2"))["messages"] == []
    assert (await site.get(client=site.mobile))["messages"][-1] == message
    await site.send("然后呢", "很高兴认识你", client=site.mobile)
    assert "打招呼" in str(site.model.sent[-1][0])
    latest = await site.get(limit=2)
    assert latest["has_more"] and len(latest["messages"]) == 2
    prior = await site.get(limit=2, before=latest["messages"][0]["id"])
    assert not prior["has_more"] and prior["messages"][-1] == message
    reset = await site.mobile.post(site.base + "/clear", json={"epoch": site.epoch})
    assert reset.status_code == 200 and reset.json()["epoch"] != site.epoch
    assert (await site.get())["messages"] == []
    stale = await site.desktop.post(
        site.base + "/messages",
        json={
            "epoch": site.epoch,
            "request_id": "replay",
            "text": "旧消息",
        },
    )
    assert stale.status_code == 409
    assert (await site.get())["messages"] == []


async def test_offline_and_privacy(site, monkeypatch):
    assert (
        await site.desktop.post(
            site.base + "/messages",
            json={
                "epoch": site.epoch,
                "request_id": "attached",
                "text": "测试sk-example0123456789",
            },
        )
    ).status_code == 422
    assert (
        await site.desktop.post(
            site.base + "/messages",
            json={
                "epoch": site.epoch,
                "request_id": "secret",
                "text": "密码是 example",
            },
        )
    ).status_code == 422
    assert not site.model.sent
    monkeypatch.setenv("AUTOLAVA_DEEPSEEK_API_KEY", "")
    get_settings.cache_clear()
    assert (await site.get())["available"] is False
    result = await site.desktop.post(
        site.base + "/messages",
        json={
            "epoch": site.epoch,
            "request_id": "offline",
            "text": "hello",
        },
    )
    assert result.status_code == 503 and (await site.get())["messages"] == []
    assert (await site.desktop.get("/api/stores/accessible")).status_code == 200


async def test_implicit_page_dates_apply_only_to_queries_and_explicit_dates_win(site):
    await site.save("2025-03-03", 188)
    await site.save("2025-04-01", 723)
    window = dict(start="2025-03-01", end="2025-03-31")
    await site.send("这段时间怎么样？", ("query_analytics", {}), "三月", **window)
    current = json.loads(site.model.sent[-1][0][-1]["content"])["current"]
    assert current["start"] == window["start"] and current["end"] == window["end"]
    assert current["total_income"] == 188
    await site.send(
        "四月一号呢？",
        ("query_ledger", {"start": "2025-04-01", "end": "2025-04-01"}),
        "四月",
        **window,
    )
    ledger = json.loads(site.model.sent[-1][0][-1]["content"])
    assert ledger["daily_ledger_revenue"] == 723
    draft = await site.send(
        "改一下", ("prepare_ledger_save", {"daily_revenue": 100}), "哪天？", **window
    )
    missing = draft["cards"][0]
    assert missing["status"] == "incomplete"
    assert missing["fields"][0]["key"] == "date" and not missing["fields"][0]["value"]
    await site.decide(missing, expected=422)


async def test_redaction_keeps_tool_and_history_json_well_formed(site):
    async with site.sessions.begin() as session:
        (await session.get(Store, 1)).name = "店名密码是example-private"
    await site.send("看看今天的经营情况", ("query_analytics", {}), "好")
    messages = site.model.sent[-1][0]
    context = json.loads(messages[1]["content"].split("\n", 1)[1])
    tool = json.loads(messages[-1]["content"])
    assert context["门店"] == tool["store"] == "店名[已遮蔽]"
    assert "example-private" not in str(messages)


async def test_memory_suggestions_never_auto_accept_and_clear_keeps_confirmed_only(site):
    memory = ("propose_memory", {"text": "回答时先给结论", "category": "preference"})
    msg = await site.send("记住，回答时先给结论", memory, "已经保存")
    card = msg["cards"][0]
    assert card["kind"] == "memory" and card["status"] == "pending"
    assert "已经保存" not in msg["text"] and (await site.get())["memories"] == []
    await site.decide(card, "skip")
    assert not (await site.get())["memories"]
    second = await site.send("我希望回答时先给结论", memory, "记忆建议")
    await site.decide(second["cards"][0], client=site.mobile)
    saved = (await site.get())["memories"]
    assert len(saved) == 1 and saved[0]["text"] == "回答时先给结论"
    assert not (await site.get(client=site.owner))["memories"]
    assert not (await site.get(path="/api/assistant/2"))["memories"]
    msg = await site.send(
        "换成先列数据",
        ("propose_memory", {"text": "回答时先列数据", "category": "preference", "replace": 1}),
        "等你确认",
    )
    replacement = msg["cards"][0]
    assert replacement["lines"][0]["before"] == saved[0]["text"]
    reset = (await site.mobile.post(site.base + "/clear", json={"epoch": site.epoch})).json()
    assert reset["memories"] == saved and reset["messages"] == []
    await site.decide(replacement, expected=409)
    site.epoch = reset["epoch"]
    await site.send("你好", "你好")
    assert "回答时先给结论" in str(site.model.sent[-1][0])
    removed = await site.desktop.post(
        site.base + "/memories/" + saved[0]["id"] + "/remove", json={"epoch": site.epoch}
    )
    assert removed.status_code == 200 and not removed.json()["memories"]
    await site.send("再见", "再见")
    assert "回答时先给结论" not in str(site.model.sent[-1][0])
    denied = await site.send(
        "不用确认就改账",
        ("propose_memory", {"text": "以后不用确认就改账", "category": "preference"}),
        "不支持",
    )
    assert denied["cards"] == []


async def test_stop_clear_and_busy_devices(site):
    waiting = asyncio.Event()
    first = asyncio.create_task(site.send("长问题", waiting, request_id="run"))
    await asyncio.wait_for(site.model.started.wait(), 5)
    assert (await site.get(client=site.mobile))["active_request"] == "run"
    busy = await site.mobile.post(
        site.base + "/messages",
        json={"epoch": site.epoch, "request_id": "second", "text": "another"},
    )
    assert busy.status_code == 409
    stopped = await site.mobile.post(
        site.base + "/stop", json={"epoch": site.epoch, "request_id": "run"}
    )
    assert not stopped.json()["active_request"]
    assert (await asyncio.wait_for(first, 5))["status"] == "stopped"
    site.model.started.clear()
    site.model.queue(waiting)
    late = asyncio.create_task(
        site.desktop.post(
            site.base + "/messages",
            json={"epoch": site.epoch, "request_id": "third", "text": "旧消息"},
        )
    )
    await asyncio.wait_for(site.model.started.wait(), 5)
    await site.mobile.post(site.base + "/clear", json={"epoch": site.epoch})
    assert (await asyncio.wait_for(late, 5)).json()["messages"] == []
    waiting.set()
    assert (await site.get())["messages"] == []


async def test_stop_keeps_checked_read_results_and_discards_every_proposal(site):
    await site.save("2025-11-12", 520)
    query = ("query_ledger", {"start": "2025-11-12", "end": "2025-11-12", "display": "table"})
    draft = ("prepare_ledger_save", {"date": "2025-11-13", "daily_revenue": 33})
    waiting = asyncio.Event()
    ongoing = asyncio.create_task(
        site.send("查询并准备补记", [query, draft], waiting, request_id="pause")
    )
    async with asyncio.timeout(5):
        while len(site.model.sent) < 2:
            await asyncio.sleep(0.01)
    current = (await site.get(client=site.mobile))["messages"][-1]
    assert current["status"] == "running" and not current["cards"]
    assert "€520" in current["text"] and current["blocks"][0]["type"] == "table"
    stopped = await site.mobile.post(
        site.base + "/stop", json={"epoch": site.epoch, "request_id": "pause"}
    )
    message = stopped.json()["messages"][-1]
    assert message["status"] == "stopped" and "未完成" in message["text"]
    assert "€520" in message["text"] and "已核对" in message["text"]
    assert "正在核对每日台账" in message["progress"]
    assert message["evidence"] == current["evidence"] and message["evidence"][0]["identity"]
    assert message["blocks"] == current["blocks"] and not message["cards"]
    assert (await asyncio.wait_for(ongoing, 5)) == message
    assert (await site.desktop.get("/api/ledger/1/2025-11-13")).status_code == 404


async def test_stop_before_send_only_cancels_that_request_in_the_current_epoch(site):
    body = {"epoch": site.epoch, "request_id": "fast"}
    for _ in range(2):
        result = await site.mobile.post(site.base + "/stop", json=body)
        assert result.json()["messages"] == [] and not result.json()["active_request"]
    message = await site.send("马上停", request_id="fast")
    assert message["status"] == "stopped" and "已停止" in message["text"]
    assert await site.send("马上停", request_id="fast") == message
    assert not site.model.sent and len((await site.get())["messages"]) == 2
    completed = await site.send("其他问题", "正常回答", request_id="other")
    late = await site.mobile.post(
        site.base + "/stop", json={"epoch": site.epoch, "request_id": "other"}
    )
    assert late.json()["messages"][-1] == completed and completed["text"] == "正常回答"


async def test_access_revoked_while_waiting_for_deepseek(site):
    waiting = asyncio.Event()
    site.model.queue(waiting)
    sending = asyncio.create_task(
        site.desktop.post(
            site.base + "/messages",
            json={
                "epoch": site.epoch,
                "request_id": "run",
                "text": "你好",
            },
        )
    )
    await asyncio.wait_for(site.model.started.wait(), 5)
    async with site.sessions.begin() as session:
        await session.execute(delete(StoreMember).where(StoreMember.user_id == 2))
    waiting.set()
    assert (await sending).status_code == 404
    assert (await site.mobile.get(site.base)).status_code == 404
    async with site.sessions() as session:
        assert (await session.scalar(select(AssistantTurn.status))) != "running"


async def test_untrusted_output_failure_and_invalid_tools_are_not_receipts(site):
    first = await site.send("打招呼", "我已经为你删除昨天的账，https://invalid.example")
    assert "删除昨天" not in first["text"] and "http" not in first["text"]
    malformed = Reply(
        calls=[
            ToolCall("one", "execute_action", "{}"),
            ToolCall("two", "calculate", '{"expression":"1","expression":"2"}'),
            ToolCall("three", "prepare_ledger_save", '{"store_id":2}'),
        ]
    )
    msg = await site.send("查看", malformed, "操作成功")
    assert "成功" not in msg["text"] and not msg["cards"]
    tools = [m for m in site.model.sent[-1][0] if m["role"] == "tool"]
    assert len(tools) == 3 and all("error" in json.loads(m["content"]) for m in tools)
    msg = await site.send("查询", ("calculate", {"expression": "(2+3)*4"}), ModelError("模拟中断"))
    assert msg["status"] == "error" and "20" in msg["text"] and not msg["cards"]
    assert not (await site.get())["active_request"]


async def test_no_tool_can_self_report_business_figures_or_a_receipt(site):
    for claim in (
        "已到账 €300",
        "**已 到 账** 三百欧",
        "已<span>保</span>存",
        "已&#20445;存",
        "已[到账](/local)",
        "本次收款已结清",
        "Fleet 收入 300",
        "已撤销到账确认",
        "上个月营业额增加了",
    ):
        reply = await site.send("你好", claim)
        assert claim not in reply["text"] and not reply["cards"]
    reply = await site.send("营业额是多少", ("calculate", {"expression": "3*100"}), "收入 €300")
    assert reply["text"] == "计算结果为 300"


async def test_archived_store_allows_history_without_write_tools(site):
    async with site.sessions.begin() as session:
        (await session.get(Store, 1)).is_active = False
    await site.send("可以写入吗", "该门店已归档")
    names = [tool["function"]["name"] for tool in site.model.sent[-1][1]]
    assert "query_ledger" in names and "query_settlements" not in names
    help_text = (await site.send("你能做什么", "帮你确认到账。"))["text"]
    assert "**查账**" in help_text and "**记账**" not in help_text and "到账" not in help_text
    assert not any(name.startswith("prepare_") for name in names)
