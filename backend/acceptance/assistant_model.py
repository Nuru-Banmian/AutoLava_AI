"""Deterministic provider substitute used by the isolated acceptance server only."""

import asyncio
import json
from uuid import uuid4

from app.assistant.deepseek import Reply, ToolCall


async def complete(messages, tools):
    if messages[-1]["role"] == "tool":
        response = json.loads(messages[-1]["content"])
        if "error" in response:
            return Reply(text=response["error"])
        if "delta" in response:
            delta = response["delta"]["total_income"]
            return Reply(text=f"核对结果，11 月比 10 月少了 {abs(delta)} 欧。请检查未统计日期。")
        return Reply(text="请核对查询结果。")
    question = messages[-1]["content"]
    if question == "等一下":
        await asyncio.sleep(20)
        return Reply(text="超时后不应出现")
    if question == "比较这两个月" or question == "现在差多少":
        args = {
            "start": "2025-11-01",
            "end": "2025-11-30",
            "compare": "last_month",
            "display": "bar",
        }
        name = "query_analytics"
    elif question == "记住我的偏好":
        args = {"category": "preference", "text": "回答时先给结论"}
        name = "propose_memory"
    elif question == "12 号改成 510 欧":
        args = {"date": "2025-11-12", "daily_revenue": 510}
        name = "prepare_ledger_save"
    elif question == "删除 12 号的台账":
        args = {"date": "2025-11-12"}
        name = "prepare_ledger_delete"
    elif question in ("确认测试公司到账", "撤销测试公司到账"):
        args = {"opening_month": "2025-11", "amount": 300, "company_name": "测试公司"}
        name = (
            "prepare_settlement_confirm"
            if question.startswith("确认")
            else "prepare_settlement_revoke"
        )
    elif question == "哪些公司还没到账":
        name, args = "query_settlements", {"status": "pending", "display": "table"}
    else:
        return Reply(text="你好，今天想核对哪一笔？")
    return Reply(calls=[ToolCall(uuid4().hex, name, json.dumps(args, ensure_ascii=False))])
