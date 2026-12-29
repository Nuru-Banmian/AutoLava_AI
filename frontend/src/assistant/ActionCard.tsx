import { AlertTriangle, CheckCircle2, PencilLine } from "lucide-react";
import { useState } from "react";

import type { AccessibleStore } from "@/api/types";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { storeLocalToday } from "@/lib/user-api";
import { CardEditor } from "./CardEditor";
import { EvidenceList, type OpenEvidence } from "./EvidenceList";
import { StoreTime } from "./StoreTime";
import type { Card, UpdateCard } from "./types";

const labels = {
  pending: "待确认", incomplete: "待补充", delete_review: "等待再次确认",
  done: "已完成", skipped: "已跳过", expired: "已失效", stale: "需要重新核对",
};

function Preview({ card }: { card: Card }) {
  const compare = card.lines.some(line => line.before != null);
  return <>
    {card.subtitle && <p className="whitespace-pre-wrap text-sm text-muted-foreground">{card.subtitle}</p>}
    {card.warning && <p className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-sm leading-relaxed text-amber-900">
      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /><span className="whitespace-pre-wrap">{card.warning}</span>
    </p>}
    {!!card.lines.length && <table className="w-full table-fixed text-left text-sm">
      {compare && <thead className="text-xs text-muted-foreground">
        <tr><th className="py-2 font-normal">项目</th><th className="font-normal">原来</th><th className="font-normal">更改后</th></tr>
      </thead>}
      <tbody>{card.lines.map((line, i) => <tr key={i} className="border-t align-top">
        <th scope="row" className="w-1/3 py-2 pr-2 font-normal text-muted-foreground">{line.label}</th>
        {line.before != null && <td className="whitespace-pre-wrap py-2 pr-2 text-muted-foreground">{line.before}</td>}
        <td className={"whitespace-pre-wrap py-2 font-medium " + (line.before != null && line.after !== line.before ? "text-primary" : "")}
          colSpan={compare && line.before == null ? 2 : 1}>{line.after}</td>
      </tr>)}</tbody>
    </table>}
  </>;
}

interface ActionCardProps {
  card: Card;
  store: AccessibleStore;
  open: OpenEvidence;
  update: UpdateCard;
  disabled: boolean;
  updating: boolean;
}

export function ActionCard({ card, store, open, update, disabled, updating }: ActionCardProps) {
  const [editing, setEditing] = useState<number | null>(null);
  const [reviewVersion, setReviewVersion] = useState<number | null>(null);
  const memory = card.kind === "memory";
  const deleting = card.kind === "ledger_delete";
  const review = deleting || card.requires_review;
  const done = card.status === "done";
  const actionable = ["pending", "incomplete", "delete_review", "stale"].includes(card.status);
  const canWrite = memory || store.is_active !== false;
  const showEditor = canWrite && card.fields.length > 0 && (card.status === "incomplete"
    || card.status === "pending" && editing === card.version);
  const label = memory && card.status === "skipped" ? "未记住"
    : deleting && card.status === "skipped" ? "已取消" : labels[card.status];

  function startReview() {
    if (card.status === "delete_review") setReviewVersion(card.version);
    else {
      setReviewVersion(card.version + 1);
      void update(card, "review_delete");
    }
  }

  return <section aria-label={card.title} className="grid min-w-0 gap-3 rounded-xl border bg-card p-3 text-sm shadow-sm sm:p-4">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 flex-1">
        <p className="mb-1 text-xs text-muted-foreground">{store.name} · {memory ? "个人记忆" : "业务操作"}</p>
        <h3 className="text-base font-semibold">{card.title}</h3>
      </div>
      <span className={"rounded-md px-2 py-1 text-xs font-medium " + (done ? "bg-emerald-50 text-emerald-800"
        : !actionable ? "bg-muted text-muted-foreground" : review || card.status === "stale" ? "bg-amber-50 text-amber-900" : "bg-accent text-primary")}>
        {updating ? "处理中…" : label}
      </span>
    </div>
    {showEditor
      ? <>
        {card.status === "incomplete" && <Preview card={card} />}
        <CardEditor key={card.version} card={card} disabled={disabled} today={storeLocalToday(store)}
          update={update} cancel={() => setEditing(null)} />
      </>
      : <Preview card={card} />}
    {done && card.result && <div role="status" className="grid gap-1 rounded-lg bg-emerald-50 p-3 text-emerald-900">
      <strong className="flex items-center gap-1.5 text-[13px]"><CheckCircle2 className="size-4" aria-hidden />系统回执</strong>
      <p className="whitespace-pre-wrap">{card.result}</p>
      {card.processed_at && <small><StoreTime time={card.processed_at} timezone={store.timezone} /></small>}
    </div>}
    {!done && card.result && <p className="text-muted-foreground">{card.result}</p>}
    {card.evidence && !showEditor && <EvidenceList items={card.evidence} open={open} />}
    {actionable && !canWrite && <p className="text-sm text-muted-foreground">该门店已归档，不能提交这笔操作。</p>}
    {card.status === "stale" && <p className="text-amber-900">原记录或配置已变化，请核对最新预览。</p>}
    {actionable && !showEditor && <div className="flex flex-wrap items-center justify-end gap-2">
      <Button size="sm" variant="ghost" className="mr-auto text-muted-foreground" disabled={disabled}
        onClick={() => void update(card, "skip")}>{memory ? "不记" : deleting ? "取消删除" : "跳过"}</Button>
      {canWrite && card.status === "stale" && <Button disabled={disabled} onClick={() => void update(card, "refresh")}>重新核对</Button>}
      {canWrite && card.status === "pending" && !!card.fields.length && <Button variant="outline" size="sm"
        disabled={disabled} onClick={() => setEditing(card.version)}><PencilLine aria-hidden />编辑草稿</Button>}
      {canWrite && (card.status === "pending" || card.status === "delete_review") &&
        <Button disabled={disabled} size="sm" variant={review ? "destructive" : "default"}
          onClick={() => review || card.status === "delete_review" ? startReview() : void update(card, "confirm")}>
          {deleting ? "删除这笔台账" : memory ? "记住" : card.confirm_label}
        </Button>}
    </div>}
    {canWrite && card.status === "delete_review" && <AlertDialog open={reviewVersion === card.version}
      onOpenChange={visible => {
        if (!visible && !updating) {
          setReviewVersion(null);
          if (!disabled) void update(card, "skip");
        }
      }}>
      <AlertDialogContent className="flex flex-col [overflow-wrap:anywhere]">
        <div className="grid min-h-0 min-w-0 gap-4 overflow-y-auto" tabIndex={0} role="region" aria-label="核对变更影响">
          <AlertDialogHeader>
            <AlertDialogTitle>{deleting ? "确认删除这笔台账？" : "再次确认台账变更"}</AlertDialogTitle>
            <AlertDialogDescription>{store.name} · {card.title}</AlertDialogDescription>
          </AlertDialogHeader>
          <Preview card={card} />
        </div>
        <AlertDialogFooter className="shrink-0">
          <AlertDialogCancel disabled={updating}>{deleting ? "取消删除" : "取消变更"}</AlertDialogCancel>
          <Button variant="destructive" disabled={disabled}
            onClick={() => { setReviewVersion(null); void update(card, "confirm"); }}>
            {deleting ? "确认删除" : card.confirm_label}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>}
  </section>;
}
