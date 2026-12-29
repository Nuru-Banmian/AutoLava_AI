"""Allowlisted proposals. Neither model tools nor editable fields accept write controls."""

from typing import Annotated, Literal, TypedDict

from fastapi import HTTPException
from pydantic import ConfigDict, Field, TypeAdapter, ValidationError, with_config

from app.schemas.ledger import MoneyAmount
from app.schemas.settlement import MAX_SETTLEMENT_AMOUNT
from app.services.weather import RECORD_WEATHER_OPTIONS

MAX_COUNT = (1 << 53) - 1
MAX_MONEY = 9_999_999_999
STATES = ("营业", "提前休息", "休息", "未统计")
Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
_STRICT = ConfigDict(extra="forbid", strict=True)


@with_config(_STRICT)
class _IncomeItem(TypedDict):
    category_id: Annotated[int, Field(gt=0, le=MAX_COUNT)]
    amount: MoneyAmount


@with_config(_STRICT)
class _Save(TypedDict, total=False):
    date: Day
    is_open: Literal[*STATES]
    daily_revenue: MoneyAmount
    items: Annotated[list[_IncomeItem], Field(max_length=100)]
    wash_count: Annotated[int, Field(ge=0, le=MAX_COUNT)]
    weather: Literal["", *RECORD_WEATHER_OPTIONS]
    activity: Annotated[str, Field(max_length=2000)]


@with_config(_STRICT)
class _Delete(TypedDict):
    date: Day


@with_config(_STRICT)
class _InvoiceMatch(TypedDict):
    company_name: Annotated[str, Field(min_length=1, max_length=120)]


@with_config(_STRICT)
class _Invoice(_InvoiceMatch, total=False):
    opening_month: Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
    amount: Annotated[int, Field(gt=0, le=MAX_SETTLEMENT_AMOUNT)]


_TOOLS = {
    "prepare_ledger_save": (
        TypeAdapter(_Save),
        "准备一天的新增、补记或修改。仅填明确提供的字段，分类使用当天 category_id，"
        "不要猜零值。缺少日期可留待本人补充。",
    ),
    "prepare_ledger_delete": (
        TypeAdapter(_Delete),
        "仅在明确要求删除一条每日台账时准备该日期的删除预览，不接受批量删除。",
    ),
    "prepare_settlement_confirm": (
        TypeAdapter(_Invoice),
        "仅为已全额收到的已登记开票记录准备到账确认。按公司名称、可选开票月份和整笔金额匹配。",
    ),
    "prepare_settlement_revoke": (
        TypeAdapter(_Invoice),
        "为已确认到账的单笔开票记录准备撤销，恢复待到账。金额为原整笔金额。",
    ),
}


def _tool(name: str, adapter: TypeAdapter, description: str) -> dict:
    parameters = adapter.json_schema()
    # Keep the small nested schema self-contained for tool clients without $ref support.
    if "$defs" in parameters:
        item = parameters.pop("$defs")["_IncomeItem"]
        parameters["properties"]["items"]["items"] = item
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


ACTION_TOOLS = [_tool(name, *tool) for name, tool in _TOOLS.items()]
ACTION_GUIDE = (
    "只为本人明确提出的本店变更准备草稿，不可执行或代为确认。文字同意不能生效，"
    "请本人逐笔核对并点击卡片，不能声称已保存。日期按本店日历 YYYY-MM-DD，"
    "不能用来源范围推测待写日期，指代不清先追问。同一天合并为一次调用，矛盾先澄清。"
    "仅传指定字段，空字符串表示明确清空事件或天气。金额为整数欧元，分类先用 details=true 查当日台账，"
    "不代拆总额。未统计、休息不传金额、分类或数量。多笔删除须先选一天。"
    "发票须按原登记公司名称和开票月份 YYYY-MM 匹配，同名多笔由本人在卡片选择。"
    "仅收到部分款项不准备到账确认。发票登记、改删和公司维护请到发票页面办理。"
)


def parse_arguments(name: str, arguments: dict) -> dict:
    if not isinstance(name, str) or name not in _TOOLS:
        raise HTTPException(422, "不支持该草稿操作")
    try:
        data = _TOOLS[name][0].validate_python(arguments)
    except ValidationError as exc:
        raise HTTPException(
            422, "请核对草稿字段、日期格式、营业状态、天气和整数金额或数量"
        ) from exc
    if name == "prepare_ledger_save":
        items = data.get("items", [])
        if len(items) != len({item["category_id"] for item in items}):
            raise HTTPException(422, "请为每个收入分类只提供一个金额")
        amounts = [item["amount"] for item in items]
        amounts.extend(data[key] for key in ("daily_revenue", "wash_count") if key in data)
        if (data.get("is_open") == "休息" and any(amounts)) or (
            data.get("is_open") == "未统计" and amounts
        ):
            raise HTTPException(422, "休息或未统计与提交经营数值冲突，请先核对营业状态")
    return data


def merge_ledger_arguments(first: dict, second: dict) -> dict:
    """Combine same-day patches before previewing. A conflicting turn needs clarification."""
    name = "prepare_ledger_save"
    left, right = parse_arguments(name, first), parse_arguments(name, second)
    if not left.get("date") or left["date"] != right.get("date"):
        raise HTTPException(422, "请明确要合并修改的同一天")
    for key in (left.keys() & right.keys()) - {"items"}:
        if left[key] != right[key]:
            raise HTTPException(422, "同一天的修改内容相互矛盾，请先核对")
    merged = left | right
    if "items" in merged:
        amounts: dict[int, int] = {}
        for item in left.get("items", []) + right.get("items", []):
            key, amount = item["category_id"], item["amount"]
            if key in amounts and amounts[key] != amount:
                raise HTTPException(422, "同一天的分类金额相互矛盾，请先核对")
            amounts[key] = amount
        merged["items"] = [{"category_id": key, "amount": value} for key, value in amounts.items()]
    return parse_arguments(name, merged)
