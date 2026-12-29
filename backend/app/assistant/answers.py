"""Keep business claims tied to server-side evidence and explicit receipts."""

import re
from decimal import Decimal, InvalidOperation

from app.assistant.memory import redact
from app.assistant.tools import TurnTools

_FALSE_RECEIPT = re.compile(
    r"(?:已(?:经)?|成功|替你|帮你|为你)(?:为你|帮你|替你|把|将|成功|完成|在系统中)*.{0,12}"
    r"(?:记好|记下|记住|保存|提交|执行|入账|记账|确认到账|撤销到账|删除|修改|写入|清空|更新台账)"
    r"|(?:保存|提交|入账|记账|删除|修改|到账确认|取消确认|撤销确认|操作|更新)成功"
    r"|\b(?:i(?:'ve| have)?|successfully) (?:saved|updated|recorded|deleted|confirmed)\b",
    re.I,
)
_NUMBER = r"\d+(?:[.,]\d{3})*(?:[.,]\d{1,2})?"
_AMOUNTS = re.compile(rf"(?:€\s*[-+−]?\s*({_NUMBER})|({_NUMBER})\s*(?:€|欧元?|%|％|辆|笔|天))")
_BUSINESS = re.compile(r"营业额|总收入|日均收入|应收款|待到账|洗车数量|日常营业额|台账金额")
_UNTRUSTED_URL = re.compile(r"(?:https?://|javascript:|data:text/html|<script\b)", re.I)


def _numbers(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in ("record_id", "category_id", "company_id", "id"):
                yield from _numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _numbers(item)
    elif type(value) in (float, int):
        yield abs(Decimal(str(value)))
    elif isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        yield abs(Decimal(value))


def _supported(amount: str, allowed: set[Decimal]) -> bool:
    try:
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", amount):
            return Decimal(re.sub("[.,]", "", amount)) in allowed
        return Decimal(amount.replace(",", ".")) in allowed
    except InvalidOperation:
        return False


def _snapshot(tools: TurnTools) -> str:
    return "\n".join(redact(item) for item in tools.summaries)


def partial_answer(tools: TurnTools, error: str) -> str:
    known = _snapshot(tools)
    return "\n\n".join(
        filter(
            None,
            [
                "已核对的部分\n" + known if known else "",
                error,
                "本轮没有提交业务变更。" if tools.proposals else "",
            ],
        )
    )


def final_answer(tools: TurnTools, answer: str) -> str:
    answer = redact(answer.strip())
    summary = _snapshot(tools)
    drafts = list(tools.proposals.values())
    claims = [a or b for a, b in _AMOUNTS.findall(answer)]
    # If the model inserted a number absent from the actual tool results, substitute
    # the verified summaries. Never turn its free-form text into a success receipt.
    if summary and claims:
        allowed = set(_numbers(tools.results))
        if any(not _supported(value, allowed) for value in claims):
            answer = summary
    elif not summary and claims and _BUSINESS.search(answer) and not drafts:
        answer = "本轮还没有取得可核对的门店数据，请明确需要查询的日期和指标。"
    if _FALSE_RECEIPT.search(answer) or _UNTRUSTED_URL.search(answer):
        answer = summary or ("" if drafts else "本轮没有提交任何操作。请通过页面核对记录。")
    if drafts:
        # Use deterministic confirmation copy instead of echoing guessed before/after values.
        parts = []
        if summary:
            parts.append(summary)
        business = [item for item in drafts if item["kind"] != "memory"]
        if business:
            if any(not item["complete"] for item in business):
                parts.append("请先在卡片中补齐缺少的信息，再逐笔核对。尚未提交。")
            else:
                parts.append(f"有 {len(business)} 笔待核对。请逐笔确认或跳过，当前尚未提交。")
        if len(drafts) > len(business):
            parts.append("请核对记忆建议。只有点击确认后，我才会在今后使用它。")
        answer = "\n\n".join(parts)
    if tools.errors:
        answer += "\n\n核对提示\n" + "\n".join(dict.fromkeys(tools.errors))
    return answer
