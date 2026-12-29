import { isMatch } from "date-fns";
import { ArrowLeft, Sparkles } from "lucide-react";
import { useLayoutEffect, useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import type { components } from "@/api/generated";
import type { Evidence } from "@/assistant/types";
import { useAuth } from "@/auth/AuthProvider";
import { currentSessionScope } from "@/auth/sessionScope";
import type { DateRange } from "@/lib/business-record-ranges";

interface Source {
  storeId: number;
  userId: number;
  origin: "home" | "analysis";
  range: DateRange;
}

export function validDay(value: unknown): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) && isMatch(value, "yyyy-MM-dd");
}

type EvidenceTarget = Pick<Evidence, "kind" | "date" | "month" | "record_id" | "identity">;

// Check again on the destination page because a record can be replaced during navigation.
export function matchesInvoiceEvidence(item: EvidenceTarget | null, record: components["schemas"]["SettlementRecordResponse"]) {
  return item?.kind === "settlement" && item.record_id === record.id && item.month === record.opening_month
    && Boolean(item.identity) && item.identity === record.identity;
}

export function assistantSource(state: unknown, storeId: number, userId: number): Source | null {
  const source = (state as { assistantSource?: Source } | null)?.assistantSource;
  if (!source || source.storeId !== storeId || source.userId !== userId
    || !(source.origin === "home" || source.origin === "analysis")) return null;
  const { range } = source;
  if (!validDay(range?.start) || !validDay(range?.end) || range.start > range.end) return null;
  return source;
}

// Keep the preceding browser entry, including any deeper return to a paginated record list.
export function AskAssistant({ storeId, origin, range, monthly }: Omit<Source, "userId"> & { monthly?: boolean }) {
  const { user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const opening = useRef(false);
  if (user?.role !== "admin") return null;
  async function open() {
    if (opening.current || !user) return;
    opening.current = true;
    const authScope = currentSessionScope();
    const source: Source = { userId: user.id, storeId, origin, range: { start: range.start, end: range.end } };
    await navigate(location.pathname + location.search, { replace: true, state: {
      ...location.state, assistantReturn: { storeId, userId: user.id, monthly, scrollY: window.scrollY },
    } });
    if (authScope === currentSessionScope()) await navigate("/assistant", { state: { assistantSource: source } });
    opening.current = false;
  }
  return <button type="button" onClick={() => void open()}
    className="inline-flex min-h-10 shrink-0 items-center justify-center gap-1.5 rounded-lg bg-accent px-3 py-2 text-sm font-semibold text-primary hover:bg-primary/15 focus-visible:outline-2 focus-visible:outline-ring">
    <Sparkles aria-hidden size={16} />问 AI
  </button>;
}

export function useAssistantReturn(storeId: number) {
  const { user } = useAuth();
  const { state } = useLocation();
  const returnState = useRef(state?.assistantReturn).current;
  const valid = returnState && returnState.storeId === storeId && returnState.userId === user?.id;
  const scrollY = valid && Number.isFinite(returnState.scrollY) ? Number(returnState.scrollY) : 0;
  useLayoutEffect(() => {
    if (!scrollY) return;
    const restore = () => {
      if (document.scrollingElement) document.scrollingElement.scrollTop = scrollY;
    };
    restore();
    // Charts and reminder cards can substantially change the page height after mount.
    if (typeof ResizeObserver === "undefined" || window.scrollY >= scrollY) return;
    const observer = new ResizeObserver(() => {
      restore();
      if (window.scrollY >= scrollY) observer.disconnect();
    });
    const stop = () => observer.disconnect();
    observer.observe(document.body);
    window.addEventListener("wheel", stop);
    window.addEventListener("touchstart", stop);
    return () => {
      stop();
      window.removeEventListener("wheel", stop);
      window.removeEventListener("touchstart", stop);
    };
  }, [scrollY]);
  return { monthly: Boolean(valid && returnState.monthly === true), scrollY };
}

export function useAssistantEvidence(storeId: number | undefined) {
  const { state } = useLocation();
  const target = state?.assistantEvidence;
  return target && storeId === target.storeId && target.scope === currentSessionScope()
    ? target.evidence as EvidenceTarget : null;
}

export function BackToAssistant() {
  const navigate = useNavigate();
  return <button className="inline-flex w-fit items-center gap-1 text-sm font-medium text-primary hover:underline"
    type="button" onClick={() => navigate(-1)}><ArrowLeft size={15} aria-hidden />返回 AI 助手</button>;
}
