"""Assistant projections of the same accounting results as the analysis page."""

from collections import Counter
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.query_arguments import ONE_DAY, Analysis, Period, month_end
from app.assistant.query_results import analysis_link, coverage_text, ledger_link, money, page_info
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


def _metrics(data: dict) -> dict:
    amount_keys = (
        "total_income",
        "daily_ledger_revenue",
        "confirmed_settlement_income",
        "average_revenue",
        "monthly_average_income",
    )
    metrics = {key: data[key] for key in amount_keys}
    for key in (
        "operating_days",
        "statistical_days",
        "missing_record_days",
        "unreported_days",
        "rest_days",
    ):
        metrics[key] = data["coverage"][key]
    if "wash" in data:
        for key in ("total_wash_count", "covered_days", "average_per_car"):
            metrics[key] = data["wash"][key]
    return metrics


def _compare(current: dict, previous: dict) -> tuple[dict, dict]:
    delta, rate = {}, {}
    baseline = _metrics(previous)
    for key, now in _metrics(current).items():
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


def _summary(period: dict) -> str:
    amount = money(period["total_income"])
    daily = money(period["daily_ledger_revenue"])
    confirmed = money(period["confirmed_settlement_income"])
    text = (
        f"{period['start']} 至 {period['end']} 已知总收入 {amount}，"
        f"台账 {daily}，已确认结算 {confirmed}。{coverage_text(period['coverage'])}。"
    )
    if "wash" in period:
        wash = period["wash"]
        count = wash["total_wash_count"]
        text += (
            f"洗车数量覆盖 {wash['covered_days']} 个经营日，"
            f"{'暂无数据' if count is None else f'合计 {count} 辆'}，"
            f"平均每车收入 {money(wash['average_per_car'])}。"
        )
    return text + period.get("page_note", "")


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
    summary = _summary(current)
    if baseline:
        previous, prior_rows = await _period(session, store, baseline, today, args, evidence, notes)
        _compare_groups(args.group_by, current.get("rows", []), prior_rows)
        delta, rate = _compare(current, previous)
        data.update(previous=previous, delta=delta, change_percent=rate)
        summary += _summary(previous)
        summary += (
            f"总收入差额 {money(delta['total_income'], signed=True)}，"
            f"台账差额 {money(delta['daily_ledger_revenue'], signed=True)}，"
            f"结算差额 {money(delta['confirmed_settlement_income'], signed=True)}。"
        )
    return data, evidence, summary
