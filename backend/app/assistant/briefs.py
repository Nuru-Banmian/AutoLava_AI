"""Verified, short Markdown answers. Full accounting snapshots remain available separately."""

import re
from datetime import date

from app.assistant.query_arguments import month_end
from app.assistant.query_results import money, wash_text

_DETAIL_REQUEST = re.compile(
    "明细|详细|逐[笔日]|口径|计算过程|按天|哪些|哪几|天气|事件|分类|列出|每天的"
)


def _period(start: str, end: str) -> str:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    month = f"{first.year} 年 {first.month} 月"
    if first.day == 1 and last == month_end(first):
        return month
    if first == last:
        return f"{month} {first.day} 日"
    if start[:7] == end[:7]:
        return f"{month} {first.day}–{last.day} 日"
    return f"{start} 至 {end}"


def _gaps(period: dict) -> str:
    parts = []
    for key, field, label in (
        ("unreported_days", "unreported_dates", "未统计"),
        ("missing_record_days", "missing_dates", "未录入"),
    ):
        count = period["coverage"][key]
        if not count:
            continue
        days = period.get(field, [])
        if count == len(days) and count <= 3:
            if period["start"][:4] == period["end"][:4]:
                dates = [date.fromisoformat(day) for day in days]
                days = [f"{day.month} 月 {day.day} 日" for day in dates]
            parts.append("、".join(days) + label)
        else:
            parts.append(f"{count} 天{label}")
    return "，".join(parts)


def _comparison(data: dict) -> list[str]:
    now, prior, delta = data["current"], data["previous"], data["delta"]
    diff = delta["total_income"]
    lines = [
        "**已知金额不足，暂时无法比较总收入。**"
        if diff is None
        else f"**总收入差额 {money(diff, signed=True)}**。"
    ]
    lines.append(
        "，".join(
            f"{_period(p['start'], p['end'])} {money(p['total_income'])}" for p in (now, prior)
        )
        + "。"
    )
    daily, settlement = delta["daily_ledger_revenue"], delta["confirmed_settlement_income"]
    if daily is not None and (daily or settlement):
        lines.append(
            "，".join(
                f"{name} {money(value, signed=True)}"
                for name, value in (("台账", daily), ("已确认结算", settlement))
                if value
            )
            + "。"
        )
    gaps = [
        name + " " + gap
        for name, period in (("本期", now), ("对比期", prior))
        if (gap := _gaps(period))
    ]
    if gaps:
        advice = "建议先核对未统计日期。" if any("未统计" in gap for gap in gaps) else ""
        lines.append("。".join(gaps) + "。" + advice)
    return lines


def _income(period: dict, question: str) -> list[str]:
    label = _period(period["start"], period["end"])
    gap = _gaps(period)
    daily = period["daily_ledger_revenue"]
    confirmed = period.get("confirmed_settlement_income", 0)
    total = period.get("total_income", daily)
    if re.search(
        "经营[日天]|营业天数|营业了?几天|开了?几天|经营了?几天", question
    ) and not re.search("平均|收入|日均|营业额", question):
        lines = [f"经营 **{period['coverage']['operating_days']} 天**（{label}）"]
    elif "wash" in period:
        wash = period["wash"]
        text = wash_text(wash, period["coverage"]["operating_days"])
        lines = [f"**{label}** {text}"]
    elif re.search("日均|平均每天|每天平均", question):
        monthly = "月度日均" in question and "monthly_average_income" in period
        metric = "月度日均收入" if monthly else "经营日均台账营业额"
        value = period["monthly_average_income" if monthly else "average_revenue"]
        lines = [f"{metric} **{money(value)}**（{label}）"]
    elif period["start"] == period["end"] and period["coverage"]["rest_days"] and not confirmed:
        return [f"{label}**休息**，台账营业额 **{money(daily)}**。"]
    elif period["start"] == period["end"] and gap and total is None:
        status = "未录入" if period["coverage"]["missing_record_days"] else "未统计"
        return [f"{label}**{status}**，收入未知。"]
    elif re.search("台账|营业额", question) and not re.search("总收入|结算|构成|拆分", question):
        lines = [f"台账营业额 **{money(daily)}**（{label}）"]
    elif total is None:
        lines = [f"{label}**暂无收入数据**。"]
    else:
        metric = "收入" if "total_income" in period else "台账营业额"
        known = "已知" if gap else ""
        lines = [f"{known}{metric} **{money(total)}**（{label}）"]
        if "total_income" in period and (confirmed or re.search("构成|拆分|结算", question)):
            lines.append(f"台账 {money(daily)}，按开票月计入已确认结算 {money(confirmed)}。")
    if gap:
        lines.append(f"**{gap}**。")
    return lines


def reply_lines(data: dict, question: str) -> list[str]:
    """Only abbreviate when the short version answers the query without hiding a filter or warning."""
    if _DETAIL_REQUEST.search(question) or data.get("offset"):
        return []
    limits = [note for note in data.get("notes", []) if "只统计到" in note]
    if data.get("group_by") == "summary":
        if "previous" in data:
            if "wash" in data["current"] or re.search("日均|经营日|平均", question):
                return []
            return _comparison(data) + limits
        return _income(data["current"], question) + limits
    if "status_filter" in data and "daily_ledger_revenue" in data and not data["status_filter"]:
        if any("income_mode" in row for row in data["rows"]):
            return []
        period = dict(data)
        for status, key in (("未统计", "unreported_dates"), ("未录入", "missing_dates")):
            period[key] = [r["date"] for r in data["rows"] if r["status"] == status]
        return _income(period, question) + limits
    if "records" in data and data["total"] and not data["company_filter"]:
        first, last = data["start_month"], data["end_month"]
        label = first if first == last else f"{first} 至 {last}"
        amounts = [
            f"{name} **{money(data[key])}**"
            for key, name in (
                ("pending_amount", "待到账"),
                ("confirmed_settlement_income", "已确认"),
            )
            if key in data
        ]
        return [f"{label} 开票 {data['total']} 笔，" + "，".join(amounts) + "。"]
    return []


def verified_brief(results: list[dict], markdown: str) -> str | None:
    # show_chart only re-displays a snapshot. Do not silently drop independent queries.
    reads = [r for r in results if "display" not in r]
    if not reads or not (lines := reads[0].get("reply_lines")):
        return None
    if any(r.get("reply_lines") != lines for r in reads[1:]):
        return None
    # Permit the provider's paragraph and list formatting only for the exact verified
    # claims in their original order. A changed sign, omitted gap or extra receipt fails.
    proposed = [line.rstrip() for line in markdown.splitlines() if line.strip()]
    if [re.sub(r"^(?:[-*+] |[1-9]\. )", "", line) for line in proposed] == lines:
        return markdown
    return "\n\n".join(lines)


# Existing snapshots predate missing_dates. Do not infer past gaps from live records.
_LEGACY_INCOME = re.compile(
    r"(\d{4}-\d\d-\d\d) 至 (\d{4}-\d\d-\d\d) 已知总收入 (€[\d.]+)，台账 \3，已确认结算 €0。\n"
    r"经营 \d+ 天，未统计 0 天，未录入 (\d+) 天，经营日均台账营业额 (?:€[\d.]+|暂无数据)。\n\n"
    r"按开票月份整笔计入已确认结算，同月各段不可相加。日线和经营日均台账营业额不含结算。"
    r"(?:\n\n请核对未录入日期是否漏记，不能当成零收入。)?"
)


def legacy_brief(text: str, question: str) -> str | None:
    if _DETAIL_REQUEST.search(question) or re.search(
        "经营|平均|日均|台账|结算|构成|拆分", question
    ):
        return None
    if match := _LEGACY_INCOME.fullmatch(text):
        start, end, amount, missing = match.groups()
        try:
            label = _period(start, end)
        except ValueError:
            return None
        if missing != "0":
            return f"已知收入 **{amount}**（{label}）\n\n**{missing} 天未录入**。"
        return f"收入 **{amount}**（{label}）"
    return None
