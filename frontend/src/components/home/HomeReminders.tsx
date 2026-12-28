import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, CalendarPlus, ChevronRight, Clock3, ReceiptText } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, friendlyApiError } from "@/api/client";
import type { components } from "@/api/generated";
import { currentSessionScope } from "@/auth/sessionScope";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { dashboardKey, formatWholeEuro } from "@/lib/user-api";

type Reminder = components["schemas"]["Reminder"];
type Choice = components["schemas"]["ReminderChoice"];

function label(item: Reminder) {
  if (item.kind === "invoice") return `${item.company} · ${formatWholeEuro(item.amount ?? null)}`;
  return `${Number(item.date.slice(5, 7))} 月 ${Number(item.date.slice(8))} 日${item.kind === "missing" ? "未录入" : "未统计"}`;
}

function ReminderLink({ item, storeId }: { item: Reminder; storeId: number }) {
  const invoice = item.kind === "invoice";
  const Icon = invoice ? ReceiptText : item.kind === "missing" ? CalendarPlus : Clock3;
  const month = item.date.slice(0, 7);
  const subtitle = invoice ? `${month} · 待到账 · #${item.invoice_id}` : item.kind === "missing" ? "补记当天台账" : "可保留未统计状态";
  return <Link className="wb-task-link" to={invoice ? `/settlements?month=${month}&store=${storeId}` : `/ledger?date=${item.date}`}>
    <span className={`wb-symbol ${item.kind}`}><Icon size={18} /></span>
    <span><b>{invoice ? <><span className="wb-company" title={item.company ?? undefined}>{item.company}</span> · {formatWholeEuro(item.amount ?? null)}</> : label(item)}</b><small>{subtitle}</small></span>
    <ChevronRight size={15} aria-hidden />
  </Link>;
}

export function useHomeReminders(storeId: number, today: string, active: boolean, settlement: boolean) {
  const client = useQueryClient();
  const [dialog, setDialog] = useState<"all" | "hidden" | null>(null);
  const [undo, setUndo] = useState<string | null>(null);
  const scope = currentSessionScope();
  const queryKey = [...dashboardKey(storeId), "reminders", scope, today, settlement];
  const path = `/dashboard/${storeId}/reminders`;
  const query = useQuery({
    queryKey, enabled: active, retry: 1, refetchInterval: 20_000,
    queryFn: ({ signal }) => api<Reminder[]>(path, { signal }),
  });
  const change = useMutation({
    mutationFn: (choice: Choice) => api<void>(path, { method: "PUT", body: JSON.stringify(choice) }),
    onSuccess: async (_, choice) => {
      if (scope !== currentSessionScope()) return;
      await client.cancelQueries({ queryKey });
      // Drop a restored entry until the next read confirms it still qualifies.
      client.setQueryData<Reminder[]>(queryKey, items => choice.ignored
        ? items?.map(item => item.key === choice.key ? { ...item, ignored: true } : item)
        : items?.filter(item => item.key !== choice.key));
      setUndo(choice.ignored ? choice.key : null);
    },
    onSettled: () => client.invalidateQueries({ queryKey }),
  });
  useEffect(() => {
    if (!undo) return;
    const timer = window.setTimeout(() => setUndo(null), 6500);
    return () => window.clearTimeout(timer);
  }, [undo]);

  if (!active) return { manager: null, panel: null };
  const items = (query.data ?? []).filter(item => settlement || item.kind !== "invoice");
  const visible = items.filter(item => !item.ignored);
  const hidden = items.filter(item => item.ignored);
  const list = (rows: Reminder[]) => <ul className="wb-tasks">{rows.map(item =>
    <li key={item.key}>
      <ReminderLink item={item} storeId={storeId} />
      <button disabled={change.isPending} className="wb-skip" type="button"
        aria-label={`${item.ignored ? "恢复" : "忽略"}${label(item)}${item.invoice_id ? " #" + item.invoice_id : ""}`}
        onClick={() => change.mutate({ key: item.key, ignored: !item.ignored })}>
        {item.ignored ? "恢复" : "忽略"}
      </button>
    </li>)}</ul>;
  const error = query.isError ? <p role="alert" className="wb-error">
    {query.data ? "提醒刷新失败，显示上次结果。" : "提醒加载失败。"}
    <button onClick={() => void query.refetch()}>重试</button></p> : null;
  const notice = change.error
    ? <p className="wb-error" role="alert">{friendlyApiError(change.error, "操作失败，请重试")} <button onClick={() => change.reset()}>关闭</button></p>
    : undo && hidden.some(item => item.key === undo)
      ? <div className="wb-undo" role="status">已忽略这一条提醒
        <button disabled={change.isPending} onClick={() => change.mutate({ key: undo, ignored: false })}>撤销</button>
      </div> : null;
  const panel = visible.length || query.isPending || error
    ? <section className="wb-box wb-attention" aria-label="需要关注">
      <div className="wb-row"><h2>需要关注</h2>
        {query.data && (visible.length > 4
          ? <button className="wb-link" onClick={() => setDialog("all")}>查看全部 {visible.length} 项</button>
          : <small>{visible.length} 项</small>)}
      </div>
      {query.isPending && <p role="status">正在加载提醒…</p>}
      {!dialog && error}
      {list(visible.slice(0, 4))}
    </section> : null;
  const managing = dialog === "hidden";
  const shown = managing ? hidden : visible;
  const manager = <>
    <button className="wb-manage" title="已忽略提醒" aria-label="已忽略提醒" onClick={() => setDialog("hidden")}>
      <Bell size={17} /><span>已忽略提醒</span>{hidden.length > 0 && <b>{hidden.length}</b>}
    </button>
    {!dialog && notice && <div className="wb-toast">{notice}</div>}
    <Dialog open={dialog !== null} onOpenChange={open => { if (!open) setDialog(null); }}>
      <DialogContent className="wb-reminder-dialog">
        <DialogHeader>
          <DialogTitle>{managing ? "已忽略提醒" : "需要关注"}</DialogTitle>
          <DialogDescription>{managing ? "仅影响本人在当前门店的提醒。恢复后，仍需关注的事项会重新显示。" : "忽略提醒不会修改台账或账款。"}</DialogDescription>
        </DialogHeader>
        {error}
        {query.isPending ? <p role="status">正在加载提醒…</p> : shown.length ? list(shown) :
          !error && <p>{managing ? "暂无可恢复的提醒" : "当前没有需要关注的事项"}</p>}
        {notice}
      </DialogContent>
    </Dialog>
  </>;
  return { panel, manager };
}
