"""Keep invoice matching and whole-payment eligibility independent of model guesses."""

import re
from unicodedata import normalize

from fastapi import HTTPException
from sqlalchemy.sql.elements import ColumnElement

from app.models.settlement import SettlementRecord

_MAINTENANCE = re.compile(
    r"登记|补登|补录|录入|添加|新建|新增|创建|开具|改|编辑|调整|删除|删掉|"
    r"移除|归档|恢复|维护|管理|重命名"
)
_INVOICE = re.compile(r"发票|开票(?:记录|金额|月份)?|结算公司")
_PARTIAL = re.compile(
    r"部分(?:到账|付款|款|收)|(?:只|仅|才|先)(?:是|有|先|实际|已经)?(?:收|付|到|给|打|转)|"
    r"一部分|一半|半款|分期|分批|首款|首付|定金|订金|预付|预收|"
    r"(?:未|没|不)(?:有)?(?:全额|全部|完全|收齐|收清|收全|付清|付完|结清|收完|到账|到齐)|"
    r"欠款|仍欠|还欠|尚欠|还差|差了|还缺|不足|尚余|还剩|剩余|余款|未付|待付|少收|少付|"
    r"(?:尚有|剩下?|差|欠)€?\d|未到齐|没到齐|未结清|未收款|未收到|没收到|"
    r"partial(?:ly)?|instal+ment|outstanding",
    re.IGNORECASE,
)
_NUMBER = r"[0-9]{1,10}(?:\.[0-9]{3})*"
_PAYMENT = re.compile(
    rf"(?:€|EUR|实收|收到|收了|实付|付了|到账|到款|转了|打了|票面(?:金额)?|应收|金额|这[张笔])"
    rf"\s*(?:了|是|为)?\s*({_NUMBER})(?![0-9年月日号笔张\-])|"
    rf"(?<![0-9.])({_NUMBER})\s*(?:欧元?|€|EUR|元|块|的?(?:发票|开票记录))",
    re.I,
)
_MULTIPLE = re.compile(
    r"分别|各自|每笔|每张|两[笔张]|多[笔张]|[2-9三四五六七八九十][笔张]|另[一有]|都(?:已|全|到|收)|均(?:已|全|到|收)"
)


def invoice_maintenance(question: str) -> bool:
    for clause in re.split(r"[，,。；;！？\n]", question):
        if not _INVOICE.search(clause):
            continue
        for action in _MAINTENANCE.finditer(clause):
            prefix = clause[: action.start()].strip()
            if not re.search(
                r"(?:已(?:经)?|不用|不要|无需|不必|别|不)(?:再|人工|手动|帮我)?$", prefix
            ):
                return True
    return False


def require_whole_payment(question: str, draft: dict) -> None:
    text = normalize("NFKC", question)
    if _PARTIAL.search(re.sub(r"\s", "", text)):
        raise HTTPException(422, "只能确认整笔到账。部分收款请保留待到账，收齐整笔后再确认。")
    amounts = {int((a or b).replace(".", "")) for a, b in _PAYMENT.findall(text)}
    if not amounts:
        return
    # Check against the actual candidate records, even if the model omitted
    # an amount or supplied the full face value instead of the amount received.
    candidates = draft["payload"]["candidates"].values()
    clauses = re.split(r"[,。;、\n]", text)
    independent = (
        _MULTIPLE.search(text)
        or sum(bool(_PAYMENT.search(c) and re.search("到账|收齐|收到|全额", c)) for c in clauses)
        > 1
    )
    if (len(amounts) > 1 and not independent) or any(
        c["amount"] not in amounts for c in candidates
    ):
        raise HTTPException(
            422, "请逐笔核对开票金额和实收金额，确认是否整笔收齐。部分到账不能确认。"
        )


def company_matches(name: str) -> ColumnElement[bool]:
    normalized = " ".join(name.split())
    if not normalized:
        raise HTTPException(422, "请提供已登记的结算公司名称")
    return SettlementRecord.company_name.collate("NOCASE") == normalized
