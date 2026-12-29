import { ChevronDown, LoaderCircle, Sparkles } from "lucide-react";

import type { AccessibleStore } from "@/api/types";
import { Button } from "@/components/ui/button";
import { ActionCard } from "./ActionCard";
import { AnswerMarkdown } from "./AnswerMarkdown";
import { EvidenceList, type OpenEvidence } from "./EvidenceList";
import { Snapshot } from "./Snapshot";
import { StoreTime } from "./StoreTime";
import type { Message, UpdateCard } from "./types";

interface MessageProps {
  message: Message;
  store: AccessibleStore;
  askAgain?: () => void;
  open: OpenEvidence;
  update: UpdateCard;
  disabled: boolean;
  busy: string;
}

function Progress({ message }: { message: Message }) {
  const running = message.status === "running";
  const steps = message.progress;
  if (!running && !steps.length) return null;
  const label = running ? steps.at(-1) ?? "正在处理提问…" : "查看核对过程";
  return <details className="group min-w-0 text-[13px] text-muted-foreground">
    <summary className="flex w-fit cursor-pointer list-none items-center gap-1.5 py-1.5 hover:text-primary">
      {running && <LoaderCircle aria-hidden className="size-4 shrink-0 motion-safe:animate-spin" />}
      <span role={running ? "status" : undefined}>{label}</span>
      {steps.length > 0 && <ChevronDown aria-hidden className="size-4 shrink-0 group-open:rotate-180" />}
    </summary>
    {steps.length > 0 && <ol className="mt-1 grid list-decimal gap-1.5 border-l pl-6">
      {steps.map((label, i) => <li key={i}>{label}</li>)}
    </ol>}
  </details>;
}

function AnswerText({ message }: { message: Message }) {
  const plain = <p className="whitespace-pre-wrap leading-[1.85]">{message.text}</p>;
  if (message.cards.length || message.text.includes("核对提示\n")) return plain;
  if (message.status === "running" && message.brief_markdown) return <AnswerMarkdown text={message.brief_markdown} brief />;
  if (message.status !== "done") return plain;
  if (!message.brief_markdown && !message.blocks.length && !message.evidence.length) {
    return <AnswerMarkdown text={message.text} />;
  }
  const paragraphs = message.text.split("\n\n");
  // Keep the previous chart layout for historical snapshots without a separate brief.
  if (!message.brief_markdown && (message.blocks.length !== 1 || paragraphs.length < 4
    || message.text.length < 220)) return plain;
  const details = message.brief_markdown ? paragraphs : paragraphs.slice(1, -1);
  return <div className="grid min-w-0 gap-1">
    {message.brief_markdown ? <AnswerMarkdown text={message.brief_markdown} brief /> : <>
      <p className="whitespace-pre-wrap leading-relaxed font-medium">{paragraphs[0]}</p>
      <p className="whitespace-pre-wrap text-sm leading-relaxed">{paragraphs.at(-1)}</p>
    </>}
    <details className="group text-sm">
      <summary className="flex min-h-9 w-fit cursor-pointer list-none items-center gap-1 text-primary">
        查看核算明细<ChevronDown aria-hidden className="size-4 group-open:rotate-180" />
      </summary>
      <div className="mt-1 grid gap-3 border-l-2 pl-3 text-muted-foreground">
        {details.map((part, i) => <p key={i} className="whitespace-pre-wrap leading-relaxed">{part}</p>)}
      </div>
    </details>
  </div>;
}

export function ConversationMessage({ message, store, askAgain, open, update, disabled, busy }: MessageProps) {
  const time = <StoreTime time={message.created_at} timezone={store.timezone} />;
  if (message.role === "user") return <article aria-label="你的提问" className="ml-auto grid w-fit max-w-[90%] justify-items-end gap-1.5">
    <div className="flex flex-wrap justify-end gap-x-2 text-xs text-muted-foreground">
      {message.range && <span>{message.range.start} 至 {message.range.end}</span>}{time}
    </div>
    <p className="rounded-2xl rounded-tr-sm bg-primary px-4 py-2.5 whitespace-pre-wrap text-primary-foreground">{message.text}</p>
  </article>;
  const snapshot = message.evidence.length > 0 || message.blocks.length > 0;
  return <article aria-label="AI 回复" className="grid min-w-0 gap-2.5">
    <header className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span aria-hidden className="grid size-7 place-items-center rounded-lg bg-accent text-primary"><Sparkles size={16} /></span>
      <b className="text-sm font-semibold">AI 助手</b>
      <span className="text-xs text-muted-foreground">{snapshot && "查询快照 · "}{time}</span>
    </header>
    {message.text && <AnswerText message={message} />}
    {message.status === "running" && <Progress message={message} />}
    {["error", "stopped"].includes(message.status) && <div className="flex flex-wrap items-center gap-x-3 text-sm text-amber-900">
      <span role="status">{message.status === "error" ? "本轮未完成" : "已停止回答"}</span>
      {askAgain && <Button size="sm" variant="link" onClick={askAgain}>重新提问</Button>}
    </div>}
    {message.blocks.map((block, i) => <Snapshot key={i} block={block} />)}
    <EvidenceList items={message.evidence} open={open} />
    {message.status === "done" && message.cards.map(card =>
      <ActionCard key={card.id} card={card} store={store} open={open} update={update}
        disabled={disabled} updating={busy === "/cards/" + encodeURIComponent(card.id)} />)}
    {message.status !== "running" && <Progress message={message} />}
  </article>;
}
