"""Deterministic provider substitute used by the isolated acceptance server only."""

import asyncio
import json
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.assistant.deepseek import Reply, ToolCall


async def complete(messages, tools, *, invoice_amount=300):
    question = next(m["content"] for m in reversed(messages) if m["role"] == "user")
    if messages[-1]["role"] == "tool":
        response = json.loads(messages[-1]["content"])
        if "error" in response:
            return Reply(text=response["error"])
        current = response.get("current", {})
        if current.get("start") == "2025-12-28" and current.get("total_income") == 290:
            return Reply(text="这两天记了 **€290**，**12 月 28 日未录入**。")
        if "delta" in response and response["current"]["start"] == "2025-11-01":
            if question == "为什么？":
                settlement = response["delta"]["confirmed_settlement_income"]
                ledger = response["delta"]["daily_ledger_revenue"]
                return Reply(
                    text=(
                        f"看两部分的变化，**结算 {settlement:+} 欧**，台账 {ledger:+} 欧。"
                        "\n\n> [!NOTE]\n> 这里对比的是已录入的收入。"
                    )
                )
            delta = response["delta"]["total_income"]
            direction = "少了" if delta < 0 else "多了"
            comparison = f"**{direction} €{abs(delta)}**" if delta else "持平"
            return Reply(text=f"按已录入的账，11 月比 10 月{comparison}。")
        return Reply(text="请核对查询结果。")
    if question == "今天是星期几？":
        facts = json.loads(messages[1]["content"].split("\n", 1)[1])
        return Reply(text=f"今天是**{facts['星期']}**。")
    if question == "等一下":
        await asyncio.sleep(20)
        return Reply(text="超时后不应出现")
    if question == "12 月 28 至 29 日收入多少":
        name, args = "query_analytics", {"start": "2025-12-28", "end": "2025-12-29"}
    elif question == "给我整理桌面的建议":
        return Reply(text="先**清空桌面**。\n\n- 文件归档\n- 工具归位")
    elif question in ("比较这两个月", "现在差多少", "比较 2025 年 11 月和 10 月", "为什么？"):
        args = {
            "start": "2025-11-01",
            "end": "2025-11-30",
            "compare": "last_month",
            "display": "bar",
        }
        name = "query_analytics"
    elif question == "本月收入怎么构成":
        name, args = "query_analytics", {"period": "this_month", "display": "table"}
    elif question == "和上月同期比":
        name, args = (
            "query_analytics",
            {"period": "this_month", "compare": "previous_same_period", "display": "bar"},
        )
    elif question == "帮我补记昨天":
        yesterday = datetime.now(ZoneInfo("Europe/Rome")).date() - timedelta(days=1)
        name, args = "prepare_ledger_save", {"date": yesterday.isoformat(), "is_open": "营业"}
    elif question == "画最近七天的折线图":
        today = datetime.now(ZoneInfo("Europe/Rome")).date()
        name, args = (
            "query_ledger",
            {
                "start": (today - timedelta(days=6)).isoformat(),
                "end": today.isoformat(),
                "display": "line",
            },
        )
    elif question == "记住我的偏好":
        args = {"category": "preference", "text": "回答时先给结论"}
        name = "propose_memory"
    elif question in ("12 号改成 510 欧", "12 号改成 520 欧"):
        args = {"date": "2025-11-12", "daily_revenue": 520 if "520" in question else 510}
        name = "prepare_ledger_save"
    elif question == "删除 12 号的台账":
        args = {"date": "2025-11-12"}
        name = "prepare_ledger_delete"
    elif question in ("确认测试公司到账", "撤销测试公司到账"):
        args = {"opening_month": "2025-11", "amount": invoice_amount, "company_name": "测试公司"}
        name = (
            "prepare_settlement_confirm"
            if question.startswith("确认")
            else "prepare_settlement_revoke"
        )
    elif question == "哪些公司还没到账":
        name, args = "query_settlements", {"status": "pending", "display": "table"}
    else:
        return Reply(
            text="目前是离线演示，只响应预设问题。试试“比较这两个月”“12 号改成 520 欧”或“现在差多少”。"
        )
    return Reply(calls=[ToolCall(uuid4().hex, name, json.dumps(args, ensure_ascii=False))])
