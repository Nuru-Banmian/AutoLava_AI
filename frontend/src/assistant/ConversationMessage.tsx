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
  previousReply?: Message["brief_markdown"];
  store: AccessibleStore;
  askAgain?: () => void;
  open: OpenEvidence;
  update: UpdateCard;
  disabled: boolean;
  busy: string;
}

function Progress({ message }: { message: Message }) {
  return <div className="flex items-center gap-1.5 text-[13px] text-muted-foreground">
    <LoaderCircle aria-hidden className="size-4 shrink-0 motion-safe:animate-spin" />
    <span role="status">{message.progress.at(-1) ?? "正在处理提问…"}</span>
  </div>;
}

const tableDivider = /^[ \t]*\|?[ \t]*:?-+:?[ \t]*\|[ \t]*:?-+:?[ \t]*(?:\||\r?$)/m;

function tableFooter(text: string) {
  const parts = text.trimEnd().split(/\r?\n[ \t]*\r?\n/);
  const last = parts.at(-1);
  return last && !/[\r\n]|^[ \t]*[>#|]/.test(last) && tableDivider.test(parts.at(-2) ?? "")
    ? last : undefined;
}

function splitNote(text: string, previous: MessageProps["previousReply"]): { body: string; note?: string } {
  const marker = /\r?\n[ \t]*\r?\n>[ \t]*\[!NOTE\](?=\s|$)/i.exec(text);
  if (!marker) {
    // When rearranging a table, the model sometimes copies its footer verbatim.
    if (!previous) return { body: text };
    const footer = tableFooter(text);
    if (footer && footer === tableFooter(previous)) {
      return { body: text.trimEnd().slice(0, -footer.length).trimEnd(), note: footer };
    }
    return { body: text };
  }
  const body = text.slice(0, marker.index).trimEnd();
  const lines = text.slice(marker.index).trim().split(/\r?\n/);
  if (!body || lines.some(line => !line.startsWith(">"))) return { body: text };
  const note = lines.map(line => line.replace(/^> ?/, "")).join("\n").replace(/^\[!NOTE\]\s*/i, "");
  return note ? { body, note } : { body: text };
}

function Answer({ message, open, previousReply }: Pick<MessageProps, "message" | "open" | "previousReply">) {
  const { status, brief_markdown: reply, blocks, text, evidence } = message;
  const details = status === "done" && !!reply;
  const { body, note } = details ? splitNote(reply, previousReply) : { body: text };
  // A Markdown comparison often comes with the individual source tables.
  // Preserve those under the answer and keep interactive charts in view.
  const inlineTable = details && tableDivider.test(body);
  const sources = inlineTable ? blocks.filter(block => block.type === "table") : [];
  const visible = inlineTable ? blocks.filter(block => block.type !== "table") : blocks;

  return <>
    {status === "running" ? <Progress message={message} /> : status === "done"
      ? <AnswerMarkdown text={body} brief={details} />
      : <p className="whitespace-pre-wrap leading-[1.85]">{text}</p>}
    {visible.map((block, i) => <Snapshot key={i} block={block} />)}
    {details
      ? <details className="group/source min-w-0 scroll-my-3 text-sm" onToggle={({ currentTarget, target }) => {
        if (currentTarget === target && currentTarget.open) currentTarget.scrollIntoView({ block: "nearest" });
      }}>
        <summary className="flex min-h-9 w-fit cursor-pointer list-none items-center gap-1 text-[13px] text-muted-foreground hover:text-primary">
          查看依据<ChevronDown aria-hidden className="size-4 group-open/source:rotate-180" />
        </summary>
        <div className="mt-1 grid min-w-0 gap-3 border-l-2 pl-3">
          {note && <AnswerMarkdown text={note} />}
          <EvidenceList items={evidence} open={open} />
          {sources.map((block, i) => <Snapshot key={i} block={block} />)}
          {text.split("\n\n").map((part, i) =>
            <p key={i} className="whitespace-pre-wrap leading-relaxed text-muted-foreground">{part}</p>)}
        </div>
      </details>
      : <EvidenceList items={evidence} open={open} />}
  </>;
}

export function ConversationMessage({ message, previousReply, store, askAgain, open, update, disabled, busy }: MessageProps) {
  const time = <StoreTime time={message.created_at} timezone={store.timezone} />;
  if (message.role === "user") return <article aria-label="你的提问" className="ml-auto grid w-fit max-w-[90%] justify-items-end gap-1.5">
    <div className="flex flex-wrap justify-end gap-x-2 text-xs text-muted-foreground">
      {message.range && <span>{message.range.start} 至 {message.range.end}</span>}{time}
    </div>
    <p className="rounded-2xl rounded-tr-sm bg-primary px-4 py-2.5 whitespace-pre-wrap text-primary-foreground">{message.text}</p>
  </article>;
  return <article aria-label="AI 回复" className="grid min-w-0 gap-2.5">
    <header className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span aria-hidden className="grid size-7 place-items-center rounded-lg bg-accent text-primary"><Sparkles size={16} /></span>
      <b className="text-sm font-semibold">AI 助手</b>
      <span className="sr-only">{time}</span>
    </header>
    <Answer message={message} previousReply={previousReply} open={open} />
    {["error", "stopped"].includes(message.status) && <div className="flex flex-wrap items-center gap-x-3 text-sm text-amber-900">
      <span role="status">{message.status === "error" ? "本轮未完成" : "已停止回答"}</span>
      {askAgain && <Button size="sm" variant="link" onClick={askAgain}>重新提问</Button>}
    </div>}
    {message.status === "done" && message.cards.map(card =>
      <ActionCard key={card.id} card={card} store={store} open={open} update={update}
        disabled={disabled} updating={busy === "/cards/" + encodeURIComponent(card.id)} />)}
  </article>;
}
