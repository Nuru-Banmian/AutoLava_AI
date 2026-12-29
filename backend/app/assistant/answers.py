"""Keep business claims tied to server-side evidence and explicit receipts."""

import re
from html import unescape
from unicodedata import normalize

from app.assistant.briefs import verified_brief
from app.assistant.memory import redact
from app.assistant.tools import TurnTools

_FALSE_RECEIPT = re.compile(
    r"(?:已(?:经)?|成功|替你|帮你|为你)(?:为你|帮你|替你|把|将|成功|完成|在系统中)*.{0,12}"
    r"(?:记好|记下|记住|保存|提交|执行|入账|记账|到账|到帐|收款|收齐|结清|确认|撤销|删除|修改|写入|清空|更新)"
    r"|(?:保存|提交|入账|记账|删除|修改|到账|到帐|收款|确认|撤销|操作|更新)(?:成功|完成|了)"
    r"|\b(?:i(?:'ve| have)?|successfully|already|has been|was) "
    r"(?:saved|updated|recorded|deleted|confirmed|credited|paid|received)\b",
    re.I,
)
_BUSINESS = re.compile(
    r"营业|收入|营收|收益|进账|结算|开票|发票|应收|到账|到帐|收款|洗车|每车|台账|"
    r"日均|差额|未统计|未录入|经营日|休息|turnover|invoice|revenue|settlement|payment",
    re.I,
)
_FACT = re.compile(
    r"\d|[€%]|[零〇一二两三四五六七八九十百千万亿]+(?:欧|元|辆|笔|天)|"
    r"增加|减少|上涨|下降|涨了|跌了|持平|已收|未收|已付|结清|查到|查出|显示|没有记录"
)
_UNTRUSTED_URL = re.compile(r"(?:https?://|javascript:|data:text/html|<script\b)", re.I)


def _advice(tools: TurnTools, analysis: str) -> str:
    # Let the model prioritize a relevant check, never supply an amount,
    # direction, status, date, or free-form business claim to the renderer.
    checks = {}
    for result in tools.results:
        if "pending_amount" in result:
            checks["应收|到账|结算"] = "请按开票月份逐笔核对应收款和银行流水。"
        for period in (result.get("current", result), result.get("previous", {})):
            coverage = period.get("coverage", {})
            if coverage.get("unreported_days"):
                checks["未统计"] = "建议先核对未统计日期，再判断营业变化。"
            if coverage.get("missing_record_days"):
                checks["未录入|漏记"] = "请核对未录入日期是否漏记，不能当成零收入。"
            if "wash" in period:
                checks["洗车|每车"] = "请先核对记录洗车数量的经营日，再比较平均每车收入。"
        if "previous" in result:
            checks["经营日|日均"] = "建议对照经营日数和台账日均，分别核对台账和公司结算。"
        if result.get("group_by") == "category":
            checks["分类"] = "请对照原台账核对各分类是否计入当日营业额。"
        if result.get("group_by") in ("weather", "weekday"):
            checks["天气|星期"] = "请先比较各组经营日数，再核对同期的天气和事件。"
    if not checks:
        return ""
    # Prefer a proposed next step over incidental terms in a longer explanation.
    suggestions = re.split("建议|请|可以先|优先", analysis)
    focus = "。".join(suggestions[1:]) or analysis
    for key, text in checks.items():
        if re.search(key, focus):
            return text
    return next(iter(checks.values()))


def _capabilities(tools: TurnTools) -> str:
    names = {t["function"]["name"] for t in tools.context.tools}
    lines = [
        "- **查账**，查当前门店的收入和漏记日期。",
        "- **分析**，比较两段时间的收入，查看图表和原始记录。",
    ]
    if "prepare_ledger_save" in names:
        lines.append("- **记账**，准备补记、修改或单笔删除的草稿。")
    if "query_settlements" in names:
        lines.append("- **核对发票**，查询待到账款项，准备确认或撤销到账。")
    if "prepare_ledger_save" in names:
        lines.append("\n每笔变更都要你点确认，删除需要二次确认。")
    return "\n".join(lines)


def _chat(tools: TurnTools, answer: str) -> str:
    normalized = normalize("NFKC", unescape(answer))
    # Markdown can join text separated by tags, link syntax and formatting markers.
    # An ordered list marker is not a store figure.
    visible = re.sub(r"(?m)^ {0,3}\d{1,9}[.)][ \t]+", "", normalized)
    visible = re.sub(r"<[^>\n]*>|\]\([^()\n]*\)", "", visible)
    compact = re.sub(r"[\s*_~\x60\[\]\\\u200b-\u200f\ufeff]", "", visible)
    unsafe = (
        _FALSE_RECEIPT.search(normalized)
        or _FALSE_RECEIPT.search(compact)
        or _UNTRUSTED_URL.search(normalized)
        or _UNTRUSTED_URL.search(compact)
    )
    unverified = _BUSINESS.search(tools.question + compact) and _FACT.search(compact)
    # A description like '可以帮你记账' may trip the receipt guard. Keep that guard
    # intact and describe only the actions authorized for this store instead.
    if (unsafe or unverified) and re.search(
        r"(?:你|助手)(?:现在|都|具体)*(?:可以|能)(?:帮我)?做(?:什么|啥|哪些)|有哪些功能",
        tools.question,
    ):
        return _capabilities(tools)
    if unsafe:
        return "本轮没有提交任何操作。请通过页面核对记录。"
    if unverified:
        return "本轮还没有取得可核对的门店数据，请明确需要查询的日期和指标。"
    return answer


def _snapshot(tools: TurnTools) -> str:
    return "\n\n".join(redact(item) for item in tools.summaries)


def partial_answer(tools: TurnTools, error: str) -> str:
    known = _snapshot(tools)
    return "\n\n".join(
        filter(
            None,
            [
                "已核对的部分\n" + known if known else "",
                error,
                "核对提示\n" + "\n".join(dict.fromkeys(tools.errors)) if tools.errors else "",
                "本轮没有提交业务变更。" if error and tools.proposals else "",
            ],
        )
    )


def final_answer(tools: TurnTools, answer: str) -> str:
    answer = redact(answer.strip())
    summary = _snapshot(tools)
    drafts = list(tools.proposals.values())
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
    elif summary:
        if not tools.errors:
            tools.brief_markdown = verified_brief(tools.results, answer)
        answer = "\n\n".join(filter(None, (summary, _advice(tools, answer))))
    else:
        answer = _chat(tools, answer)
    if tools.errors:
        answer += "\n\n核对提示\n" + "\n".join(dict.fromkeys(tools.errors))
    return answer
