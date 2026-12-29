"""Strict, shared definitions for the model's read-only tools and local calendar."""

from calendar import monthrange
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
Month = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}$")]
Display = Literal["line", "bar", "table"]
Period = tuple[date, date]
ONE_DAY = timedelta(days=1)


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, "日期无效，请使用实际存在的 YYYY-MM-DD 日期") from None


def month_end(day: date) -> date:
    return day.replace(day=monthrange(day.year, day.month)[1])


def _previous_month(day: date) -> Period:
    if day.year == 1 and day.month == 1:
        raise HTTPException(422, "已超出可比较日期范围")
    end = day.replace(day=1) - ONE_DAY
    return end.replace(day=1), end


def _bounded(start: date, end: date, today: date, notes: list[str]) -> Period:
    if start > end:
        raise HTTPException(422, "开始日期不能晚于结束日期")
    if start > today:
        raise HTTPException(422, f"只能查询门店当地 {today} 及之前的数据")
    if end > today:
        notes.append(f"{end} 超出门店当地日期，只统计到 {today}。")
        end = today
    if (end - start).days >= 1830:
        raise HTTPException(422, "单段最多查询 1830 天，请按自然年或月份分段核对")
    return start, end


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Page(Arguments):
    offset: int = Field(default=0, ge=0, le=2_147_483_647, description="续查时填上次的 next_offset")
    display: Display | None = None


class DateRange(Page):
    period: Literal["today", "yesterday", "this_month", "last_month"] | None = None
    start: Day | None = None
    end: Day | None = None
    include_wash: bool = Field(default=False, description="仅查洗车数或平均每车收入时开启")

    def dates(self, today: date, notes: list[str]) -> Period:
        if self.start is not None or self.end is not None:
            if not (self.start and self.end) or self.period is not None:
                raise HTTPException(422, "请同时提供 start 和 end，且不要与 period 混用")
            return _bounded(_day(self.start), _day(self.end), today, notes)
        if self.period == "today":
            return today, today
        if self.period == "yesterday":
            return today - ONE_DAY, today - ONE_DAY
        if self.period == "last_month":
            return _previous_month(today)
        return today.replace(day=1), today


class Analysis(DateRange):
    compare: Literal["last_month", "previous_same_period"] | None = None
    compare_start: Day | None = Field(default=None, description="对比期首日，与 compare_end 同传")
    compare_end: Day | None = Field(default=None, description="对比期末日，与 compare_start 同传")
    group_by: Literal["summary", "day", "month", "category", "weather", "weekday"] = "summary"

    def baseline(self, current: Period, today: date, notes: list[str]) -> Period | None:
        if self.compare_start is not None or self.compare_end is not None:
            if not (self.compare_start and self.compare_end) or self.compare is not None:
                raise HTTPException(422, "对比日期要成对提供，且不要与 compare 混用")
            return _bounded(_day(self.compare_start), _day(self.compare_end), today, notes)
        if self.compare is None:
            return None
        start, end = current
        if start.replace(day=1) != end.replace(day=1):
            raise HTTPException(422, "跨月比较请明确提供 compare_start 和 compare_end")
        first, last = _previous_month(start)
        if self.compare == "last_month":
            return first, last
        if start.day > last.day:
            raise HTTPException(422, "上月没有对应的起始日，请指定实际对比区间")
        if end.day > last.day:
            notes.append(f"上月较短，同期只统计到 {last}。")
        return first.replace(day=start.day), last.replace(day=min(end.day, last.day))


class Ledger(DateRange):
    status: Literal["营业", "提前休息", "休息", "未统计", "未录入"] | None = None
    details: bool = Field(default=False, description="仅需记录天气、事件或当日适用的分类明细时开启")
    item_offset: int = Field(
        default=0, ge=0, le=2_147_483_647, description="单日分类续查，填 item_page.next_offset"
    )


class Settlements(Page):
    display: Literal["table"] | None = None
    opening_month: Month | None = None
    start_month: Month | None = None
    end_month: Month | None = None
    company_name: str | None = Field(default=None, min_length=1, max_length=120)
    status: Literal["confirmed", "pending", "all"] = "all"


class Chart(Arguments):
    snapshot_id: str = Field(pattern=r"^q[1-9][0-9]{0,3}$")
    display: Display


class Calculation(Arguments):
    expression: str = Field(min_length=1, max_length=160)


TOOLS = {
    "query_rules": (Arguments, "查门店当地日期、业务开关和指标口径，不读账。"),
    "query_analytics": (
        Analysis,
        "经营分析、收入、对比、分类、星期、记录天气和趋势。可选 period 或 start/end，"
        "默认页面区间，无页面区间时为本月至今。compare 用 last_month 比完整上月、previous_same_period 比上月同期，"
        "两期收入对比一次传 start/end 及 compare_start/compare_end，对比图加 display=bar。"
        "汇总已含未统计日期，趋势图用 group_by=day 或 month。",
    ),
    "query_ledger": (
        Ledger,
        "逐日查台账，可按状态筛选。period 或 start/end，默认页面区间，无页面区间时为本月至今。"
        "单日用相同 start/end。需要记录天气、事件或分类明细时必须传 details=true。"
        "看完整趋势时不设 status。",
    ),
    "query_settlements": (
        Settlements,
        "按开票月份或 start_month/end_month（YYYY-MM）、公司全名及状态核对开票记录。"
        "不限月份时查全部月份。待到账用 pending，已确认用 confirmed。可选 table。",
    ),
    "calculate": (Calculation, "纯算术，支持十进制数、加减乘除和括号，最多 160 个字符。"),
    "show_chart": (Chart, "用本轮查询的 snapshot_id 补画图表。不能传入自定数值。"),
}


def tool_schema(name: str) -> dict:
    model, description = TOOLS[name]
    parameters = model.model_json_schema()
    parameters.pop("title")
    for field in parameters["properties"].values():
        field.pop("title", None)
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }
