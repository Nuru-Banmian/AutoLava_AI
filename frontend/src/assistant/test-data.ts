import type { AccessibleStore } from "@/api/types";
import type { Card, Message, Thread } from "./types";

export const shop: AccessibleStore = {
  id: 1, name: "测试一店", timezone: "Europe/Rome", is_active: true, wash_count_enabled: false, company_settlement_enabled: true,
};

export function draft(patch: Partial<Card> = {}): Card {
  return {
    id: "draft-1", kind: "ledger_save", version: 1, title: "补记 2026-11-12", subtitle: "营业",
    lines: [{ label: "营业额", before: "未统计", after: "€520" }],
    fields: [{ key: "revenue", label: "营业额", type: "amount", value: "520", required: true }],
    confirm_label: "确认保存", requires_review: false, status: "pending", ...patch,
  };
}

export function message(patch: Partial<Message> = {}): Message {
  return {
    id: "a1", request_id: "r1", role: "assistant", text: "请核对。", status: "done",
    created_at: "2026-11-12T04:00:00Z", cards: [], evidence: [], blocks: [], progress: [], ...patch,
  };
}

export function history(...messages: Message[]): Thread {
  return { owner_id: 10, epoch: "e1", available: true, active_request: null, messages, memories: [], has_more: false };
}
