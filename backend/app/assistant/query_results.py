"""Small projections shared by read tools and their server-rendered snapshots."""

from datetime import date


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
