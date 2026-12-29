"""Editable, single-day proposals built from explicit changes and the day's real ledger form."""

import re
from dataclasses import dataclass, field as data_field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.action_common import change, euro, field
from app.assistant.action_inputs import MAX_COUNT, MAX_MONEY, STATES
from app.models.identity import Store, User
from app.models.ledger import StoreDailyRecord
from app.schemas.ledger import LedgerBody
from app.services.ledger import LedgerService
from app.services.weather import RECORD_WEATHER_OPTIONS, RECORD_WEATHER_VALUES, is_legacy_weather

_OPEN = ("营业", "提前休息")
_STALE = "每日台账或收入配置已变化，请重新核对当天记录"


def ledger_inputs(data: dict) -> dict[str, str]:
    # Only explicit changes survive a refresh or a move to a different date.
    values = {key: str(value) for key, value in data.items() if key != "items"}
    for item in data.get("items", []):
        values[f"item_{item['category_id']}"] = str(item["amount"])
    return values


def _day(value: str, store: Store) -> date:
    try:
        day = date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(422, "请填写有效的台账日期 YYYY-MM-DD") from exc
    if day.isoformat() != value or day > datetime.now(ZoneInfo(store.timezone)).date():
        raise HTTPException(422, "请填写有效的本店日期，不能选择未来日期")
    return day


def _evidence(day: str, identity: str | None) -> dict:
    evidence = {"kind": "ledger", "date": day, "label": f"{day} 每日台账"}
    if identity:
        evidence["identity"] = identity
    return evidence


def _current(record: StoreDailyRecord | None, wash: bool) -> dict:
    if record is None:
        return {"is_open": "未录入"}
    values = {
        "is_open": record.is_open,
        "daily_revenue": record.daily_revenue,
        "weather": record.weather,
        "activity": record.activity,
    }
    if wash:
        values["wash_count"] = record.wash_count
    for item in record.items:
        values[f"item_{item.category_id}"] = item.amount
    return values


def _categories(config: dict) -> dict[str, dict]:
    if not config["enabled"]:
        return {}
    return {f"item_{item['category_id']}": item for item in config["items"] if item["is_active"]}


def _category_label(item: dict) -> str:
    return item["name"] + ("" if item["include_in_total"] else "（其他数据）")


@dataclass
class _Form:
    inputs: dict[str, str]
    fields: list[dict] = data_field(default_factory=list)
    missing: list[str] = data_field(default_factory=list)
    warnings: list[str] = data_field(default_factory=list)

    def number(
        self, key: str, label: str, fallback: int | None = None, *, required: bool = True
    ) -> int | None:
        value = self.inputs.get(key, "" if fallback is None else str(fallback))
        count = key == "wash_count"
        limit = MAX_COUNT if count else MAX_MONEY
        if value and (not re.fullmatch(r"[0-9]{1,16}", value) or int(value) > limit):
            raise HTTPException(422, f"{label}必须是 0 至 {limit} 之间的整数")
        self.fields.append(
            field(key, label, "count" if count else "amount", value, required=required)
        )
        if required and not value:
            self.missing.append(label)
        return int(value) if value else None


def _composed_amounts(form: _Form, prior: dict, categories: dict) -> dict:
    amounts = {
        key: form.number(key, _category_label(item), prior.get(key))
        for key, item in categories.items()
    }
    included = [amounts[key] for key, item in categories.items() if item["include_in_total"]]
    total = None if None in included else sum(included)
    if total is not None and total > MAX_MONEY:
        raise HTTPException(422, "计入营业额的分类合计超出金额上限")
    if not categories:
        form.missing.append("可用的收入分类")
    if form.inputs.get("daily_revenue"):
        target = form.number("daily_revenue", "对照总额（可清空）", required=False)
        form.warnings.append("当天为分类记账。对照总额不直接入账，请核对每项金额。")
        if target != total:
            form.missing.append("与对照总额相符的分类金额")
    return amounts | {"daily_revenue": total}


def _financials(form: _Form, current: dict, status: str, config: dict, wash: bool) -> dict:
    categories = _categories(config)
    if status not in _OPEN:
        value = 0 if status == "休息" else None
        result = {"daily_revenue": value}
        if wash:
            result["wash_count"] = value
        if status == "休息":
            result.update(dict.fromkeys(categories, 0))
        return result

    # Zeros from a rest day are not evidence of a known operating amount or count.
    prior = current if current["is_open"] in _OPEN else {}
    if config["enabled"]:
        result = _composed_amounts(form, prior, categories)
    else:
        total = form.number("daily_revenue", "当日营业额", prior.get("daily_revenue"))
        result = {"daily_revenue": total}
    if wash:
        # Existing historical operating days may legitimately have no recorded count.
        required = not prior or prior.get("wash_count") is not None
        result["wash_count"] = form.number(
            "wash_count", "洗车数量", prior.get("wash_count"), required=required
        )
    return result


def _proposed(
    form: _Form,
    record: StoreDailyRecord | None,
    current: dict,
    config: dict,
    wash: bool,
) -> dict:
    values = form.inputs
    status = values.get("is_open", current["is_open"])
    financial = any(
        key in ("daily_revenue", "wash_count") or key.startswith("item_") for key in values
    )
    if "is_open" not in values and (not record or (status not in _OPEN and financial)):
        status = "营业"
    if status not in STATES:
        raise HTTPException(422, "请选择有效的营业状态")
    form.fields.append(
        field(
            "is_open",
            "营业状态",
            "select",
            status,
            required=True,
            options=[{"label": state, "value": state} for state in STATES],
        )
    )
    proposed = _financials(form, current, status, config, wash)
    proposed["is_open"] = status

    weather = values.get("weather", current.get("weather")) or None
    options = [{"label": "清空天气", "value": ""}]
    options += [{"label": value, "value": value} for value in RECORD_WEATHER_OPTIONS]
    if is_legacy_weather(weather):
        if "weather" in values:
            raise HTTPException(422, "请选择有效的记录天气或清空")
        options.append({"label": "历史旧值", "value": weather})
        if status != "未统计":
            form.missing.append("记录天气（历史旧值需重选或清空）")
    if (
        record
        and not weather
        and "weather" not in values
        and not record.weather_edited
        and record.weather_auto in RECORD_WEATHER_VALUES
    ):
        weather = record.weather_auto
    proposed["weather"] = weather
    form.fields.append(field("weather", "记录天气", "select", weather or "", options=options))
    if "activity" in values and len(values["activity"]) > 2000:
        raise HTTPException(422, "事件最多填写 2000 个字符")
    activity = (
        values["activity"].strip() or None if "activity" in values else current.get("activity")
    )
    proposed["activity"] = activity
    form.fields.append(field("activity", "事件", "text", activity or ""))
    return proposed


def _body(form: _Form, proposed: dict, config: dict, wash: bool) -> dict:
    body = {
        "expected_config_revision": config["config_revision"],
        "expected_identity": config["identity"],
        "expected_revision": config["revision"],
        "is_open": proposed["is_open"],
        "confirm_clear_values": proposed["is_open"] == "未统计",
        "daily_revenue": None if config["enabled"] else proposed["daily_revenue"],
        "items": [
            {"category_id": item["category_id"], "amount": proposed[key]}
            for key, item in _categories(config).items()
            if key in proposed
        ],
    }
    if wash:
        body["wash_count"] = proposed["wash_count"]
    if "weather" in form.inputs:
        body.update(weather=proposed["weather"], weather_edited=True)
    if "activity" in form.inputs:
        body["activity"] = proposed["activity"]
    try:
        return LedgerBody.model_validate(body).model_dump(mode="json", exclude_unset=True)
    except ValidationError as exc:
        raise HTTPException(422, "请核对台账的金额、数量、天气和事件") from exc


def _display(key: str, values: dict, *, preview: bool = False) -> str:
    status = values["is_open"]
    if status == "未录入":
        return "未录入"
    if key == "is_open":
        return status
    value = values.get(key)
    if key in ("activity", "weather"):
        return value or "未记录"
    if status == "未统计":
        return "清除明细" if key.startswith("item_") and preview else "未知"
    if key == "wash_count":
        return f"{value} 辆" if value is not None else "未记录"
    if value is None:
        return "待补充" if preview else "未记录"
    return euro(value)


def _lines(
    current: dict, proposed: dict, config: dict, wash: bool, missing: list[str]
) -> list[dict]:
    labels = {"is_open": "营业状态", "daily_revenue": "当日营业额"}
    for key, category in _categories(config).items():
        if key in current or key in proposed:
            labels[key] = _category_label(category)
    if wash:
        labels["wash_count"] = "洗车数量"
    labels.update(weather="记录天气", activity="事件")
    lines = []
    for key, label in labels.items():
        after = _display(key, proposed, preview=True)
        if key == "wash_count" and "洗车数量" in missing:
            after = "待补充"
        lines.append({"label": label, "before": _display(key, current), "after": after})
    if proposed["is_open"] not in _OPEN or proposed.get("daily_revenue") is not None:
        impact = (proposed.get("daily_revenue") or 0) - (current.get("daily_revenue") or 0)
        lines.append({"label": "月度总收入", "after": change(impact)})
    days = int(proposed["is_open"] in _OPEN) - int(current["is_open"] in _OPEN)
    if days:
        lines.append({"label": "经营日", "after": "增加 1 天" if days > 0 else "减少 1 天"})
    return lines


def _changes(old: dict, latest: dict) -> list[dict]:
    """Show what moved since the rejected preview, separately from the new proposal."""
    labels = {"is_open": "营业状态", "daily_revenue": "当日营业额"}
    for key, category in (old["categories"] | latest["categories"]).items():
        labels[key] = _category_label(category)
    if old["wash"] and latest["wash"]:
        labels["wash_count"] = "洗车数量"
    labels.update(weather="记录天气", activity="事件")
    lines = []
    for key, label in labels.items():
        before, after = _display(key, old["current"]), _display(key, latest["current"])
        if before != after:
            lines.append({"label": f"原账变化 · {label}", "before": before, "after": after})
    if old["config_revision"] != latest["config_revision"]:
        lines.append(
            {
                "label": "收入配置",
                "before": f"版本 {old['config_revision']}",
                "after": f"版本 {latest['config_revision']}",
            }
        )
    return lines


def _warning(form: _Form, status: str, wash: bool, review: bool) -> str:
    if form.missing:
        form.warnings.append("请补充或核对" + "、".join(form.missing) + "。")
    if status == "未录入":
        form.warnings.append("删除后当天变为未录入，相关明细和记账事件一并删除，无法一键恢复。")
        return "删除这笔台账"
    if status == "未统计":
        values = "金额、洗车数量和分类明细" if wash else "金额和分类明细"
        if review:
            form.warnings.append(
                f"改为未统计将清除本日{values}，包括已知零值。切回经营状态需重新填写。"
            )
            return "确认清除并保存"
        form.warnings.append("未统计表示经营数值未知，不计入经营日。")
    if status == "休息":
        values = "营业额、洗车数量和分类明细" if wash else "营业额和分类明细"
        form.warnings.append(f"休息将使当天{values}归零，不计入经营日。")
        if review:
            return "确认归零并保存"
    return "确认保存"


def _recheck_form(form: _Form, source: dict, previous: dict | None, *, refresh: bool) -> list[dict]:
    changes = []
    if previous and previous["date"] == form.inputs["date"] and source != previous["source"]:
        old = previous["source"]
        if old["identity"] and old["identity"] != source["identity"]:
            raise HTTPException(409, "原每日台账已被删除或重建，请重新发起")
        if not refresh:
            raise HTTPException(409, _STALE)
        changes = _changes(old, source)
        form.warnings.append("原记录或收入配置已变化，以下显示最新值，请重新核对。")

    obsolete = {key for key in form.inputs if key.startswith("item_")} - source["categories"].keys()
    if obsolete:
        if not previous or not previous["date"]:
            raise HTTPException(422, "收入分类不适用于本店当天的记账方式")
        for key in obsolete:
            form.inputs.pop(key)
        form.warnings.append("已移除不适用于当天的分类，请重新核对各项金额。")
    return changes


async def build_ledger(
    session: AsyncSession,
    store: Store,
    kind: str,
    inputs: dict[str, str],
    *,
    previous: dict | None = None,
    refresh: bool = False,
) -> dict:
    deleting = kind == "ledger_delete"
    day = inputs.get("date", "")
    wash = store.wash_count_enabled
    if not wash and "wash_count" in inputs:
        raise HTTPException(422, "当前门店未启用记录洗车数量")
    form = _Form(inputs)
    if not deleting:
        form.fields.append(field("date", "台账日期", "date", day, required=True))
    payload = {
        "date": day,
        "target_key": "ledger:" + (day or "missing"),
        "sensitive": ["wash"] if wash else [],
        "inputs": inputs,
    }
    if not day and not deleting:
        return {
            "kind": kind,
            "payload": payload,
            "complete": False,
            "preview": {
                "title": "补充台账日期",
                "subtitle": store.name,
                "lines": [],
                "fields": form.fields,
                "warning": "请选择具体日期，再核对原账和记账方式。",
                "confirm_label": "确认保存",
            },
        }

    record, config = await LedgerService(session).form_state(
        store=store, record_date=_day(day, store)
    )
    current = _current(record, wash)
    source = {
        "identity": config["identity"],
        "revision": config["revision"],
        "config_revision": config["config_revision"],
        "enabled": config["enabled"],
        "wash": wash,
        "categories": _categories(config),
        "current": current,
    }
    payload["source"] = source
    changes = _recheck_form(form, source, previous, refresh=refresh)

    if deleting:
        if not record:
            raise HTTPException(422, "该日期未录入台账，无法删除")
        title = "删除每日台账"
        proposed = {"is_open": "未录入"}
    else:
        title = "修改每日台账" if record else "新增每日台账"
        proposed = _proposed(form, record, current, config, wash)
        if proposed == current and not form.missing:
            form.missing.append("要修改的内容（当前与原记录相同）")
        if not form.missing:
            payload["body"] = _body(form, proposed, config, wash)

    status = proposed["is_open"]
    review = deleting or (
        record is not None and status in ("休息", "未统计") and status != current["is_open"]
    )
    label = _warning(form, status, wash, review)
    mode = "分类记账" if config["enabled"] else "总额记账"
    preview = {
        "title": title,
        "subtitle": f"{store.name} · {day} · {mode}",
        "lines": changes + _lines(current, proposed, config, wash, form.missing),
        "fields": form.fields,
        "confirm_label": label,
        "requires_review": review,
        "evidence": [_evidence(day, source["identity"])],
    }
    if form.warnings:
        preview["warning"] = "".join(form.warnings)
    return {"kind": kind, "payload": payload, "preview": preview, "complete": not form.missing}


async def execute_ledger(
    session: AsyncSession, store: Store, user: User, kind: str, payload: dict
) -> dict:
    # The route has already checked this exact card version and any second confirmation.
    # Repeat the live form check under its write lock, including delete and unversioned values.
    latest = await build_ledger(session, store, kind, payload["inputs"].copy(), previous=payload)
    if not latest["complete"]:
        raise HTTPException(422, "请先补全台账草稿")
    if latest["payload"].get("body") != payload.get("body"):
        raise HTTPException(409, _STALE)
    service = LedgerService(session)
    day = payload["date"]
    record_date = _day(day, store)
    if kind == "ledger_delete":
        await service.delete_in_transaction(
            store_id=store.id,
            actor_id=user.id,
            record_date=record_date,
            expected_identity=payload["source"]["identity"],
            expected_revision=payload["source"]["revision"],
        )
        return {
            "result": f"{day} 每日台账已删除，当天为未录入。",
            "evidence": [_evidence(day, None)],
        }
    created, _, _ = await service.upsert_in_transaction(
        store_id=store.id,
        actor_id=user.id,
        record_date=record_date,
        payload=payload["body"],
    )
    record = await service.get(store=store, record_date=record_date)
    amount = euro(record.daily_revenue) if record.daily_revenue is not None else "未知"
    action = "新增" if created else "修改"
    return {
        "result": f"{day} 每日台账已{action}，{record.is_open}，营业额{amount}。",
        "evidence": [_evidence(day, record.identity)],
    }
