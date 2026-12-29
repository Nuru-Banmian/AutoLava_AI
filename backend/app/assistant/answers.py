"""Keep the model reply separate from the server's accounting details and tool status."""

import re
from html import unescape
from unicodedata import normalize

from app.assistant.deepseek import ModelError
from app.assistant.memory import redact
from app.assistant.tools import TurnTools

_FALSE_RECEIPT = re.compile(
    r"(?:已(?:经)?|成功)(?:为你|帮你|替你|成功|完成|在系统中)*(?:(?:把|将)[^。！？，,：:\n]{0,12})?"
    r"(?:记好|记下|记住|保存|提交|执行|入账|记账|收款|收齐|结清|撤销|删除|修改|写入|清空|更新"
    r"|(?:确认)?到[账帐](?!的|和|及|记录)|确认(?=$|[。！!，,€\d]))"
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
    r"\d(?![\d日天周月年号])|[€%]|[零〇一二两三四五六七八九十百千万亿]+(?:欧|元|辆)|"
    r"增加|减少|上涨|下降|涨了|跌了|持平|已收|已付|结清|没有记录"
)
_UNTRUSTED_URL = re.compile(r"(?:https?://|javascript:|data:text/html|<script\b)", re.I)


def _unsupported_claim(tools: TurnTools, answer: str) -> bool:
    normalized = normalize("NFKC", unescape(answer))
    # Markdown can join text separated by tags, link syntax and formatting markers.
    # An ordered list marker is not a store figure.
    visible = re.sub(r"(?m)^ {0,3}\d{1,9}[.)][ \t]+", "", normalized)
    visible = re.sub(r"<[^>\n]*>|\]\([^()\n]*\)", "", visible)
    compact = re.sub(r"[\s*_~\x60\[\]\\\u200b-\u200f\ufeff]", "", visible)
    if _UNTRUSTED_URL.search(normalized) or _UNTRUSTED_URL.search(compact):
        return True
    # A query can legitimately describe e.g. 已确认结算 or 已到账. Keep the
    # existing receipt guard for drafts and turns with no verified store data.
    store_read = any("snapshot_id" in read["data"] for read in tools.reads)
    if (tools.proposals or not store_read) and (
        _FALSE_RECEIPT.search(normalized) or _FALSE_RECEIPT.search(compact)
    ):
        return True
    return bool(
        not store_read
        and not tools.proposals
        and _BUSINESS.search(tools.question + compact)
        and _FACT.search(compact)
    )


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
    details = _snapshot(tools)
    if tools.errors:
        warnings = "核对提示\n" + "\n".join(dict.fromkeys(tools.errors))
        details = "\n\n".join(filter(None, [details, warnings]))
    if _unsupported_claim(tools, answer):
        if tools.proposals:
            # Do not let a model's false success claim stand in for a receipt.
            return "\n\n".join(filter(None, [details, "尚未提交。请核对下方卡片。"]))
        if details:
            return details
        raise ModelError("回答中有未经核实的信息，请重新提问。")
    if details:
        tools.brief_markdown = answer
        return details
    return answer
