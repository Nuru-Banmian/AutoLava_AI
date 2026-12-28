import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarPlus, ChevronRight, Clock3, ReceiptText } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, friendlyApiError } from "@/api/client";
import type { components } from "@/api/generated";
import { currentSessionScope } from "@/auth/sessionScope";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { dashboardKey } from "@/lib/user-api";

type Reminder = components["schemas"]["Reminder"];
type Row = { key: string; entries: Reminder[] };
type Choice = { keys: string[]; ignored: boolean };
type Month = components["schemas"]["SettlementMonthResponse"];

function visibleRows(items: Reminder[]) {
  const rows = new Map<string, Row>();
  for (const item of items) {
    const key = item.kind === "invoice" ? item.date.slice(0, 7) : item.key;
    const row = rows.get(key);
    if (row) row.entries.push(item);
    else rows.set(key, { key, entries: [item] });
  }
  // The API orders ledger dates first and invoices by ascending opening month.
  return [...rows.values()];
}

function monthLabel(month: string) {
  return `${month.slice(0, 4)}年${Number(month.slice(5, 7))}月`;
}

function MonthlyLink({ row, storeId }: { row: Row; storeId: number }) {
  const month = row.key;
  // The reminder carries an invoice id, not a company id. Reuse the settlement
  // page's month cache for multi-invoice rows only. Names can change or coincide.
  const multiple = row.entries.length > 1;
  const detail = useQuery({
    queryKey: ["settlement-month", currentSessionScope(), storeId, month],
    queryFn: ({ signal }) => api<Month>(`/settlements/${storeId}/months/${month}`, { signal }),
    enabled: multiple, retry: 1, staleTime: 10_000, refetchInterval: 20_000,
  });
  const ids = new Set(row.entries.map(item => item.invoice_id));
  const pending = detail.data?.records.filter(record => record.status === "pending" && ids.has(record.id));
  const count = !multiple ? 1 : !detail.isError && pending?.length === ids.size
    ? new Set(pending.map(record => record.company_id)).size : null;
  return <Link className="wb-task-link" to={`/settlements?month=${month}&store=${storeId}`}>
    <span className="wb-symbol invoice"><ReceiptText size={18} /></span>
    <span><b>{monthLabel(month)}</b><small>{count !== null ? `${count} 家公司待结算`
      : detail.isFetching ? "正在统计公司…" : "统计暂不可用，查看结算"}</small></span>
    <ChevronRight size={15} aria-hidden />
  </Link>;
}

async function updateChoices(path: string, choice: Choice, scope: number) {
  const keys = new Set(choice.keys);
  // Recheck the clicked snapshot before bulk writes. Concurrent new invoices
  // are never added, nor do we claim another session's previous ignores for undo.
  if (choice.ignored && choice.keys[0].startsWith("invoice:")) {
    const latest = await api<Reminder[]>(path);
    const visible = new Set(latest.filter(item => !item.ignored).map(item => item.key));
    for (const key of keys) if (!visible.has(key)) keys.delete(key);
  }
  const applied = new Set<string>();
  let failure: unknown;
  for (const key of keys) {
    if (scope !== currentSessionScope()) break;
    try {
      await api<void>(path, { method: "PUT", body: JSON.stringify({ key, ignored: choice.ignored }) });
      applied.add(key);
    } catch (error) {
      failure = error;
      break;
    }
  }
  if (failure && !applied.size) throw failure;
  return { applied, partial: !!failure };
}

function ledgerLabel(item: Reminder) {
  return `${Number(item.date.slice(5, 7))} 月 ${Number(item.date.slice(8))} 日${item.kind === "missing" ? "未录入" : "未统计"}`;
}

function LedgerLink({ item }: { item: Reminder }) {
  const Icon = item.kind === "missing" ? CalendarPlus : Clock3;
  return <Link className="wb-task-link" to={`/ledger?date=${item.date}`}>
    <span className={`wb-symbol ${item.kind}`}><Icon size={18} /></span>
    <span><b>{ledgerLabel(item)}</b><small>{item.kind === "missing" ? "补记当天台账" : "可保留未统计状态"}</small></span>
    <ChevronRight size={15} aria-hidden />
  </Link>;
}

export function useHomeReminders(storeId: number, today: string, active: boolean, settlement: boolean) {
  const client = useQueryClient();
  const [dialog, setDialog] = useState(false);
  const [undo, setUndo] = useState<string[]>([]);
  const [partial, setPartial] = useState(false);
  const scope = currentSessionScope();
  const queryKey = [...dashboardKey(storeId), "reminders", scope, today, settlement];
  const path = `/dashboard/${storeId}/reminders`;
  const query = useQuery({
    queryKey, enabled: active, retry: 1, refetchInterval: 20_000,
    queryFn: async ({ signal }) => (await api<Reminder[]>(path, { signal })).filter(item => !item.ignored),
  });
  const change = useMutation({
    mutationFn: (choice: Choice) => updateChoices(path, choice, scope),
    onMutate: () => setPartial(false),
    onSuccess: async ({ applied, partial }, choice) => {
      if (scope !== currentSessionScope()) return;
      await client.cancelQueries({ queryKey });
      // Undo waits for the next read to confirm the item is still outstanding.
      if (choice.ignored) client.setQueryData<Reminder[]>(queryKey, items => items?.filter(item => !applied.has(item.key)));
      setPartial(partial);
      setUndo(choice.ignored ? [...applied] : choice.keys.filter(key => !applied.has(key)));
    },
    onSettled: () => client.invalidateQueries({ queryKey }),
  });
  useEffect(() => {
    if (!undo.length) return;
    const timer = window.setTimeout(() => setUndo([]), 6500);
    return () => window.clearTimeout(timer);
  }, [undo]);

  if (!active) return { overlay: null, panel: null };
  const items = (query.data ?? []).filter(item => settlement || item.kind !== "invoice");
  const visible = visibleRows(items);
  const list = (rows: Row[]) => <ul className="wb-tasks">{rows.map(row => {
    const item = row.entries[0];
    const monthly = item.kind === "invoice";
    const target = monthly ? `${monthLabel(row.key)}待结算公司` : ledgerLabel(item);
    return <li key={row.key}>
      {monthly ? <MonthlyLink row={row} storeId={storeId} /> : <LedgerLink item={item} />}
      <button disabled={change.isPending} className="wb-skip" type="button"
        aria-label={`忽略${target}`}
        onClick={() => change.mutate({ keys: row.entries.map(entry => entry.key), ignored: true })}>
        忽略
      </button>
    </li>;
  })}</ul>;
  const error = query.isError ? <p role="alert" className="wb-error">
    {query.data ? "提醒刷新失败，显示上次结果。" : "提醒加载失败。"}
    <button onClick={() => void query.refetch()}>重试</button></p> : null;
  const canUndo = undo.length > 0;
  const notice = change.error || partial || canUndo ? <>
    {(change.error || partial) && <p className="wb-error" role="alert">
      {partial ? "部分操作未完成，请核对剩余提醒后重试。" : friendlyApiError(change.error, "操作失败，请重试")}
      <button onClick={() => { change.reset(); setPartial(false); }}>关闭</button></p>}
    {canUndo && <div className="wb-undo" role="status">已忽略
      <button disabled={change.isPending} onClick={() => change.mutate({ keys: undo, ignored: false })}>撤销</button>
    </div>}
  </> : null;
  const panel = visible.length || query.isPending || error
    ? <section className="wb-box wb-attention" aria-label="需要关注">
      <div className="wb-row"><h2>需要关注</h2>
        {query.data && (visible.length > 4
          ? <button className="wb-link" onClick={() => setDialog(true)}>查看全部 {visible.length} 项</button>
          : <small>{visible.length} 项</small>)}
      </div>
      {query.isPending && <p role="status">正在加载提醒…</p>}
      {!dialog && error}
      {list(visible.slice(0, 4))}
    </section> : null;
  const overlay = <>
    {!dialog && notice && <div className="wb-toast">{notice}</div>}
    <Dialog open={dialog} onOpenChange={setDialog}>
      <DialogContent className="wb-reminder-dialog">
        <DialogHeader>
          <DialogTitle>需要关注</DialogTitle>
          <DialogDescription>忽略提醒不会修改台账或账款。</DialogDescription>
        </DialogHeader>
        {error}
        {query.isPending ? <p role="status">正在加载提醒…</p> : visible.length ? list(visible) :
          !error && <p>当前没有需要关注的事项</p>}
        {notice}
      </DialogContent>
    </Dialog>
  </>;
  return { panel, overlay };
}
