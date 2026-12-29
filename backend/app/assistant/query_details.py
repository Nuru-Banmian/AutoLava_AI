"""Scoped ledger and invoice detail projections with full-set totals."""

import json
from datetime import date

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.query_arguments import ONE_DAY, Ledger, Settlements
from app.assistant.query_results import (
    analysis_link,
    coverage_text,
    day_text,
    details_text,
    ledger_link,
    money,
    page_info,
    quoted,
    wash_text,
)
from app.assistant.settlement_match import company_matches
from app.models.identity import Store, User
from app.models.ledger import StoreDailyRecord
from app.models.settlement import SettlementRecord
from app.services.access import require_company_settlement_access
from app.services.business_metrics import rounded_average
from app.services.ledger import LedgerService
from app.services.ledger_statistics import OPERATING_STATES, period_coverage
from app.services.settlement import SettlementRecordService
from app.services.weather import LEGACY_WEATHER_LABEL, is_legacy_weather


async def _ledger_details(
    session: AsyncSession,
    store: Store,
    day: date,
    record: StoreDailyRecord | None,
    item_offset: int,
) -> dict:
    config = await LedgerService(session).form_config(store=store, record_date=day)
    fields = {"income_mode": "composed" if config["enabled"] else "legacy_total"}
    if record:
        fields["activity"] = record.activity
        fields["weather"] = (
            LEGACY_WEATHER_LABEL if is_legacy_weather(record.weather) else record.weather
        )
    if config["enabled"]:
        amounts = {item.category_id: item.amount for item in record.items} if record else {}
        items = [
            {
                "category_id": item["category_id"],
                "name": item["name"],
                "include_in_total": item["include_in_total"],
                "amount": amounts.get(item["category_id"]),
            }
            for item in config["items"]
            if item["is_active"]
        ]
        fields["items"] = items[item_offset : item_offset + 32]
        if item_offset or len(items) > 32:
            fields["item_page"] = page_info(item_offset, len(fields["items"]), len(items))
    return fields


async def ledger(
    session: AsyncSession, store: Store, args: Ledger, today: date
) -> tuple[dict, list[dict], str]:
    notes = []
    start, end = args.dates(today, notes)
    if args.item_offset and start != end:
        raise HTTPException(422, "续查分类请指定单个日期，即 start 与 end 相同")
    if args.item_offset and not args.details:
        raise HTTPException(422, "续查分类请同时开启 details")
    model = StoreDailyRecord
    columns = [model.date, model.identity, model.is_open, model.daily_revenue]
    if args.include_wash:
        columns.append(model.wash_count)
    records = (
        await session.execute(
            select(*columns).where(model.store_id == store.id, model.date.between(start, end))
        )
    ).all()
    coverage = period_coverage(records, start, end)
    by_date = {row.date: row for row in records}
    matches = []
    for index in range(coverage["interval_days"]):
        day = start + index * ONE_DAY
        record = by_date.get(day)
        status = record.is_open if record else "未录入"
        if not args.status or status == args.status:
            matches.append((day, status, record))

    # Include the correct historical category configuration only for the displayed days.
    page = matches[args.offset : args.offset + (4 if args.details else 31)]
    full = {}
    if args.details and page:
        full = {
            record.date: record
            for record in await session.scalars(
                select(model)
                .where(model.store_id == store.id, model.date.in_([entry[0] for entry in page]))
                .execution_options(populate_existing=True)
            )
        }
    evidence = []
    rows = []
    characters = 0
    for day, status, record in page:
        row = {
            "date": day.isoformat(),
            "status": status,
            "daily_revenue": record.daily_revenue if record else None,
        }
        if args.include_wash:
            row["wash_count"] = record.wash_count if record else None
        if args.details:
            row.update(await _ledger_details(session, store, day, full.get(day), args.item_offset))
            characters += len(json.dumps(row, ensure_ascii=False))
            if characters > 15_000 and rows:
                break
            if "item_page" in row:
                notes.append(
                    f"{day} 分类{row['item_page']['page_note']}请指定该日并用 item_offset 续查，"
                    "或打开原记录核对。"
                )
        rows.append(row)
        evidence.append(ledger_link(day, status, record.identity if record else None))
    if start != end:
        evidence.append(analysis_link(start, end))

    known = [r for _, _, r in matches if r and r.daily_revenue is not None]
    operating = [r for r in known if r.is_open in OPERATING_STATES]
    amount = sum(r.daily_revenue for r in known) if known else None
    data = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "coverage": coverage,
        "status_filter": args.status,
        "rows": rows,
        "daily_ledger_revenue": amount,
        "operating_days": len(operating),
        "average_revenue": (
            rounded_average(sum(r.daily_revenue for r in operating), len(operating))
            if operating
            else None
        ),
        "notes": notes,
        **page_info(args.offset, len(rows), len(matches)),
    }
    if args.status:
        notes.append("覆盖天数按整个区间计算，金额和经营日按全部匹配日期计算。")
    if args.include_wash:
        covered = [r for r in operating if r.wash_count is not None]
        count = sum(r.wash_count for r in covered) if covered else None
        revenue = sum(r.daily_revenue for r in covered) if covered else None
        data["wash"] = {
            "covered_days": len(covered),
            "covered_revenue": revenue,
            "total_wash_count": count,
            "average_per_car": rounded_average(revenue, count) if count else None,
        }
    status = f"筛选「{args.status}」" if args.status else ""
    label = f"{start} 至 {end}" if start != end else str(start)
    summary = (
        f"{label} {status}台账合计 {money(amount)}，"
        f"经营日均台账营业额 {money(data['average_revenue'])}。"
        f"整个区间{coverage_text(coverage)}。"
    )
    if args.include_wash:
        summary += "\n" + wash_text(data["wash"], data["operating_days"])
    summary += data.get("page_note", "") + "".join(n for n in notes if "item_offset" not in n)
    summary += details_text([day_text(row) for row in rows])
    return data, evidence, summary


async def settlements(
    session: AsyncSession,
    store: Store,
    user: User,
    args: Settlements,
) -> tuple[dict, list[dict], str]:
    _, store = await require_company_settlement_access(session, user_id=user.id, store_id=store.id)
    service = SettlementRecordService(session, store=store, actor_id=user.id)
    record = SettlementRecord
    filters = [record.store_id == store.id]
    if args.opening_month:
        if args.start_month or args.end_month:
            raise HTTPException(422, "请指定单个开票月份或一段月份，不要混用")
        first = last = service.validated_month(args.opening_month)
    elif args.start_month or args.end_month:
        if not (args.start_month and args.end_month):
            raise HTTPException(422, "请同时提供开票起止月份")
        first = service.validated_month(args.start_month)
        last = service.validated_month(args.end_month)
        if first > last:
            raise HTTPException(422, "开票起始月份不能晚于结束月份")
    else:
        first = last = None
    if first:
        filters.append(record.opening_month.between(first, last))
    if args.status != "all":
        filters.append(record.status == args.status)
    if args.company_name:
        filters.append(company_matches(args.company_name))

    totals = (
        await session.execute(
            select(
                record.status,
                func.count(),
                func.sum(record.amount),
                func.min(record.opening_month),
                func.max(record.opening_month),
            )
            .where(*filters)
            .group_by(record.status)
        )
    ).all()
    amounts = {status: amount for status, _, amount, _, _ in totals}
    count = sum(row[1] for row in totals)
    records = await session.scalars(
        select(record)
        .where(*filters)
        .order_by(record.opening_month.desc(), record.company_name, record.id)
        .offset(args.offset)
        .limit(16)
        .execution_options(populate_existing=True)
    )
    rows, evidence = [], []
    for item in records:
        month = item.opening_month.isoformat()[:7]
        rows.append(
            {
                "record_id": item.id,
                "company_name": item.company_name,
                "opening_month": month,
                "amount": item.amount,
                "status": item.status,
            }
        )
        evidence.append(
            {
                "kind": "settlement",
                "month": month,
                "record_id": item.id,
                "identity": item.reminder_identity,
                "label": f"{month} {item.company_name} #{item.id} {money(item.amount)}",
            }
        )

    data = {
        "status_filter": args.status,
        "company_filter": args.company_name,
        "start_month": first.isoformat()[:7] if first else None,
        "end_month": last.isoformat()[:7] if last else None,
        "records": rows,
        "notes": ["仅统计匹配开票记录。待到账为当前状态，不计入收入，无法据此判断逾期。"],
        **page_info(args.offset, len(rows), count),
    }
    if totals and not first:
        data["start_month"] = min(row[3] for row in totals).isoformat()[:7]
        data["end_month"] = max(row[4] for row in totals).isoformat()[:7]
    if first and first == last and not rows and not args.offset:
        month = data["start_month"]
        evidence.append({"kind": "settlement", "month": month, "label": f"{month} 开票记录"})

    summary = [f"匹配 {count} 笔开票记录"]
    if args.status != "confirmed":
        data["pending_amount"] = amounts.get("pending", 0)
        summary.append("待到账 " + money(data["pending_amount"]))
    if args.status != "pending":
        data["confirmed_settlement_income"] = amounts.get("confirmed", 0)
        summary.append("已确认 " + money(data["confirmed_settlement_income"]))
    text = "，".join(summary) + "。" + data.get("page_note", "")
    text += details_text(
        [
            f"{r['opening_month']} {quoted(r['company_name'])} #{r['record_id']} "
            f"{'待到账' if r['status'] == 'pending' else '已确认'} {money(r['amount'])}"
            for r in rows
        ]
    )
    if args.status != "confirmed":
        text += "\n待到账应收款不计入收入，无法据此判断逾期。"
    return data, evidence, text
