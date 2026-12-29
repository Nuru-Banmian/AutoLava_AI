"""Assistant projections of the same accounting results as the analysis page."""

from collections import Counter
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.query_arguments import ONE_DAY, Analysis, Period, month_end
from app.assistant.query_results import (
    analysis_link,
    coverage_text,
    day_text,
    details_text,
    ledger_link,
    money,
    page_info,
    period_metrics,
    quoted,
    wash_text,
)
from app.models.identity import Store
from app.models.ledger import StoreDailyRecord
from app.services.analytics import AnalyticsService
from app.services.business_metrics import rounded_average, rounded_percent
from app.services.ledger_statistics import OPERATING_STATES


def _month_average(start: date, end: date, today: date, total: int | None, days: int) -> int | None:
    if start.day != 1 or end != min(month_end(start), today) or not days or total is None:
        return None
    return rounded_average(total, days)


def _months(raw: dict, period: Period, today: date) -> list[dict]:
    # Include empty calendar months so missing data breaks the line rather than bridging it.
    start, end = period
    months = {row["month"]: row for row in raw["monthly"]}
    days = Counter(row["date"][:7] for row in raw["daily"] if row["is_open"] in OPERATING_STATES)
    rows = []
    while start <= end:
        key = start.isoformat()[:7]
        last = min(month_end(start), end)
        month = months.get(key, {})
        total = month.get("monthly_total_income")
        rows.append(
            {
                "month": key,
                "start": start.isoformat(),
                "end": last.isoformat(),
                "daily_ledger_revenue": month.get("daily_ledger_revenue"),
                "confirmed_settlement_income": month.get("confirmed_settlement_income", 0),
                "total_income": total,
                "operating_days": days[key],
                "monthly_average_income": _month_average(start, last, today, total, days[key]),
            }
        )
        start = last + ONE_DAY
    return rows


def _groups(raw: dict, period: Period, today: date, group: str) -> list[dict]:
    if group == "month":
        return _months(raw, period, today)
    if group == "category":
        return [
            *[dict(row, include_in_total=True) for row in raw["income_composition"]],
            *[dict(row, include_in_total=False) for row in raw["excluded_categories"]],
        ]
    if group == "weekday":
        return [dict(row, weekday="星期" + "一二三四五六日"[row["weekday"]]) for row in raw[group]]
    if group == "weather":
        return raw[group]
    start, end = period
    daily = {row["date"]: row for row in raw["daily"]}
    rows = []
    for index in range((end - start).days + 1):
        day = (start + index * ONE_DAY).isoformat()
        record = daily.get(day, {})
        rows.append(
            {
                "date": day,
                "status": record.get("is_open", "未录入"),
                "daily_revenue": record.get("revenue"),
            }
        )
    return rows


async def _period(
    session: AsyncSession,
    store: Store,
    period: Period,
    today: date,
    args: Analysis,
    evidence: list[dict],
    notes: list[str],
) -> tuple[dict, list[dict]]:
    start, end = period
    raw = await AnalyticsService(session).calculate(
        store_id=store.id,
        start=start,
        end=end,
        category_ids=None,
        company_settlement_enabled=store.company_settlement_enabled,
    )
    coverage = raw["period_coverage"]
    income = raw["income_summary"]
    stats = raw["kpis"]
    known = coverage["statistical_days"] > 0
    confirmed = income["confirmed_settlement_income"]
    total = income["total_income"] if known or confirmed else None
    unreported = [row["date"] for row in raw["daily"] if row["is_open"] == "未统计"]
    data = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "total_income": total,
        "daily_ledger_revenue": income["daily_ledger_revenue"] if known else None,
        "confirmed_settlement_income": confirmed,
        "average_revenue": stats["average_revenue"] if coverage["operating_days"] else None,
        "monthly_average_income": _month_average(
            start, end, today, total, coverage["operating_days"]
        ),
        "coverage": coverage,
        "unreported_dates": unreported[:8],
    }
    # Locate small gaps in this exact snapshot. No second query or inference from today's data.
    if 0 < coverage["missing_record_days"] <= 3:
        recorded = {row["date"] for row in raw["daily"]}
        data["missing_dates"] = [
            day
            for i in range((end - start).days + 1)
            if (day := (start + i * ONE_DAY).isoformat()) not in recorded
        ]
    if len(unreported) > 8:
        data["unreported_note"] = (
            f"未统计共 {len(unreported)} 天，只列出前 8 天。"
            "用 query_ledger 传相同日期、status=未统计、offset=8 继续。"
        )
    rows = []
    if args.group_by != "summary":
        rows = _groups(raw, period, today, args.group_by)
        limit = {"month": 12, "category": 20}.get(args.group_by, 31)
        data["rows"] = rows[args.offset : args.offset + limit]
        data.update(page_info(args.offset, len(data["rows"]), len(rows)))

    # Analytics deliberately exposes no record identity or individual wash counts.
    # Fetch only the additional columns for links and any requested wash coverage.
    evidence.append(analysis_link(start, end))
    if args.group_by == "summary":
        evidence.extend(
            ledger_link(date.fromisoformat(day), "未录入", None)
            for day in data.get("missing_dates", [])
        )
    dates = {day: "未统计" for day in data["unreported_dates"]}
    if args.group_by == "day":
        dates.update({row["date"]: row["status"] for row in data["rows"]})
    if dates or args.include_wash:
        record = StoreDailyRecord
        columns = [record.date, record.identity]
        if args.include_wash:
            columns.append(record.wash_count)
            selector = record.date.between(start, end)
        else:
            selector = record.date.in_([date.fromisoformat(day) for day in dates])
        records = {
            row.date.isoformat(): row
            for row in await session.execute(
                select(*columns).where(record.store_id == store.id, selector)
            )
        }
        for day, status in dates.items():
            item = records.get(day)
            evidence.append(
                ledger_link(date.fromisoformat(day), status, item.identity if item else None)
            )
        if args.include_wash:
            covered = [
                row
                for row in raw["daily"]
                if row["is_open"] in OPERATING_STATES
                and records[row["date"]].wash_count is not None
            ]
            data["wash"] = {
                "covered_days": stats["wash_count_covered_days"],
                "covered_revenue": sum(row["revenue"] for row in covered) if covered else None,
                "coverage_status": stats["wash_count_coverage_status"],
                "total_wash_count": stats["total_wash_count"],
                "average_per_car": stats["average_ticket"],
            }
            if args.group_by == "day":
                for row in data["rows"]:
                    item = records.get(row["date"])
                    row["wash_count"] = item.wash_count if item else None
    if not known:
        notes.append(f"{start} 至 {end} 无已统计台账，不能按零收入推断。")
    return data, rows


def _compare(current: dict, previous: dict) -> tuple[dict, dict]:
    delta, rate = {}, {}
    baseline = period_metrics(previous)
    for key, now in period_metrics(current).items():
        before = baseline[key]
        diff = now - before if before is not None and now is not None else None
        delta[key] = diff
        rate[key] = rounded_percent(diff, before) if diff is not None else None
    if not current["coverage"]["statistical_days"] or not previous["coverage"]["statistical_days"]:
        # One side may have confirmed income but no known ledger amounts at all.
        rate["total_income"] = None
    return delta, rate


def _compare_groups(group: str, current: list[dict], prior: list[dict]) -> None:
    """Use all baseline groups even if an earlier category is off the displayed page."""
    if group not in ("category", "weekday", "weather"):
        return

    def key(row: dict):
        if group == "category":
            return row["category_id"], row["category_name"], row["include_in_total"]
        return row[group]

    metric = "amount" if group == "category" else "average_revenue"
    baseline = {key(row): row for row in prior}
    for row in current:
        previous = baseline.get(key(row), {})
        before = previous.get(metric)
        row["previous_" + metric] = before
        if group != "category":
            row["previous_operating_day_count"] = previous.get("operating_day_count")
        diff = row[metric] - before if before is not None else None
        row["delta"] = diff
        row["change_percent"] = rounded_percent(diff, before) if diff is not None else None


def _row_summary(row: dict, group: str) -> str:
    if group == "day":
        return day_text(row)
    if group == "month":
        return (
            f"{row['month']} 总收入 {money(row['total_income'])}，经营 {row['operating_days']} 天"
        )
    if group == "category":
        section = "收入构成" if row["include_in_total"] else "其他数据（不计入总额）"
        text = f"{section}{quoted(row['category_name'])} {money(row['amount'])}"
    else:
        text = (
            f"{quoted(row[group])} 经营 {row['operating_day_count']} 天，"
            f"经营日均台账营业额 {money(row['average_revenue'])}"
        )
    if row.get("delta") is not None:
        text += "，差额 " + money(row["delta"], signed=True)
    return text


def _period_name(period: dict) -> str:
    start, end = (date.fromisoformat(period[key]) for key in ("start", "end"))
    if start.day == 1 and end == month_end(start):
        return f"{start.year} 年 {start.month} 月"
    return str(start) if start == end else f"{start} 至 {end}"


def _explain_change(delta: dict) -> str:
    """Attribute the observed difference to its two components, never infer its cause."""
    daily = delta["daily_ledger_revenue"]
    settlement = delta["confirmed_settlement_income"]
    if daily is None:
        return "有区间缺少已统计的台账，无法完整拆分差额。"
    if not daily and not settlement:
        return "台账营业额和已确认结算均持平。"
    if daily == -settlement:
        return "台账营业额和已确认结算的变动恰好抵消。"
    larger, smaller = (
        ("台账营业额", "已确认结算")
        if abs(daily) > abs(settlement)
        else ("已确认结算", "台账营业额")
    )
    direction = "降幅" if daily + settlement < 0 else "增幅"
    if daily * settlement < 0:
        movement = "增加" if daily + settlement < 0 else "减少"
        return f"{smaller}{movement}，抵消了{larger}的部分{direction}。"
    if daily == settlement:
        return f"台账营业额和已确认结算各占{direction}的一半。"
    return f"{direction}{'主要' if daily and settlement else '全部'}来自{larger}。"


def _summary(period: dict, group: str) -> str:
    amount = money(period["total_income"])
    daily = money(period["daily_ledger_revenue"])
    confirmed = money(period["confirmed_settlement_income"])
    text = (
        f"{period['start']} 至 {period['end']} 已知总收入 {amount}，"
        f"台账 {daily}，已确认结算 {confirmed}。\n{coverage_text(period['coverage'])}，"
        f"经营日均台账营业额 {money(period['average_revenue'])}。"
    )
    if period["monthly_average_income"] is not None:
        text += f"月度日均收入 {money(period['monthly_average_income'])}。"
    if period["unreported_dates"]:
        dates = "、".join(period["unreported_dates"])
        text += f"\n未统计日期为 {dates}" + (" 等。" if "unreported_note" in period else "。")
    if "wash" in period:
        text += "\n" + wash_text(period["wash"], period["coverage"]["operating_days"])
    text += period.get("page_note", "")
    return text + details_text([_row_summary(r, group) for r in period.get("rows", [])])


async def analytics(
    session: AsyncSession, store: Store, args: Analysis, today: date
) -> tuple[dict, list[dict], str]:
    if args.group_by == "summary" and args.display == "line":
        args = args.model_copy(update={"group_by": "day"})
    if args.group_by == "summary" and args.offset:
        raise HTTPException(422, "汇总无需分页，请先指定 group_by")
    notes = ["按开票月份整笔计入已确认结算，同月各段不可相加。日线和经营日均台账营业额不含结算。"]
    if args.group_by == "category":
        notes.append("按历史分类快照统计。其他数据单列，不计入总额，不能直接视为成本或利润。")
    if args.group_by in ("weather", "weekday"):
        notes.append("仅按经营日分组。样本天数可能不同，相关性不能证明因果。")
    period = args.dates(today, notes)
    baseline = args.baseline(period, today, notes)
    evidence = []
    current, _ = await _period(session, store, period, today, args, evidence, notes)
    data = {"group_by": args.group_by, "current": current, "notes": notes}
    parts = []
    if baseline:
        previous, prior_rows = await _period(session, store, baseline, today, args, evidence, notes)
        _compare_groups(args.group_by, current.get("rows", []), prior_rows)
        delta, rate = _compare(current, previous)
        data.update(previous=previous, delta=delta, change_percent=rate)
        # Keep the direction unambiguous even when the earlier month is the
        # subject of the question. Do not rank equal or unknown totals.
        if gap := delta["total_income"]:
            higher, lower = (current, previous) if gap > 0 else (previous, current)
            fields = ("start", "end", "total_income")
            data["income_comparison"] = {
                "higher": {key: higher[key] for key in fields},
                "lower": {key: lower[key] for key in fields},
                "absolute_gap": abs(gap),
            }
        change = rate["total_income"]
        percent = "" if change is None else f"（{change:g}%）".replace("-", "−")
        headline = (
            "已知金额不足，暂时无法比较总收入。"
            if delta["total_income"] is None
            else f"总收入差额 {money(delta['total_income'], signed=True)}{percent}。"
        )
        parts.append(
            f"{_period_name(current)}已知总收入 {money(current['total_income'])}，"
            f"{_period_name(previous)}为 {money(previous['total_income'])}。\n"
            f"{headline}{_explain_change(delta)}"
            f"台账差额 {money(delta['daily_ledger_revenue'], signed=True)}，"
            f"已确认结算差额 {money(delta['confirmed_settlement_income'], signed=True)}。"
        )
        parts.append("本期 " + _summary(current, args.group_by))
        parts.append("对比期 " + _summary(previous, args.group_by))
    else:
        parts.append(_summary(current, args.group_by))
    parts.append("".join(notes))
    return data, evidence, "\n\n".join(parts)
