"""Small projections shared by read tools and their server-rendered snapshots."""

from datetime import date

INCOME_METRICS = {
    "total_income": "总收入",
    "daily_ledger_revenue": "台账营业额",
    "confirmed_settlement_income": "已确认结算",
    "average_revenue": "经营日均台账营业额",
    "monthly_average_income": "月度日均收入",
}
DAY_METRICS = {
    "operating_days": "经营日（天）",
    "statistical_days": "已统计（天）",
    "missing_record_days": "未录入（天）",
    "unreported_days": "未统计（天）",
    "rest_days": "休息（天）",
}
WASH_METRICS = {
    "total_wash_count": "洗车数（辆）",
    "covered_days": "洗车数覆盖（天）",
    "average_per_car": "平均每车收入",
}


def period_metrics(data: dict) -> dict:
    metrics = {key: data[key] for key in INCOME_METRICS}
    metrics.update({key: data["coverage"][key] for key in DAY_METRICS})
    if "wash" in data:
        metrics.update({key: data["wash"][key] for key in WASH_METRICS})
    return metrics


def money(value: int | None, *, signed: bool = False) -> str:
    if value is None:
        return "暂无数据"
    sign = "−" if value < 0 else "+" if signed and value else ""
    return f"{sign}€{abs(value):,}".replace(",", ".")


def page_info(offset: int, shown: int, total: int) -> dict:
    end = offset + shown
    info = {
        "offset": offset,
        "shown": shown,
        "total": total,
        "next_offset": end if end < total else None,
    }
    if not total:
        info["page_note"] = "没有匹配记录。"
    elif not shown:
        info["page_note"] = f"共 {total} 条，已超出范围，请从头查看。"
    elif shown < total:
        hint = "可继续查看下一页。" if end < total else "已到最后一页。"
        info["page_note"] = f"共 {total} 条，仅展示第 {offset + 1} 至 {end} 条。{hint}"
    return info


def coverage_text(coverage: dict) -> str:
    return (
        f"经营 {coverage['operating_days']} 天，未统计 {coverage['unreported_days']} 天，"
        f"未录入 {coverage['missing_record_days']} 天"
    )


def analysis_link(start: date, end: date) -> dict:
    return {
        "kind": "analysis",
        "label": f"{start} 至 {end} 经营分析",
        "start": start.isoformat(),
        "end": end.isoformat(),
    }


def ledger_link(day: date, status: str, identity: str | None) -> dict:
    link = {"kind": "ledger", "date": day.isoformat(), "label": f"{day} {status}"}
    if identity is not None:
        link["identity"] = identity
    return link
