"""One turn's allowlisted read tools, chart snapshots and non-executable proposals."""

import json
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.assistant.actions import merge_ledger_arguments, prepare_action
from app.assistant.comparisons import comparison_reference, split_comparison, summary_reads
from app.assistant.context import RuntimeContext, json_text, model_json
from app.assistant.deepseek import ModelError, ToolCall
from app.assistant.memory import prepare_memory
from app.assistant.queries import run_query
from app.assistant.settlement_match import require_whole_payment
from app.assistant.threads import Scope

PROGRESS = {
    "query_analytics": "正在比较经营数据",
    "query_ledger": "正在核对每日台账",
    "query_settlements": "正在查询发票",
    "query_rules": "正在核对统计口径",
    "show_chart": "正在整理图表",
    "calculate": "正在计算",
    "prepare_ledger_save": "正在准备记账草稿",
    "prepare_ledger_delete": "正在核对删除影响",
    "prepare_settlement_confirm": "正在匹配待到账记录",
    "prepare_settlement_revoke": "正在核对已到账记录",
    "propose_memory": "正在准备记忆建议",
}
MAX_RESULT = 20_000
MAX_DATA = 65_000
MAX_STEPS = 24
MAX_DRAFTS = 12


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate parameter")
        result[key] = value
    return result


def _arguments(call: ToolCall) -> dict:
    try:
        args = json.loads(call.arguments, object_pairs_hook=_unique)
        if not isinstance(args, dict):
            raise ValueError("not an object")
        json_text(args).encode()
        return args
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, "工具参数不完整，请核对后重试。") from None


def _add_unique(items: list, new: list) -> None:
    for value in new:
        if value not in items:
            items.append(value)


@dataclass
class TurnTools:
    context: RuntimeContext
    question: str
    cache: dict = field(default_factory=dict)
    proposals: dict[str, dict] = field(default_factory=dict)
    inputs: dict[str, dict] = field(default_factory=dict)
    blocked: set[str] = field(default_factory=set)
    sensitive: set[str] = field(default_factory=set)
    reads: list[dict] = field(default_factory=list)
    navigation: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    brief_markdown: str | None = None
    steps: int = 0
    used: int = 0

    @property
    def summaries(self) -> list[str]:
        return list(dict.fromkeys(read["summary"] for read in self.reads))

    def _collect(self, key: str) -> list:
        items = []
        for read in self.reads:
            _add_unique(items, read[key])
        return items

    @property
    def blocks(self) -> list:
        return self._collect("blocks")

    @property
    def evidence(self) -> list:
        links = [*self.navigation, *self._collect("evidence")]
        pair = comparison_reference(summary_reads(self.reads))
        if pair:
            # Store only the canonical dates and display alongside the analysis
            # link. AssistantEvidence omits this internal hint on the wire.
            for i, link in enumerate(links):
                if link["kind"] == "analysis" and all(link[k] == pair[k] for k in ("start", "end")):
                    links[i] = {**link, "comparison": pair}
                    break
        return links

    def missing_comparison(self) -> dict | None:
        if self.proposals or self.steps >= MAX_STEPS or self.used >= MAX_DATA:
            return None
        summaries = summary_reads(self.reads)
        target = self.context.comparison
        if target:
            actual = comparison_reference(summaries)
            if not actual or any(actual.get(k) != v for k, v in target.items()):
                return target
            return None
        return split_comparison(self.question, summaries)

    async def reconcile(self, session: AsyncSession, scope: Scope, pair: dict) -> None:
        # Reuse the normal tool authorization, parameter validation and budget.
        # Only replace superseded snapshots after a successful atomic read.
        old = summary_reads(self.reads)
        count = len(self.reads)
        call = ToolCall("reconcile", "query_analytics", json_text(pair))
        result = await self.invoke(session, scope, call)
        # The final reply must be written with the same fresh data as the chart.
        self.context.messages.extend(
            [
                {"role": "assistant", "content": "", "tool_calls": [call.wire()]},
                result,
            ]
        )
        if len(self.reads) > count:
            comparison = self.reads.pop()
            self.reads = [comparison, *(r for r in self.reads if r not in old)]

    async def invoke(self, session: AsyncSession, scope: Scope, call: ToolCall) -> dict:
        self.steps += 1
        if self.steps > MAX_STEPS or self.used >= MAX_DATA:
            raise ModelError("本次查询量达到上限，请缩小日期范围或分次提问。")
        try:
            if not any(t["function"]["name"] == call.name for t in self.context.tools):
                raise HTTPException(422, "该工具不在当前门店的允许范围内。")
            arguments = _arguments(call)
            if call.name == "propose_memory":
                data = self._suggest(scope, arguments)
            elif call.name.startswith("prepare_"):
                data = await self._draft(session, scope, call.name, arguments)
            else:
                data = await self._query(session, scope, call.name, arguments)
            content = model_json(data)
        except HTTPException as exc:
            # These are validated tool-level failures. Authorization of the conversation
            # itself is checked independently before each tool, API call and final write.
            if exc.status_code not in (403, 404, 409, 422):
                raise
            detail = exc.detail if isinstance(exc.detail, str) else "无法完成这一步，请核对条件。"
            _add_unique(self.errors, [detail])
            content = model_json({"error": detail, "completed": False})
        self.used += len(content)
        return {"role": "tool", "tool_call_id": call.id, "content": content}

    async def _query(self, session: AsyncSession, scope: Scope, name: str, arguments: dict) -> dict:
        if (
            name in {"query_analytics", "query_ledger"}
            and self.context.page_range
            and all(arguments.get(k) is None for k in ("period", "start", "end"))
        ):
            arguments = {**arguments, **self.context.page_range}
        outcome = await run_query(session, scope.store, scope.user, name, arguments, self.cache)
        data = outcome["data"]
        size = len(json_text(data))
        if size > MAX_RESULT or self.used + size > MAX_DATA:
            raise HTTPException(422, "结果较多，请缩短查询时间或减少字段。本次明细未读完。")
        self.sensitive.update(outcome["sensitive"])
        if name != "query_rules":
            self.reads.append(outcome)
        return data

    def _suggest(self, scope: Scope, args: dict) -> dict:
        draft = prepare_memory(args, self.context.memories, self.context.revision, scope.store.name)
        key = "memory:" + draft["payload"]["text"]
        if len(self.proposals) >= MAX_DRAFTS:
            raise HTTPException(422, "本轮建议过多，请分次提交。")
        self.proposals[key] = draft
        return {"proposal": "记忆建议待本人点击，尚未保存。"}

    async def _draft(self, session: AsyncSession, scope: Scope, name: str, args: dict) -> dict:
        draft = await prepare_action(session, scope.store, scope.user, name, args)
        if name == "prepare_settlement_confirm":
            require_whole_payment(self.question, draft)
        key = draft["payload"]["target_key"]
        if key in self.blocked:
            raise HTTPException(422, "同一对象有矛盾的要求，请先向本人澄清。")
        previous = self.proposals.get(key)
        if name == "prepare_ledger_delete":
            deletes = {k for k, v in self.proposals.items() if v["kind"] == "ledger_delete"}
            if deletes - {key} or "multiple_deletes" in self.blocked:
                for target in deletes:
                    self.proposals.pop(target)
                self.blocked.add("multiple_deletes")
                raise HTTPException(422, "一次只可准备删除一条台账，请先选定某一天。")
        if previous and self.inputs[key] != args:
            try:
                if draft["kind"] != "ledger_save" or previous["kind"] != "ledger_save":
                    raise HTTPException(422, "同一对象的操作要求不同，请先核对。")
                args = merge_ledger_arguments(self.inputs[key], args)
                draft = await prepare_action(session, scope.store, scope.user, name, args)
            except HTTPException:
                self.proposals.pop(key)
                self.blocked.add(key)
                raise
        if not previous and len(self.proposals) >= MAX_DRAFTS:
            raise HTTPException(422, "一次最多准备 12 笔，请分次处理剩余事项。")
        self.proposals[key] = draft
        self.inputs[key] = args
        self.sensitive.update(draft["payload"]["sensitive"])
        return {
            "action": draft["kind"],
            "status": "待本人核对" if draft["complete"] else "需要补充信息",
            "message": draft["preview"].get("warning"),
            "committed": False,
        }
