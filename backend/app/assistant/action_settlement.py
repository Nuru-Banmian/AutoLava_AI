"""Match registered invoices only. A model has no way to choose between candidates."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.action_common import change, euro, field
from app.models.identity import Store, User
from app.models.settlement import SettlementRecord
from app.schemas.settlement import parse_month
from app.services.settlement import SettlementRecordService, record_state

_STATUS = {"pending": "待到账", "confirmed": "已到账"}
_LIMIT = 30


async def _candidates(
    session: AsyncSession, store: Store, kind: str, match: dict
) -> dict[str, dict]:
    name = " ".join(match["company_name"].split())
    if not name:
        raise HTTPException(422, "请提供已登记的结算公司名称")
    status = "pending" if kind == "settlement_confirm" else "confirmed"
    query = select(SettlementRecord).where(
        SettlementRecord.store_id == store.id,
        SettlementRecord.status == status,
        SettlementRecord.company_name.collate("NOCASE") == name,
    )
    if "opening_month" in match:
        try:
            month = parse_month(match["opening_month"])
        except ValueError as exc:
            raise HTTPException(422, "开票月份必须是有效的 YYYY-MM") from exc
        query = query.where(SettlementRecord.opening_month == month)
    if "amount" in match:
        query = query.where(SettlementRecord.amount == match["amount"])
    records = await session.scalars(
        query.order_by(SettlementRecord.opening_month.desc(), SettlementRecord.id)
        .limit(_LIMIT + 1)
        .execution_options(populate_existing=True)
    )
    candidates = {
        str(record.id): record_state(record) | {"identity": record.reminder_identity}
        for record in records
    }
    if len(candidates) > _LIMIT:
        raise HTTPException(422, "匹配的开票记录过多，请补充开票月份和整笔金额，或前往发票页面核对")
    return candidates


def _evidence(target: dict) -> dict:
    month = target["opening_month"][:7]
    return {
        "kind": "settlement",
        "month": month,
        "record_id": target["id"],
        "identity": target["identity"],
        "label": f"{month} 开票记录 #{target['id']}",
    }


def _label(record: dict) -> str:
    return (
        f"#{record['id']} · {record['company_name']} · {record['opening_month'][:7]} · "
        f"{euro(record['amount'])} · {_STATUS[record['status']]}"
    )


async def _conflict(session: AsyncSession, store: Store, old: dict) -> HTTPException:
    # Never follow a reused integer ID to a replacement invoice.
    record = await session.scalar(
        select(SettlementRecord)
        .where(
            SettlementRecord.store_id == store.id,
            SettlementRecord.reminder_identity == old["identity"],
        )
        .execution_options(populate_existing=True)
    )
    if not record:
        return HTTPException(409, "原开票记录已不存在，请重新选择")
    current = _label(record_state(record))
    return HTTPException(409, f"原记录为 {_label(old)}，现为 {current}。请重新核对。")


async def _recheck_choice(
    session: AsyncSession, store: Store, candidates: dict, previous: dict, choice: str | None
) -> tuple[str | None, bool, str]:
    if choice is not None:
        if choice not in previous["candidates"]:
            raise HTTPException(422, "请选择列出的其中一笔开票记录")
        if candidates.get(choice) != previous["candidates"][choice]:
            raise await _conflict(session, store, previous["candidates"][choice])
        return choice, True, ""
    if previous["selected"]:
        key = previous["selected"]
        old = previous["candidates"][key]
        current = candidates.get(key)
        if not current or current["identity"] != old["identity"]:
            raise await _conflict(session, store, old)
        notice = ""
        if current["revision"] != old["revision"]:
            notice = f"原记录已变化，原金额为 {euro(old['amount'])}，请重新核对。"
        if previous["chosen"] or len(candidates) == 1:
            return key, previous["chosen"], notice
    if not candidates:
        raise HTTPException(409, "没有可选的开票记录，请重新核对")
    return None, False, ""


async def build_settlement(
    session: AsyncSession,
    store: Store,
    kind: str,
    match: dict,
    *,
    previous: dict | None = None,
    choice: str | None = None,
) -> dict:
    candidates = await _candidates(session, store, kind, match)
    confirm = kind == "settlement_confirm"
    if previous is None:
        if not candidates:
            state = "待到账" if confirm else "已到账"
            raise HTTPException(422, f"未找到匹配的{state}开票记录，请核对公司、月份和整笔金额")
        selected = next(iter(candidates)) if len(candidates) == 1 else None
        chosen, notice = False, ""
    else:
        selected, chosen, notice = await _recheck_choice(
            session, store, candidates, previous, choice
        )

    target = candidates.get(selected)
    fields = []
    if not selected or len(candidates) > 1:
        options = [{"value": key, "label": _label(row)} for key, row in candidates.items()]
        fields.append(
            field("record_id", "开票记录", "select", selected or "", required=True, options=options)
        )
    label = "确认整笔到账" if confirm else "撤销到账确认"
    preview = {
        "title": label,
        "subtitle": store.name,
        "fields": fields,
        "lines": [],
        "confirm_label": label,
        "warning": "请选择一笔开票记录，再核对该笔金额。",
    }
    if target:
        new_status = "已到账" if confirm else "待到账"
        month = target["opening_month"][:7]
        impact = change(target["amount"] * (1 if confirm else -1))
        warning = (
            "仅在整笔款项已收齐时确认。部分到账请跳过。" if confirm else "撤销后整笔恢复待到账。"
        )
        preview.update(
            subtitle=f"{store.name} · {month} · #{target['id']}",
            lines=[
                {"label": "结算公司", "after": target["company_name"]},
                {"label": "开票月份", "after": month},
                {"label": "整笔金额", "after": euro(target["amount"])},
                {"label": "到账状态", "before": _STATUS[target["status"]], "after": new_status},
                {"label": f"{month} 月度总收入", "after": impact},
            ],
            evidence=[_evidence(target)],
            warning=notice + warning + "仅影响开票月份，不改变每日台账。",
        )
    return {
        "kind": kind,
        "complete": target is not None,
        "preview": preview,
        "payload": {
            "target_key": "settlement:"
            + (target["identity"] if target else "choice:" + ",".join(candidates)),
            "sensitive": ["settlement"],
            "match": match,
            "candidates": candidates,
            "selected": selected,
            "chosen": chosen,
        },
    }


async def execute_settlement(
    session: AsyncSession, store: Store, user: User, kind: str, payload: dict
) -> dict:
    key = payload["selected"]
    if not key:
        raise HTTPException(422, "请先选定一笔开票记录")
    target = payload["candidates"][key]
    latest = await _candidates(session, store, kind, payload["match"])
    # A formerly unique match can become ambiguous before confirmation.
    if latest.get(key) != target:
        raise await _conflict(session, store, target)
    if not payload["chosen"] and len(latest) != 1:
        raise HTTPException(409, "新增了匹配的开票记录，请重新选择其中一笔")
    confirm = kind == "settlement_confirm"
    service = SettlementRecordService(session, store=store, actor_id=user.id)
    record = await service.transition_in_transaction(
        target["id"],
        revision=target["revision"],
        expected_identity=target["identity"],
        confirm=confirm,
    )
    action = "已确认到账" if confirm else "已撤销到账确认"
    impact = change(record.amount if confirm else -record.amount)
    return {
        "result": f"开票记录 #{record.id} {action}，{record.opening_month:%Y-%m} 月度总收入{impact}。",
        "evidence": [_evidence(target)],
    }
