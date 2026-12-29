"""Use the same registered company name for lookups and confirmation previews."""

from fastapi import HTTPException
from sqlalchemy.sql.elements import ColumnElement

from app.models.settlement import SettlementRecord


def company_matches(name: str) -> ColumnElement[bool]:
    normalized = " ".join(name.split())
    if not normalized:
        raise HTTPException(422, "请提供已登记的结算公司名称")
    return SettlementRecord.company_name.collate("NOCASE") == normalized
