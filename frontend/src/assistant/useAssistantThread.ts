import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, friendlyApiError } from "@/api/client";
import { currentSessionScope } from "@/auth/sessionScope";
import { invalidateUserData } from "@/lib/user-api";
import type { Question, Thread, UpdateCard } from "./types";

const PAGE = 40;
const BATCH = 200;

function lostAccess(error: unknown) {
  return error instanceof ApiError && [401, 403, 404].includes(error.status);
}

async function readWindow(base: string, count: number, signal: AbortSignal) {
  const page = (size: number, before?: string) => {
    const params = new URLSearchParams({ limit: String(Math.min(BATCH, size)) });
    if (before) params.set("before", before);
    return api<Thread>(base + "?" + params, { signal });
  };
  const thread = await page(count);
  while (thread.has_more && thread.messages.length && thread.messages.length < count) {
    const older = await page(count - thread.messages.length, thread.messages[0].id);
    if (older.epoch !== thread.epoch) return page(PAGE);
    if (!older.messages.length) break;
    thread.messages = older.messages.concat(thread.messages);
    thread.has_more = older.has_more;
  }
  return thread;
}

// This state is private to one mounted account/store. No chat text goes into the shared query cache.
export function useAssistantThread(storeId: number, initialCount = PAGE) {
  const client = useQueryClient();
  const base = "/assistant/" + storeId;
  const scope = currentSessionScope();
  const live = useRef(false);
  const count = useRef(Math.max(PAGE, initialCount));
  const latest = useRef<Thread | null>(null);
  const reading = useRef<AbortController | null>(null);
  const writing = useRef<AbortController | null>(null);
  const sending = useRef<{ id: string; controller: AbortController } | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [contextReset, setContextReset] = useState(false);
  const [busy, setBusy] = useState("");
  const [sendingId, setSendingId] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const [syncError, setSyncError] = useState("");
  const [error, setError] = useState("");

  const accept = useCallback((next: Thread | null) => {
    const previous = latest.current;
    const reset = !next || (previous && previous.epoch !== next.epoch);
    const turn = sending.current;
    if (turn && (reset || next?.messages.some(item =>
      item.request_id === turn.id && item.role === "assistant" && item.status !== "running"))) {
      turn.controller.abort();
      sending.current = null;
      setSendingId("");
    }
    if (reset) {
      count.current = PAGE;
      setContextReset(true);
      setError("");
    }
    if (previous && next && !reset) {
      const completed = new Set(previous.messages.flatMap(m => m.cards.filter(c => c.status === "done").map(c => c.id)));
      if (next.messages.some(m => m.cards.some(c => c.status === "done" && c.kind !== "memory" && !completed.has(c.id)))) {
        void invalidateUserData(client, storeId);
        void client.invalidateQueries({ queryKey: ["settlement-month", scope, storeId] });
      }
    }
    latest.current = next;
    setThread(next);
    setSyncError("");
  }, [client, scope, storeId]);

  const refresh = useCallback(async (older = false) => {
    if (!live.current || scope !== currentSessionScope() || writing.current) return;
    if (reading.current && !older) return;
    reading.current?.abort();
    const controller = new AbortController();
    reading.current = controller;
    const size = count.current + (older ? PAGE : 0);
    if (older) setLoadingMore(true);
    try {
      const next = await readWindow(base, size, AbortSignal.any([controller.signal, AbortSignal.timeout(20_000)]));
      if (controller.signal.aborted || scope !== currentSessionScope()) return;
      count.current = size;
      accept(next);
    } catch (cause) {
      if (controller.signal.aborted || scope !== currentSessionScope()) return;
      if (lostAccess(cause)) accept(null);
      setSyncError(friendlyApiError(cause, "无法同步对话，请检查网络后重试。"));
    } finally {
      if (reading.current === controller) {
        reading.current = null;
        if (live.current) setLoadingMore(false);
      }
    }
  }, [accept, base, scope]);

  useEffect(() => {
    live.current = true;
    const resume = () => { if (document.visibilityState !== "hidden") void refresh(); };
    window.addEventListener("online", resume);
    window.addEventListener("focus", resume);
    document.addEventListener("visibilitychange", resume);
    void refresh();
    return () => {
      live.current = false;
      window.removeEventListener("online", resume);
      window.removeEventListener("focus", resume);
      document.removeEventListener("visibilitychange", resume);
      reading.current?.abort();
      reading.current = null;
      writing.current?.abort();
      sending.current?.controller.abort();
    };
  }, [refresh]);

  const running = Boolean(sendingId || thread?.active_request);
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") void refresh();
    }, running ? 1400 : 7500);
    return () => window.clearInterval(timer);
  }, [refresh, running]);

  function interruptRead() {
    reading.current?.abort();
    reading.current = null;
    setLoadingMore(false);
  }

  async function send(question: Question) {
    const original = latest.current;
    // Do not attach a stale UI event to a fresh epoch, even between accepting a poll and rendering it.
    if (!original?.available || original.epoch !== thread?.epoch || original.active_request || sending.current || writing.current
      || scope !== currentSessionScope() || syncError) return;
    interruptRead();
    const controller = new AbortController();
    sending.current = { id: question.request_id, controller };
    setSendingId(question.request_id);
    setError("");
    try {
      const response = await api<Thread>(base + "/messages", {
        method: "POST", body: JSON.stringify({ ...question, epoch: original.epoch }),
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(110_000)]),
      });
      if (controller.signal.aborted || scope !== currentSessionScope() || writing.current) return;
      interruptRead();
      // A long-running answer may arrive after a newer poll, a card decision, stop or clear.
      if (original === latest.current && count.current === PAGE && response.epoch === original.epoch) accept(response);
      else await refresh();
    } catch (cause) {
      if (controller.signal.aborted || scope !== currentSessionScope()) return;
      if (lostAccess(cause)) accept(null);
      setError(friendlyApiError(cause, "发送结果待核实。若问题仍在输入框中，可用原内容重试。"));
      interruptRead();
      await refresh();
    } finally {
      if (sending.current?.controller === controller) {
        sending.current = null;
        if (live.current) setSendingId("");
      }
    }
  }

  async function change(path: string, data: object = {}) {
    const original = latest.current;
    if (!original || original.epoch !== thread?.epoch || writing.current || scope !== currentSessionScope() || syncError) return;
    interruptRead();
    const controller = new AbortController();
    writing.current = controller;
    setBusy(path);
    setError("");
    let reread = false;
    try {
      const response = await api<Thread>(base + path, {
        method: "POST", body: JSON.stringify({ epoch: original.epoch, ...data }),
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(20_000)]),
      });
      if (controller.signal.aborted || scope !== currentSessionScope()) return;
      if (path === "/clear" || !response.has_more || count.current === PAGE) accept(response);
      else reread = true;
    } catch (cause) {
      if (controller.signal.aborted || scope !== currentSessionScope()) return;
      if (lostAccess(cause)) accept(null);
      setError(friendlyApiError(cause, "连接中断，请核对同步后的状态和回执。"));
      reread = true;
    } finally {
      writing.current = null;
      // Always look up an unknown outcome. Never replay a write on a transport failure.
      if (reread && !controller.signal.aborted) await refresh();
      if (live.current) setBusy("");
    }
  }

  const updateCard: UpdateCard = (card, command, fields) =>
    change("/cards/" + encodeURIComponent(card.id), { version: card.version, command, fields });
  return {
    thread, contextReset, running, sendingId, syncError, error, busy, loadingMore, updateCard, send,
    dismiss: () => setError(""),
    refresh: () => refresh(),
    loadMore: () => refresh(true),
    stop: (id: string) => change("/stop", { request_id: id }),
    clear: () => change("/clear"),
    forget: (id: string) => change("/memories/" + encodeURIComponent(id) + "/remove"),
  };
}
