import {
  ArrowDown, ArrowLeft, ArrowUp, CalendarDays, ChartNoAxesCombined, Euro,
  Clock3, LoaderCircle, LockKeyhole, ReceiptText, Sparkles, Square, X,
} from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { friendlyApiError } from "@/api/client";
import type { AccessibleStore } from "@/api/types";
import { useAuth } from "@/auth/AuthProvider";
import { currentSessionScope } from "@/auth/sessionScope";
import { Button } from "@/components/ui/button";
import type { DateRange } from "@/lib/business-record-ranges";
import { assistantSource } from "@/navigation/assistant";
import { useStore } from "@/stores/StoreProvider";
import { ConversationMessage } from "./ConversationMessage";
import { ConversationTools } from "./ConversationTools";
import { resolveTarget, type OpenEvidence } from "./EvidenceList";
import type { Question, Thread } from "./types";
import { useAssistantThread } from "./useAssistantThread";
import "./AssistantPage.css";

interface WorkspaceProps {
  store: AccessibleStore;
  userId: number;
}

interface Position {
  storeId: number;
  userId: number;
  top: number;
  count: number;
  range: DateRange | null;
}

function useMobileViewport() {
  useLayoutEffect(() => {
    const viewport = window.visualViewport;
    const shell = document.querySelector<HTMLElement>(".assistant-shell");
    if (!viewport || !shell) return;
    const resize = () => {
      shell.style.setProperty("--assistant-height", viewport.height + "px");
      shell.style.setProperty("--assistant-top", viewport.offsetTop + "px");
      shell.toggleAttribute("data-keyboard", window.innerHeight - viewport.height > 100 && viewport.scale === 1);
    };
    resize();
    viewport.addEventListener("resize", resize);
    viewport.addEventListener("scroll", resize);
    return () => {
      viewport.removeEventListener("resize", resize);
      viewport.removeEventListener("scroll", resize);
      shell.style.removeProperty("--assistant-height");
      shell.style.removeProperty("--assistant-top");
      shell.removeAttribute("data-keyboard");
    };
  }, []);
}

function Welcome({ store, fill }: { store: AccessibleStore; fill: (prompt: string) => void }) {
  const prompts = [
    { title: "本月收入怎么构成", icon: Euro, tone: "text-primary" },
    { title: "和上月同期比", icon: ChartNoAxesCombined, tone: "text-teal-700" },
    ...(store.company_settlement_enabled && store.is_active !== false
      ? [{ title: "哪些公司还没到账", icon: ReceiptText, tone: "text-amber-700" }] : []),
    ...(store.is_active !== false ? [{ title: "帮我补记昨天", icon: Clock3, tone: "text-violet-700" }] : []),
  ];
  return <div className="assistant-welcome mx-auto my-auto grid w-full max-w-xl justify-items-center gap-3 py-3 text-center sm:gap-4">
    <div className="grid size-12 place-items-center rounded-2xl bg-accent text-primary ring-4 ring-primary/5 sm:size-14"><Sparkles aria-hidden className="size-6 sm:size-7" /></div>
    <div className="grid gap-2">
      <h2 className="text-xl font-semibold tracking-tight sm:text-2xl">今天想核对什么？</h2>
      <p className="text-sm text-muted-foreground">可以查账、分析收入，也可以聊聊其他问题。</p>
    </div>
    <div className="mt-1 grid w-full min-w-0 grid-cols-2 gap-2 text-[13px] sm:gap-3 sm:text-sm">
      {prompts.map(({ title, icon: Icon, tone }) => <button key={title} type="button"
        className="flex min-w-0 items-center gap-1 rounded-xl border bg-card px-1.5 py-3 text-left font-medium transition-colors hover:border-primary/40 hover:bg-accent/40 min-[360px]:gap-2 min-[360px]:px-3 sm:gap-3 sm:px-4 sm:py-4"
        onClick={() => fill(title)}>
        <Icon aria-hidden size={17} className={"shrink-0 " + tone} />{title}
      </button>)}
    </div>
    <p className="mt-1 text-left text-xs leading-relaxed text-muted-foreground">
      <LockKeyhole aria-hidden className="mr-1 inline size-3.5 align-[-2px]" />
      发送后，提问、相关聊天记录、已确认记忆和必要的门店数据会发给 DeepSeek。请勿输入密码或密钥。
    </p>
  </div>;
}

function requestId() {
  return crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)),
    value => value.toString(16).padStart(2, "0")).join("");
}

function Chat({ store, userId, thread, session, position }: WorkspaceProps & {
  thread: Thread; session: ReturnType<typeof useAssistantThread>; position: Position | null;
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const source = assistantSource(location.state, store.id, userId);
  const [range, setRange] = useState<DateRange | null>(session.contextReset ? null : position ? position.range : source?.range ?? null);
  const [text, setText] = useState("");
  const attempt = useRef<Question | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const lastLayout = useRef<{ height: number; first?: string; last?: string } | null>(null);
  const [away, setAway] = useState(false);
  const inspecting = useRef<AbortController | null>(null);
  const messages = thread.messages;
  const first = messages[0]?.id;
  const last = messages.at(-1);
  const disabled = Boolean(session.busy || session.syncError);
  const scope = currentSessionScope();

  useLayoutEffect(() => {
    const field = input.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = field.scrollHeight + "px";
  }, [text]);

  useLayoutEffect(() => {
    const element = transcript.current;
    if (!element) return;
    const previous = lastLayout.current;
    if (!previous) element.scrollTop = position?.top ?? (last ? element.scrollHeight : 0);
    else if (previous.first && first !== previous.first && previous.last === last?.id) {
      element.scrollTop += element.scrollHeight - previous.height;
    } else if (!away) {
      // Start a long answer at its conclusion, leaving the evidence and actions below it.
      const answer = element.querySelector<HTMLElement>("article:last-child");
      element.scrollTop = answer && last?.role === "assistant" && last.status !== "running"
        ? Math.max(0, answer.offsetTop - 16) : element.scrollHeight;
    }
    lastLayout.current = { height: element.scrollHeight, first, last: last?.id };
  }, [first, last?.id, last?.status, last?.progress.length]);

  useLayoutEffect(() => {
    const sent = attempt.current;
    if (!sent || !messages.some(m => m.request_id === sent.request_id && m.role === "user")) return;
    setText(value => value.trim() === sent.text ? "" : value);
    setRange(null);
    attempt.current = null;
  }, [messages]);

  useLayoutEffect(() => () => inspecting.current?.abort(), []);

  const open: OpenEvidence = async item => {
    inspecting.current?.abort();
    const controller = new AbortController();
    inspecting.current = controller;
    try {
      const { to, issue } = await resolveTarget(item, store, AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]));
      if (controller.signal.aborted || scope !== currentSessionScope()) return;
      if (!to) return issue;
      const assistantPosition: Position = {
        storeId: store.id, userId, top: transcript.current?.scrollTop ?? 0, count: messages.length, range,
      };
      await navigate("/assistant", { replace: true, state: { ...location.state, assistantPosition } });
      if (!controller.signal.aborted && scope === currentSessionScope()) {
        const { kind, date, month, record_id, identity } = item;
        const evidence = { kind, date, month, record_id, identity };
        await navigate(to, { state: { assistantEvidence: { storeId: store.id, scope, evidence } } });
      }
    } catch (cause) {
      if (!controller.signal.aborted) return friendlyApiError(cause, "无法核对原记录，请稍后重试。");
    }
  };

  function fill(prompt: string) {
    setText(prompt);
    input.current?.focus();
  }

  function submit() {
    if (!text.trim() || disabled || !thread.available || session.running) return;
    const draft = text.trim();
    if (!attempt.current || attempt.current.text !== draft || attempt.current.range !== range) {
      attempt.current = { request_id: requestId(), text: draft, range };
    }
    if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight;
    setAway(false);
    void session.send(attempt.current);
  }

  const previousPage = source?.origin === "analysis" ? "经营分析" : "首页";
  const waiting = thread.active_request || session.sendingId;
  return <section className="assistant-page" aria-label="门店 AI 助手">
    <header className="flex min-w-0 items-center gap-1 border-b px-1 py-2 sm:gap-3 sm:px-4 sm:py-3">
      <Button size="icon" variant="ghost" aria-label={"返回" + previousPage} title={"返回" + previousPage}
        className="w-auto px-2 text-muted-foreground" onClick={() => source ? navigate(-1) : navigate("/")}>
        <ArrowLeft aria-hidden /><span className="hidden md:inline">{previousPage}</span>
      </Button>
      <div className="min-w-0 flex-1">
        <h1 className="text-lg font-semibold leading-tight sm:text-xl">AI 助手</h1>
        <p className="mt-0.5 truncate text-xs text-muted-foreground" title={store.name}>
          {store.is_active === false && "已归档 · "}{store.name}
        </p>
      </div>
      {away && !!messages.length && <Button size="sm" variant="ghost" title="最新消息" aria-label="最新消息"
        className="min-w-11 shrink-0 px-2 text-primary"
        onClick={() => { if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight; }}>
        <ArrowDown aria-hidden /><span className="hidden sm:inline">最新消息</span>
      </Button>}
      <ConversationTools storeName={store.name} thread={thread} disabled={disabled} error={session.syncError || session.error}
        clear={session.clear} forget={session.forget} />
    </header>
    <div className="relative min-h-0 min-w-0">
      <div className="assistant-log" role="log" aria-label="聊天记录" aria-live="polite" ref={transcript}
        onScroll={event => {
          const node = event.currentTarget;
          setAway(node.scrollHeight - node.scrollTop - node.clientHeight > 100);
        }}>
        <div className="assistant-column flex min-h-full flex-col gap-6 py-4 sm:gap-7 sm:py-6">
          {thread.has_more && <Button size="sm" variant="outline" className="mx-auto text-muted-foreground"
            disabled={disabled || session.loadingMore} onClick={() => void session.loadMore()}>
            {session.loadingMore ? "正在加载…" : "加载更早的消息"}
          </Button>}
          {!thread.available && <p role="status" className="rounded-xl bg-muted px-4 py-3 text-sm text-muted-foreground">
            AI 助手暂不可用。你仍可以使用记账、营业记录和经营分析。
          </p>}
          {!messages.length && thread.available && <Welcome store={store} fill={fill} />}
          {messages.map((message, i) => {
            const prior = messages[i - 1];
            return <ConversationMessage key={message.id} message={message} store={store} open={open}
              busy={session.busy} update={session.updateCard} disabled={disabled}
              askAgain={thread.available && prior?.role === "user" ? () => {
                setRange(prior.range ?? null);
                fill(prior.text);
              } : undefined} />;
          })}
        </div>
      </div>
    </div>
    <footer className="assistant-column grid gap-2 pt-1 pb-2 sm:pb-3">
      {session.syncError && <div role="alert" className="flex items-center justify-between gap-1 text-sm text-destructive">
        <p>{session.syncError}</p><Button size="sm" variant="outline" className="shrink-0" onClick={() => void session.refresh()}>重新同步</Button>
      </div>}
      {session.error && <div role="alert" className="flex items-center justify-between gap-1 rounded-lg bg-amber-50 pl-3 text-sm text-amber-900">
        <p>{session.error}</p><Button variant="ghost" size="icon" aria-label="关闭提示" onClick={session.dismiss}><X /></Button>
      </div>}
      <form className="grid min-w-0 gap-1 rounded-2xl border border-input bg-card p-2 shadow-[0_2px_12px_rgb(15_55_100_/_6%)] focus-within:border-primary/70 focus-within:ring-2 focus-within:ring-primary/10"
        onSubmit={event => { event.preventDefault(); submit(); }}>
        {range && <div className="flex flex-wrap items-center gap-x-2">
          <button type="button" aria-label="移除日期范围" title="移除日期范围"
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg bg-accent px-2 py-1 text-xs font-medium text-accent-foreground" onClick={() => setRange(null)}>
            <CalendarDays size={14} aria-hidden />{range.start} 至 {range.end}<X size={14} aria-hidden />
          </button>
          <small className="hidden text-xs text-muted-foreground sm:block">以提问中指定的日期为准</small>
        </div>}
        <div className="flex min-w-0 items-end gap-2">
          <textarea aria-label="提问" ref={input} rows={1} maxLength={4000} value={text} disabled={!thread.available}
            placeholder={range ? "输入问题，也可以指定其他日期" : "输入你的问题…"}
            className="max-h-[min(7.5rem,24dvh)] flex-1 resize-none border-0 px-2 py-2.5 leading-6 focus-visible:outline-none"
            onChange={event => setText(event.target.value)}
            onKeyDown={event => {
              if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing
                || event.nativeEvent.keyCode === 229 || window.matchMedia?.("(pointer: coarse)").matches) return;
              event.preventDefault();
              submit();
            }} />
          {waiting ? <Button key="stop" aria-label="停止" type="button" size="icon" title="停止回答"
            disabled={disabled || !thread.active_request} onClick={() => { if (thread.active_request) void session.stop(thread.active_request); }}>
            {thread.active_request ? <Square aria-hidden className="fill-current" /> : <LoaderCircle aria-hidden className="animate-spin" />}
          </Button> : <Button key="send" type="submit" aria-label="发送" title="发送" size="icon" disabled={disabled || !text.trim() || !thread.available}>
            <ArrowUp aria-hidden />
          </Button>}
        </div>
      </form>
      <p className="assistant-caption text-center text-xs text-muted-foreground">
        {session.running ? "正在回答，可以先写下一个问题。" : "AI 回复仅供参考，每笔操作需单独确认。"}
      </p>
    </footer>
  </section>;
}

function Conversation({ store, userId }: WorkspaceProps) {
  const { state } = useLocation();
  const position = state?.assistantPosition as Position | undefined;
  const restore = position && position.storeId === store.id && position.userId === userId
    && Number.isSafeInteger(position.count) && position.count % 2 === 0 ? position : null;
  const session = useAssistantThread(store.id, restore?.count);
  const thread = session.thread;
  if (!thread) return <section className="grid gap-3 p-4">
    <h1 className="text-xl font-semibold">AI 助手</h1>
    {session.syncError ? <div role="alert">
      <p>{session.syncError}</p><Button className="mt-3" variant="outline" onClick={() => void session.refresh()}>重新同步</Button>
    </div> : <p role="status">正在载入对话…</p>}
  </section>;
  return <Chat key={thread.epoch} userId={userId} store={store} thread={thread} session={session}
    position={session.contextReset ? null : restore} />;
}

export function AssistantPage() {
  const { user, isLoggingOut } = useAuth();
  const { selected, isLoading } = useStore();
  useMobileViewport();
  if (!user || user.role !== "admin" || isLoggingOut) return null;
  if (!selected) return <p className="p-4" role="status">{isLoading ? "正在加载门店…" : "请先选择门店。"}</p>;
  const key = [currentSessionScope(), user.id, selected.id, selected.is_active,
    selected.company_settlement_enabled, selected.wash_count_enabled].join(":");
  return <Conversation key={key} store={selected} userId={user.id} />;
}
