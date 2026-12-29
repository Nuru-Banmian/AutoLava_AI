"""Keep income comparisons on one fresh, authorized analytics snapshot."""

import re

from app.assistant.threads import restricted_turn
from app.models.assistant import ActionCard, AssistantTurn

_COMPARISON = re.compile(
    r"对比|比较|环比|同比|相差|差额|差多少|比.{0,14}(?:多|少|高|低|涨|跌|月|日|年)"
)
_FOLLOWUP = re.compile(
    r"(?:那|那么)?(?:现在|目前|这次|这回|补记后|改完后?)?"
    r"(?:还|又)?(?:相?差(?:了)?多少(?:钱|欧元?)?|差额(?:是|有|为|还有)?多少)(?:了|呢)?"
    r"|(?:那|那么)?(?:现在|这次|这回|改完|补记后)呢"
)
_ACK = {"好", "好的", "嗯", "行", "可以", "确认", "确定", "收到", "ok"}


def _compact(question: str) -> str:
    return re.sub(r"[\s,，。！!？?]", "", question).lower()


def is_acknowledgement(question: str) -> bool:
    return _compact(question) in _ACK


def _affects(pair: dict, when: str) -> bool:
    # Ledger receipts use a day, settlements use their entire opening month.
    return any(
        pair[prefix + "start"][: len(when)] <= when <= pair[prefix + "end"][: len(when)]
        for prefix in ("", "compare_")
    )


def followup(
    turn: AssistantTurn,
    recent: list[AssistantTurn],
    cards: dict[int, list[ActionCard]],
    hidden: set[str],
) -> dict | None:
    """Only carry the date pair across related changes, never invoice or wash details."""
    if not _FOLLOWUP.fullmatch(_compact(turn.question)):
        return None
    changed = []
    for prior in recent[:6]:
        if restricted_turn(prior, hidden):
            return None
        business = [c for c in cards[prior.id] if c.kind != "memory"]
        for card in business:
            if card.status == "done" and not hidden.intersection(card.payload.get("sensitive", [])):
                for receipt in card.preview.get("evidence", []):
                    if when := receipt.get("date") or receipt.get("month"):
                        changed.append(when)
        for link in prior.evidence:
            if not (pair := link.get("comparison")):
                continue
            # A second device can enter from Home with an unrelated default
            # range. Only a verified change to these periods overrides it.
            if changed:
                return pair if all(_affects(pair, when) for when in changed) else None
            if not turn.date_range or all(
                turn.date_range.get(k) == pair[k] for k in ("start", "end")
            ):
                return pair
            return None
        if not is_acknowledgement(prior.question) and not business:
            return None
    return None


def _dates(data: dict) -> tuple[str, str]:
    return data["start"], data["end"]


def _pair(current: tuple, previous: tuple, outcomes: list[dict]) -> dict:
    result = {
        "start": current[0],
        "end": current[1],
        "compare_start": previous[0],
        "compare_end": previous[1],
    }
    for outcome in outcomes:
        for block in outcome["blocks"]:
            if block["type"] in ("bar", "table"):
                return {**result, "display": block["type"]}
    return result


def summary_reads(outcomes: list[dict]) -> list[dict]:
    """Include charts generated in later rounds from the same summary snapshots."""
    ids = {
        o["data"]["snapshot_id"]
        for o in outcomes
        if o["data"].get("group_by") == "summary" and "wash" not in o["data"]["current"]
    }
    return [o for o in outcomes if o["data"].get("snapshot_id") in ids]


def comparison_reference(summaries: list[dict]) -> dict | None:
    pairs = {
        (_dates(d["current"]), _dates(d["previous"]))
        for entry in summaries
        if "previous" in (d := entry["data"])
    }
    if len(pairs) != 1:
        return None
    current, previous = pairs.pop()
    return _pair(current, previous, summaries)


def split_comparison(question: str, summaries: list[dict]) -> dict | None:
    """When the model queried two periods separately, re-read them together."""
    if not _COMPARISON.search(question) or any("previous" in o["data"] for o in summaries):
        return None
    periods = sorted({_dates(o["data"]["current"]) for o in summaries if "current" in o["data"]})
    if len(periods) != 2 or periods[0][1] >= periods[1][0]:
        return None
    previous, current = periods
    # Default to chronological change, independent of provider tool call order.
    # Respect an explicitly named earlier month as the subject of “X 月比 Y 月”.
    subject = re.search(r"(\d{1,2})\s*月[^月比]{0,14}比", question)
    if subject and previous[0][5:7] != current[0][5:7] and int(subject[1]) == int(previous[0][5:7]):
        current, previous = previous, current
    result = _pair(current, previous, summaries)
    if "柱状" in question or "对比图" in question:
        result["display"] = "bar"
    return result
