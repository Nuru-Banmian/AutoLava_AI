"""Public assistant contract. Model input never contains execution credentials."""

from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

OpaqueKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,96}$")]
CardKind = Literal[
    "ledger_save", "ledger_delete", "settlement_confirm", "settlement_revoke", "memory"
]
CardStatus = Literal[
    "incomplete", "pending", "delete_review", "done", "skipped", "stale", "expired"
]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DateWindow(StrictBody):
    start: date
    end: date

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start > self.end:
            raise ValueError("起始日期不能晚于结束日期")
        return self


class EpochBody(StrictBody):
    epoch: OpaqueKey


class TurnKey(EpochBody):
    request_id: OpaqueKey


class SendMessage(TurnKey):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    range: DateWindow | None = None


class CardCommand(EpochBody):
    version: int = Field(ge=1, strict=True)
    command: Literal["edit", "refresh", "skip", "review_delete", "confirm"]
    fields: dict[Annotated[str, Field(max_length=128)], Annotated[str, Field(max_length=2000)]] = (
        Field(default_factory=dict, max_length=200)
    )

    @model_validator(mode="after")
    def edit_only(self) -> Self:
        if bool(self.fields) != (self.command == "edit"):
            raise ValueError("请单独修改草稿并核对新预览")
        return self


class AssistantEvidence(BaseModel):
    kind: Literal["ledger", "analysis", "settlement"]
    label: str
    date: str | None = None
    identity: str | None = None
    start: str | None = None
    end: str | None = None
    month: str | None = None
    record_id: int | None = None


class AssistantBlock(BaseModel):
    type: Literal["line", "bar", "table"]
    title: str
    columns: list[str]
    rows: list[list[str | int | float | None]]
    unit: str | None = None
    note: str | None = None
    statuses: list[str | None] | None = None


class AssistantOption(BaseModel):
    label: str
    value: str


class AssistantField(BaseModel):
    key: str
    label: str
    type: Literal["text", "amount", "count", "select", "date"]
    value: str
    options: list[AssistantOption] | None = None
    required: bool = False


class AssistantLine(BaseModel):
    label: str
    before: str | None = None
    after: str


class AssistantPreview(BaseModel):
    title: str
    subtitle: str
    lines: list[AssistantLine]
    fields: list[AssistantField]
    warning: str | None = None
    confirm_label: str
    evidence: list[AssistantEvidence] = Field(default_factory=list)
    requires_review: bool = False


class AssistantCard(AssistantPreview):
    id: str
    version: int
    kind: CardKind
    status: CardStatus
    result: str | None = None
    processed_at: datetime | None = None


class AssistantMessage(BaseModel):
    id: str
    request_id: str
    role: Literal["user", "assistant"]
    text: str
    brief_markdown: str | None = None
    created_at: datetime
    evidence: list[AssistantEvidence]
    blocks: list[AssistantBlock]
    cards: list[AssistantCard]
    status: Literal["running", "done", "stopped", "error"]
    progress: list[str]
    range: DateWindow | None = None


class AssistantMemoryView(BaseModel):
    id: str
    text: str


class AssistantThreadView(BaseModel):
    owner_id: int
    epoch: str
    available: bool
    messages: list[AssistantMessage]
    memories: list[AssistantMemoryView]
    active_request: str | None
    has_more: bool
