"""Trusted chart and table projections. Only the display kind is model-selected."""

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.assistant.query_arguments import Display
from app.assistant.query_results import (
    DAY_METRICS,
    INCOME_METRICS,
    WASH_METRICS,
    coverage_text,
    money,
    period_metrics,
)


def _block(
    display: Display,
    title: str,
    columns: list[str],
    rows: list[list],
    note: str,
    *,
    unit: str = "€",
    statuses: list[str] | None = None,
) -> dict:
    result = {"type": display, "title": title, "columns": columns, "rows": rows, "note": note}
    if display != "table":
        result["unit"] = unit
        if statuses is not None:
            result["statuses"] = statuses
    return result


def _period(data: dict) -> str:
    start, end = data["start"], data["end"]
    return start if start == end else f"{start} 至 {end}"


def _percent(rate: float | None) -> str | None:
    if rate is None:
        return None
    return f"{rate:.2f}".rstrip("0").rstrip(".") + "%"


def _comparison_columns(columns: list[str], cells: list[list], rows: list[dict]) -> None:
    if not rows or "delta" not in rows[0]:
        return
    columns.extend(["对比差额", "变化率"])
    for cell, row in zip(cells, rows):
        cell.extend([money(row["delta"], signed=True), _percent(row["change_percent"])])


def _daily(display: Display, data: dict, note: str) -> list[dict]:
    if data.get("status_filter") and display == "line":
        raise HTTPException(422, "按状态筛选会跳过日期，日线请用完整的逐日查询")
    rows = data["rows"]
    if not rows:
        return []
    title = _period(data) + " 每日台账"
    has_wash = "wash" in data
    if display == "table":
        columns = ["日期", "状态", "营业额"]
        cells = [[r["date"], r["status"], money(r["daily_revenue"])] for r in rows]
        if has_wash:
            columns.append("洗车数（辆）")
        if any("income_mode" in r for r in rows):
            columns.extend(["记录天气", "事件"])
        for cell, row in zip(cells, rows):
            if has_wash:
                cell.append(row["wash_count"])
            if "income_mode" in row:
                cell.extend([row.get("weather"), row.get("activity")])
        return [_block(display, title, columns, cells, note)]

    statuses = [r["status"] for r in rows]
    blocks = [
        _block(
            display,
            title,
            ["日期", "营业额"],
            [[r["date"], r["daily_revenue"]] for r in rows],
            note,
            statuses=statuses,
        )
    ]
    if has_wash:
        blocks.append(
            _block(
                display,
                _period(data) + " 洗车数量",
                ["日期", "洗车数"],
                [[r["date"], r["wash_count"]] for r in rows],
                note,
                statuses=statuses,
                unit="辆",
            )
        )
    return blocks


def _summary_table(data: dict, note: str) -> dict:
    current = period_metrics(data["current"])
    previous = period_metrics(data["previous"]) if "previous" in data else None
    columns = ["指标", "本期"]
    dates = f"本期 {_period(data['current'])}。"
    if previous:
        columns.extend(["对比期", "差额", "变化率"])
        dates += f"对比期 {_period(data['previous'])}。"
    rows = []
    labels = INCOME_METRICS | DAY_METRICS | WASH_METRICS
    for key, value in current.items():
        is_money = key in INCOME_METRICS or key == "average_per_car"
        row = [labels[key], money(value) if is_money else value]
        if previous:
            before, diff = previous[key], data["delta"][key]
            row.extend(
                [
                    money(before) if is_money else before,
                    money(diff, signed=True) if is_money else diff,
                    _percent(data["change_percent"][key]),
                ]
            )
        rows.append(row)
    return _block("table", "收入与台账覆盖", columns, rows, dates + note)


def _summary(display: Display, data: dict, note: str) -> list[dict]:
    if display == "line":
        raise HTTPException(422, "汇总无逐日序列，趋势请用 group_by=day 或 month 重新查询")
    if display == "table":
        return [_summary_table(data, note)]
    periods = [data["current"]]
    if "previous" in data:
        periods.insert(0, data["previous"])
    rows = [
        [_period(p), p["total_income"], p["daily_ledger_revenue"], p["confirmed_settlement_income"]]
        for p in periods
    ]
    blocks = [
        _block(
            display,
            "收入对比" if len(rows) > 1 else "收入构成",
            ["区间", "总收入", "台账营业额", "已确认结算"],
            rows,
            note,
            statuses=[coverage_text(p["coverage"]) for p in periods],
        )
    ]
    if "wash" in periods[0]:
        blocks.append(
            _block(
                display,
                "洗车数量",
                ["区间", "洗车数"],
                [[_period(p), p["wash"]["total_wash_count"]] for p in periods],
                note,
                unit="辆",
                statuses=[
                    f"覆盖 {p['wash']['covered_days']}/{p['coverage']['operating_days']} 个经营日，"
                    f"平均每车收入 {money(p['wash']['average_per_car'])}"
                    for p in periods
                ],
            )
        )
    return blocks


def _group(display: Display, group: str, data: dict, note: str) -> list[dict]:
    note += data.get("page_note", "")
    if display == "line" and group not in ("day", "month"):
        raise HTTPException(422, "分类、星期和天气请使用柱状图或表格")
    if not data["rows"]:
        return []
    if group == "day":
        return _daily(display, data, note)
    rows = data["rows"]
    prefix = _period(data) + " "
    amount = money if display == "table" else lambda value: value
    if group == "month":
        if display == "line":
            return [
                _block(
                    display,
                    prefix + "按月汇总",
                    ["月份", "区间总收入"],
                    [[r["month"], r["total_income"]] for r in rows],
                    note,
                    statuses=[f"{_period(r)}，经营 {r['operating_days']} 天" for r in rows],
                )
            ]
        columns = ["月份", "区间总收入", "台账营业额", "已确认结算"]
        cells = [
            [
                r["month"],
                amount(r["total_income"]),
                amount(r["daily_ledger_revenue"]),
                amount(r["confirmed_settlement_income"]),
            ]
            for r in rows
        ]
        if display == "table":
            columns.extend(["经营日", "月度日均收入"])
            for cell, row in zip(cells, rows):
                cell.extend([row["operating_days"], money(row["monthly_average_income"])])
        return [
            _block(
                display,
                prefix + "按月汇总",
                columns,
                cells,
                note,
                statuses=[f"{_period(r)}，经营 {r['operating_days']} 天" for r in rows],
            )
        ]
    if group == "category":
        blocks = []
        for included, title in [(True, "收入构成"), (False, "其他数据（不计入总额）")]:
            matching = [r for r in rows if r["include_in_total"] == included]
            columns = ["分类", "金额"]
            cells = [[r["category_name"], amount(r["amount"])] for r in matching]
            if display == "table":
                _comparison_columns(columns, cells, matching)
            if cells:
                blocks.append(_block(display, prefix + title, columns, cells, note))
        return blocks
    label = "星期" if group == "weekday" else "记录天气"
    columns = [label, "经营日均台账营业额"]
    cells = [[r[group], amount(r["average_revenue"])] for r in rows]
    if display == "table":
        columns.append("经营日")
        for cell, row in zip(cells, rows):
            cell.append(row["operating_day_count"])
        _comparison_columns(columns, cells, rows)
    return [
        _block(
            display,
            prefix + label,
            columns,
            cells,
            note,
            statuses=[f"{r['operating_day_count']} 个经营日" for r in rows],
        )
    ]


def blocks_for(data: dict, display: Display, timezone: str) -> list[dict]:
    local = datetime.fromisoformat(data["as_of"]).astimezone(ZoneInfo(timezone))
    stamp = local.strftime("%Y-%m-%d %H:%M:%S")
    note = f"查询于 {stamp}（门店时间）。" + "".join(data["notes"]) + data.get("page_note", "")
    if "records" in data:
        if display != "table":
            raise HTTPException(422, "逐笔开票记录请用表格展示")
        rows = [
            [
                f"#{r['record_id']}",
                r["opening_month"],
                r["company_name"],
                money(r["amount"]),
                "待到账" if r["status"] == "pending" else "已确认",
            ]
            for r in data["records"]
        ]
        return (
            [
                _block(
                    "table",
                    "开票记录",
                    ["编号", "开票月份", "公司", "金额", "状态"],
                    rows,
                    note,
                )
            ]
            if rows
            else []
        )
    if "rows" in data:
        return _daily(display, data, note)
    group = data["group_by"]
    if group == "summary":
        return _summary(display, data, note)
    return [
        block
        for key in ("current", "previous")
        if key in data
        for block in _group(display, group, data[key], note)
    ]
