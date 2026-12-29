import { ArrowUpRight, CalendarDays, ChartNoAxesCombined, ReceiptText } from "lucide-react";
import { useState } from "react";

import { api } from "@/api/client";
import type { components } from "@/api/generated";
import type { AccessibleStore } from "@/api/types";
import { loadLedgerRecord, storeLocalToday } from "@/lib/user-api";
import { validDay } from "@/navigation/assistant";
import { analysisParams } from "@/navigation/business-records-return";
import type { Evidence } from "./types";

export type OpenEvidence = (item: Evidence) => Promise<string | undefined>;

export async function resolveTarget(item: Evidence, store: AccessibleStore, signal: AbortSignal) {
  const { start, end, date, month, record_id, identity } = item;
  const today = storeLocalToday(store);
  if (item.kind === "analysis" && validDay(start) && validDay(end) && start <= end && end <= today) {
    return { to: "/analysis?" + analysisParams(store.id, "custom", { start, end }) };
  }
  if (item.kind === "ledger" && validDay(date) && date <= today) {
    const record = await loadLedgerRecord(store.id, date, signal);
    if (record ? record.store_id !== store.id || record.date !== date || record.identity !== identity : !!identity) {
      return { issue: "这天的记录已删除或变更，无法打开原记录。请重新查询。" };
    }
    return { to: "/database?date=" + date };
  }
  if (item.kind === "settlement" && store.company_settlement_enabled && store.is_active !== false
    && month && /^\d{4}-(0[1-9]|1[0-2])$/.test(month) && month <= today.slice(0, 7)) {
    if (record_id != null) {
      const result = await api<components["schemas"]["SettlementMonthResponse"]>(
        "/settlements/" + store.id + "/months/" + month, { signal },
      );
      if (!result.records.some(record => record.id === record_id && record.opening_month === month
        && (!identity || record.identity === identity))) {
        return { issue: "这笔开票记录已删除或变更，无法打开原记录。请重新查询。" };
      }
    }
    return { to: "/settlements?" + new URLSearchParams({ store: String(store.id), month }) };
  }
  return { issue: "这项依据已不可用，请重新查询。" };
}

const icons = { ledger: CalendarDays, settlement: ReceiptText, analysis: ChartNoAxesCombined };

export function EvidenceList({ items, open }: { items: Evidence[]; open: OpenEvidence }) {
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState<string>();
  const [expanded, setExpanded] = useState(false);
  if (!items.length) return null;
  async function inspect(item: Evidence) {
    setIssue(undefined);
    setBusy(true);
    try {
      setIssue(await open(item));
    } finally {
      setBusy(false);
    }
  }
  return <div className="grid min-w-0 gap-1">
    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
      {(expanded ? items : items.slice(0, 3)).map((item, i) => {
        const Icon = icons[item.kind];
        return Icon && <button key={i} type="button" disabled={busy} onClick={() => void inspect(item)}
          className="inline-flex min-h-10 min-w-0 max-w-full items-center gap-1.5 rounded-lg border bg-card px-2.5 py-1.5 text-left text-[13px] font-medium text-primary hover:bg-accent disabled:opacity-60">
          <Icon aria-hidden className="shrink-0" size={15} /><span>{item.label}</span><ArrowUpRight size={14} className="shrink-0" aria-hidden />
        </button>;
      })}
      {items.length > 3 && <button type="button" className="px-2 text-[13px] text-primary hover:underline" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>{expanded ? "收起依据" : "另有 " + (items.length - 3) + " 项依据"}</button>}
    </div>
    {issue && <p role="alert" className="text-sm text-destructive">{issue}</p>}
  </div>;
}
