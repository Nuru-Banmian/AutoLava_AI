import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronLeft, ChevronRight, Ellipsis, MoreHorizontal } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { z } from "zod";

import { api, ApiError, friendlyApiError } from "@/api/client";
import type { components } from "@/api/generated";
import { assertSessionScope, currentSessionScope } from "@/auth/sessionScope";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { BackToAssistant, useAssistantEvidence } from "@/navigation/assistant";
import { useStore } from "@/stores/StoreProvider";

import "./CompanySettlementPage.css";

type SettlementWorkspace = components["schemas"]["SettlementWorkspaceResponse"];
type SettlementCompany = components["schemas"]["CompanyResponse"];
type SettlementRecord = components["schemas"]["SettlementRecordResponse"];
type SettlementMonth = components["schemas"]["SettlementMonthResponse"];

export function monthInTimezone(timezone: string, now = new Date()) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
  }).formatToParts(now);
  const value = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${value.year}-${value.month}`;
}

function shiftMonth(value: string, offset: number) {
  const [year, month] = value.split("-").map(Number);
  const shifted = new Date(Date.UTC(year, month - 1 + offset, 1));
  return `${shifted.getUTCFullYear()}-${String(shifted.getUTCMonth() + 1).padStart(2, "0")}`;
}

function euro(value: number) {
  return new Intl.NumberFormat("zh-CN", {
    style: "currency",
    currency: "EUR",
    maximumFractionDigits: 0,
  }).format(value);
}

const MAX_SETTLEMENT_AMOUNT = 9_999_999_999;
const recordGridColumns = "@xl:grid-cols-[minmax(0,1fr)_8rem_6rem_10rem]";

function validAmount(value: string) {
  const amount = Number(value);
  return (
    /^\d+$/.test(value) &&
    Number.isSafeInteger(amount) &&
    amount > 0 &&
    amount <= MAX_SETTLEMENT_AMOUNT
  );
}

interface CompanyMutation {
  storeId: number;
  scopeId: number;
  authScope: number;
  draftVersion: number;
  path: string;
  method: string;
  body?: string;
  retry: () => void;
}

interface RecordTarget {
  storeId: number;
  month: string;
  scopeId: number;
  authScope: number;
  operationId: number;
  recordId: number;
  revision: number;
}

interface RecordEditVariables extends RecordTarget {
  draftVersion: number;
  companyId: number;
  amount: number;
}

type RecordTransitionKind = "confirm" | "revoke";

type RecordAction =
  | { kind: "edit" | "delete"; record: SettlementRecord }
  | { kind: RecordTransitionKind; record: SettlementRecord }
  | null;

interface RecordTransition extends RecordTarget {
  kind: RecordTransitionKind;
}

const recordTransitionConfig = {
  confirm: {
    path: "confirm",
    targetStatus: "confirmed",
    successMessage: "开票记录已确认到账",
    errorMessage: "到账确认失败，请重试",
    dialogTitle: "确认整笔到账？",
    actionLabel: "确认到账",
    variant: "default",
    description: (record: SettlementRecord) =>
      `${record.company_name} 的 ${euro(record.amount)} 将全部计入 ${record.opening_month} 的月度总收入，不记录单独到账日期。`,
  },
  revoke: {
    path: "revoke-confirmation",
    targetStatus: "pending",
    successMessage: "已撤销开票记录到账确认",
    errorMessage: "撤销到账确认失败，请重试",
    dialogTitle: "撤销到账确认？",
    actionLabel: "确认撤销到账确认",
    variant: "outline",
    description: (record: SettlementRecord) =>
      `${record.company_name} 的 ${euro(record.amount)} 将从 ${record.opening_month} 的月度总收入中扣除，并恢复为可修改、可删除的待到账记录。`,
  },
} as const;

const conflictRecordSchema: z.ZodType<SettlementRecord> = z.object({
  id: z.number().int().positive(),
  company_id: z.number().int().positive(),
  company_name: z.string(),
  opening_month: z.string().regex(/^\d{4}-(0[1-9]|1[0-2])$/),
  amount: z.number().int().positive().max(MAX_SETTLEMENT_AMOUNT),
  status: z.enum(["pending", "confirmed"]),
  revision: z.number().int().positive(),
  created_at: z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/),
});

function canonicalConflictRecord(error: unknown): SettlementRecord | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const response = z.object({
    detail: z.object({
      code: z.enum(["settlement_record_revision_conflict", "settlement_record_state_conflict"]),
      message: z.string(),
      current_record: conflictRecordSchema.nullable(),
    }),
  }).safeParse(error.responseBody);
  return response.success ? response.data.detail.current_record : null;
}

function conflictForRecord(
  error: unknown,
  target: RecordTarget,
): SettlementRecord | null | undefined {
  if (!(error instanceof ApiError) || error.status !== 409) return undefined;
  const current = canonicalConflictRecord(error);
  return current?.id === target.recordId &&
    current.opening_month === target.month &&
    current.revision > target.revision
    ? current
    : null;
}

function RecordActionsMenu({
  record,
  disabled,
  onEdit,
  onDelete,
  onRevoke,
}: {
  record: SettlementRecord;
  disabled: boolean;
  onEdit: () => void;
  onDelete: () => void;
  onRevoke: () => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    const closeFromOutside = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", closeFromOutside);
    return () => document.removeEventListener("pointerdown", closeFromOutside);
  }, [open]);

  const closeAndFocusTrigger = () => {
    setOpen(false);
    triggerRef.current?.focus();
  };
  const openFromKeyboard = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!["Enter", " ", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    setOpen(true);
  };
  const navigateMenu = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(
      menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [],
    );
    const currentIndex = items.indexOf(document.activeElement as HTMLElement);
    let nextIndex: number | null = null;
    if (event.key === "ArrowDown") nextIndex = (currentIndex + 1) % items.length;
    if (event.key === "ArrowUp") nextIndex = (currentIndex - 1 + items.length) % items.length;
    if (event.key === "Home") nextIndex = 0;
    if (event.key === "End") nextIndex = items.length - 1;
    if (event.key === "Escape") {
      event.preventDefault();
      closeAndFocusTrigger();
      return;
    }
    if (nextIndex !== null) {
      event.preventDefault();
      items[nextIndex]?.focus();
    }
  };
  const runAction = (action: () => void) => {
    setOpen(false);
    action();
  };

  return (
    <div className="relative" ref={rootRef}>
      <Button
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={`${record.company_name}开票记录更多操作`}
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={openFromKeyboard}
        ref={triggerRef}
        size="icon"
        type="button"
        variant="outline"
      >
        <Ellipsis aria-hidden="true" />
      </Button>
      {open && (
        <div
          aria-label={`${record.company_name}开票记录操作`}
          className="absolute right-0 top-full z-20 mt-1 min-w-44 rounded-md border bg-popover p-1 text-popover-foreground shadow-md"
          onKeyDown={navigateMenu}
          ref={menuRef}
          role="menu"
        >
          {record.status === "pending" ? (
            <>
              <button
                aria-label={`编辑${record.company_name}开票记录`}
                className="flex w-full rounded-sm px-2 py-2 text-left text-sm outline-none hover:bg-accent focus:bg-accent"
                onClick={() => runAction(onEdit)}
                role="menuitem"
                type="button"
              >
                编辑
                <span className="sr-only">{record.company_name}开票记录</span>
              </button>
              <button
                aria-label={`删除${record.company_name}开票记录`}
                className="flex w-full rounded-sm px-2 py-2 text-left text-sm text-destructive outline-none hover:bg-destructive/10 focus:bg-destructive/10"
                onClick={() => runAction(onDelete)}
                role="menuitem"
                type="button"
              >
                删除
                <span className="sr-only">{record.company_name}开票记录</span>
              </button>
            </>
          ) : (
            <button
              aria-label={`撤销${record.company_name}开票记录到账确认`}
              className="flex w-full rounded-sm px-2 py-2 text-left text-sm outline-none hover:bg-accent focus:bg-accent"
              onClick={() => runAction(onRevoke)}
              role="menuitem"
              type="button"
            >
              撤销到账确认
              <span className="sr-only">{record.company_name}开票记录</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function CompanyActionMenu({
  company,
  archived,
  busy,
  onRename,
  onLifecycle,
  onDelete,
}: {
  company: SettlementCompany;
  archived: boolean;
  busy: boolean;
  onRename: () => void;
  onLifecycle: () => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    const closeWhenFocusLeaves = (event: FocusEvent) => {
      const target = event.target;
      if (
        target instanceof Node &&
        !menuRef.current?.contains(target) &&
        target !== triggerRef.current
      ) {
        setOpen(false);
      }
    };
    document.addEventListener("focusin", closeWhenFocusLeaves);
    return () => document.removeEventListener("focusin", closeWhenFocusLeaves);
  }, [open]);

  const closeAndRun = (action: () => void) => {
    setOpen(false);
    triggerRef.current?.focus();
    action();
  };
  const handleMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(
      menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ??
        [],
    );
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (event.key === "Tab") {
      setOpen(false);
      return;
    }
    let next = current;
    if (event.key === "ArrowDown") next = (current + 1) % items.length;
    else if (event.key === "ArrowUp") next = (current - 1 + items.length) % items.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = items.length - 1;
    else return;
    event.preventDefault();
    items[next]?.focus();
  };

  return (
    <div className="relative shrink-0">
      <Button
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={`${company.name}更多操作`}
        disabled={busy}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            setOpen(true);
          }
        }}
        ref={triggerRef}
        size="icon"
        type="button"
        variant="ghost"
      >
        <MoreHorizontal aria-hidden="true" />
      </Button>
      {open && (
        <div
          aria-label={`${company.name}操作`}
          className="absolute right-0 top-full z-20 mt-1 grid w-44 rounded-md border bg-popover p-1 text-popover-foreground shadow-md"
          onKeyDown={handleMenuKeyDown}
          ref={menuRef}
          role="menu"
        >
          <button
            aria-label={`重命名${company.name}`}
            className="rounded-sm px-2 py-2 text-left text-sm outline-none hover:bg-accent focus:bg-accent"
            onClick={() => closeAndRun(onRename)}
            role="menuitem"
            type="button"
          >
            重命名
          </button>
          <button
            aria-label={archived ? `恢复${company.name}` : `归档${company.name}`}
            className="rounded-sm px-2 py-2 text-left text-sm outline-none hover:bg-accent focus:bg-accent"
            onClick={() => closeAndRun(onLifecycle)}
            role="menuitem"
            type="button"
          >
            {archived ? "恢复" : "归档"}
          </button>
          <button
            aria-label={`永久删除${company.name}`}
            className="rounded-sm px-2 py-2 text-left text-sm text-destructive outline-none hover:bg-destructive/10 focus:bg-destructive/10"
            onClick={() => closeAndRun(onDelete)}
            role="menuitem"
            type="button"
          >
            永久删除
          </button>
        </div>
      )}
    </div>
  );
}

function CompanyList({
  companies,
  archived,
  busy,
  onRename,
  onLifecycle,
  onDelete,
}: {
  companies: SettlementCompany[];
  archived: boolean;
  busy: boolean;
  onRename: (company: SettlementCompany, name: string) => Promise<boolean>;
  onLifecycle: (company: SettlementCompany) => Promise<boolean>;
  onDelete: (company: SettlementCompany) => Promise<boolean>;
}) {
  const [editing, setEditing] = useState<number | null>(null);
  const [names, setNames] = useState<Record<number, string>>({});
  const draftVersion = useRef(0);
  const listRef = useRef<HTMLUListElement>(null);
  const runRemovingAction = async (
    company: SettlementCompany,
    action: (company: SettlementCompany) => Promise<boolean>,
  ) => {
    const companyIndex = companies.findIndex((candidate) => candidate.id === company.id);
    await action(company);
    requestAnimationFrame(() => {
      const triggers = Array.from(
        listRef.current?.querySelectorAll<HTMLButtonElement>('button[aria-haspopup="menu"]') ?? [],
      );
      const nextTrigger = triggers[Math.min(Math.max(companyIndex, 0), triggers.length - 1)];
      if (nextTrigger) nextTrigger.focus();
      else listRef.current?.closest<HTMLElement>('[role="region"]')?.focus();
    });
  };
  if (!companies.length)
    return (
      <p className="px-1 py-3 text-sm text-muted-foreground">
        {archived ? "暂无归档公司" : "暂无使用中的公司"}
      </p>
    );
  return (
    <ul className="divide-y" ref={listRef}>
      {companies.map((company) => (
        <li className="relative min-w-0 px-2 py-1" key={company.id}>
          {editing === company.id ? (
            <form
              className="flex min-w-0 flex-wrap gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                const submittedVersion = draftVersion.current;
                void onRename(company, names[company.id] ?? company.name).then((saved) => {
                  if (saved && draftVersion.current === submittedVersion) setEditing(null);
                });
              }}
            >
              <label className="min-w-0 flex-1">
                <span className="sr-only">重命名{company.name}</span>
                <Input
                  autoFocus
                  maxLength={120}
                  value={names[company.id] ?? company.name}
                  onChange={(event) => {
                    draftVersion.current += 1;
                    setNames((current) => ({ ...current, [company.id]: event.target.value }));
                  }}
                />
              </label>
              <Button disabled={busy} type="submit">
                保存名称
              </Button>
              <Button onClick={() => setEditing(null)} type="button" variant="outline">
                取消
              </Button>
            </form>
          ) : (
            <div className="flex min-w-0 items-center justify-between gap-2">
              <span className="min-w-0 break-words text-sm font-medium" title={company.name}>
                {company.name}
              </span>
              <CompanyActionMenu
                archived={archived}
                busy={busy}
                company={company}
                onDelete={() => {
                  if (window.confirm(`确定永久删除结算公司“${company.name}”吗？此操作无法撤销。`))
                    void runRemovingAction(company, onDelete);
                }}
                onLifecycle={() => {
                  void runRemovingAction(company, onLifecycle);
                }}
                onRename={() => {
                  draftVersion.current += 1;
                  setNames((current) => ({
                    ...current,
                    [company.id]: current[company.id] ?? company.name,
                  }));
                  setEditing(company.id);
                }}
              />
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

export function CompanySettlementPage() {
  const { selected, isLoading } = useStore();
  const fromAssistant = useAssistantEvidence(selected?.id);
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const [failedAction, setFailedAction] = useState<(() => void) | null>(null);
  const [params] = useSearchParams();
  const localMonth = selected ? monthInTimezone(selected.timezone) : "";
  const linkedMonth = params.get("month") ?? "";
  const initialMonth = params.get("store") === String(selected?.id)
    && /^\d{4}-(0[1-9]|1[0-2])$/.test(linkedMonth) && linkedMonth <= localMonth
    ? linkedMonth : localMonth;
  const [month, setMonth] = useState(initialMonth);
  const [companyId, setCompanyId] = useState("");
  const [amount, setAmount] = useState("");
  const [recordError, setRecordError] = useState("");
  const [recordMessage, setRecordMessage] = useState("");
  const [recordConflict, setRecordConflict] = useState<SettlementRecord | null | undefined>(
    undefined,
  );
  const [recordAction, setRecordAction] = useState<RecordAction>(null);
  const editingRecord = recordAction?.kind === "edit" ? recordAction.record : null;
  const recordToDelete = recordAction?.kind === "delete" ? recordAction.record : null;
  const recordTransition =
    recordAction?.kind === "confirm" || recordAction?.kind === "revoke" ? recordAction : null;
  const setEditingRecord = (record: SettlementRecord | null) =>
    setRecordAction(record ? { kind: "edit", record } : null);
  const setRecordToDelete = (record: SettlementRecord | null) =>
    setRecordAction(record ? { kind: "delete", record } : null);
  const setRecordTransition = (
    transition: { record: SettlementRecord; kind: RecordTransitionKind } | null,
  ) => setRecordAction(transition);
  const [editCompanyId, setEditCompanyId] = useState("");
  const [editAmount, setEditAmount] = useState("");
  const [companyManagementStoreId, setCompanyManagementStoreId] = useState<number | null>(null);
  const [companyTab, setCompanyTab] = useState<"active" | "archived">("active");
  const authScope = currentSessionScope();
  const scopeRef = useRef({ storeId: selected?.id, month, authScope, id: 0 });
  if (
    scopeRef.current.storeId !== selected?.id ||
    scopeRef.current.month !== month ||
    scopeRef.current.authScope !== authScope
  ) {
    scopeRef.current = { storeId: selected?.id, month, authScope, id: scopeRef.current.id + 1 };
  }
  const nameVersion = useRef(0);
  const recordDraftVersion = useRef(0);
  const editDraftVersion = useRef(0);
  const operationId = useRef(0);
  const isCurrent = (variables: { storeId: number; scopeId: number; authScope: number }) =>
    variables.authScope === currentSessionScope() &&
    variables.storeId === scopeRef.current.storeId &&
    variables.scopeId === scopeRef.current.id;
  const enabled = selected?.company_settlement_enabled === true && selected.is_active !== false;
  const companyManagementOpen = companyManagementStoreId === selected?.id;
  const currentMonth = localMonth;
  const workspace = useQuery({
    queryKey: ["settlements", authScope, selected?.id],
    queryFn: () => {
      assertSessionScope(authScope);
      return api<SettlementWorkspace>(`/settlements/${selected!.id}`);
    },
    retry: false,
    enabled: Boolean(selected && enabled),
  });
  const active = useQuery({
    queryKey: ["settlement-companies", authScope, selected?.id, "active"],
    queryFn: () => {
      assertSessionScope(authScope);
      return api<SettlementCompany[]>(`/settlements/${selected!.id}/companies`);
    },
    retry: false,
    enabled: Boolean(selected && enabled && workspace.data),
  });
  const archived = useQuery({
    queryKey: ["settlement-companies", authScope, selected?.id, "archived"],
    queryFn: () => {
      assertSessionScope(authScope);
      return api<SettlementCompany[]>(`/settlements/${selected!.id}/companies?archived=true`);
    },
    retry: false,
    enabled: Boolean(selected && enabled && workspace.data && companyManagementOpen),
  });
  const monthSummary = useQuery({
    queryKey: ["settlement-month", authScope, selected?.id, month],
    queryFn: () => {
      assertSessionScope(authScope);
      return api<SettlementMonth>(`/settlements/${selected!.id}/months/${month}`);
    },
    retry: false,
    enabled: Boolean(selected && enabled && workspace.data && month),
  });
  const linkedRecord = fromAssistant?.kind === "settlement" && fromAssistant.month === month
    ? fromAssistant.record_id : null;
  const linkedRow = useRef<HTMLLIElement>(null);
  const target = linkedRecord && monthSummary.isSuccess && monthSummary.isFetchedAfterMount
    ? monthSummary.data.records.find(record => record.id === linkedRecord && record.opening_month === month
      && (!fromAssistant?.identity || record.identity === fromAssistant.identity)) : null;
  useEffect(() => {
    if (target) linkedRow.current?.scrollIntoView({ block: "center" });
  }, [target?.id]);
  const refresh = async (storeId: number, scope: number) => {
    if (scope !== currentSessionScope()) return;
    await queryClient.invalidateQueries({ queryKey: ["settlement-companies", scope, storeId] });
  };
  const companyMutation = useMutation({
    mutationFn: ({ path, method, body, authScope: scope }: CompanyMutation) => {
      assertSessionScope(scope);
      return api<SettlementCompany | void>(path, { method, body });
    },
    onSuccess: async (_result, variables) => {
      if (
        isCurrent(variables) &&
        (variables.draftVersion < 0 || variables.draftVersion === nameVersion.current)
      ) {
        setMessage("");
        setFailedAction(null);
        if (variables.method === "POST" && variables.path.endsWith("/companies")) {
          nameVersion.current += 1;
          setName("");
        }
      }
      await refresh(variables.storeId, variables.authScope);
    },
    onError: (error, variables) => {
      if (
        !isCurrent(variables) ||
        (variables.draftVersion >= 0 && variables.draftVersion !== nameVersion.current)
      )
        return;
      setMessage(friendlyApiError(error, "操作失败，请重试"));
      setFailedAction(() => variables.retry);
    },
  });
  const refreshReminders = (variables: { storeId: number; authScope: number }) => {
    if (variables.authScope === currentSessionScope()) {
      return queryClient.invalidateQueries({ queryKey: ["dashboard", variables.storeId, "reminders"] });
    }
  };
  const recordMutation = useMutation({
    onSettled: (_data, _error, variables) => refreshReminders(variables),
    mutationFn: (variables: {
      storeId: number;
      month: string;
      scopeId: number;
      authScope: number;
      draftVersion: number;
      companyId: number;
      amount: number;
    }) => {
      assertSessionScope(variables.authScope);
      return api<SettlementRecord>(`/settlements/${variables.storeId}/records`, {
        method: "POST",
        body: JSON.stringify({
          company_id: variables.companyId,
          opening_month: variables.month,
          amount: variables.amount,
        } satisfies components["schemas"]["RecordCreate"]),
      });
    },
    onSuccess: async (_record, variables) => {
      if (isCurrent(variables) && variables.draftVersion === recordDraftVersion.current) {
        recordDraftVersion.current += 1;
        setAmount("");
        setRecordError("");
      }
      if (variables.authScope === currentSessionScope())
        await queryClient.invalidateQueries({
          queryKey: ["settlement-month", variables.authScope, variables.storeId, variables.month],
        });
    },
    onError: (error, variables) => {
      if (isCurrent(variables) && variables.draftVersion === recordDraftVersion.current)
        setRecordError(friendlyApiError(error, "开票记录保存失败，请重试"));
    },
  });
  const editRecordMutation = useMutation({
    onSettled: (_data, _error, variables) => refreshReminders(variables),
    mutationFn: (variables: RecordEditVariables) => {
      assertSessionScope(variables.authScope);
      return api<SettlementRecord>(
        `/settlements/${variables.storeId}/records/${variables.recordId}`,
        {
          method: "PATCH",
          body: JSON.stringify({
            company_id: variables.companyId,
            amount: variables.amount,
            revision: variables.revision,
          } satisfies components["schemas"]["RecordPatch"]),
        },
      );
    },
    onSuccess: async (_record, variables) => {
      if (
        isCurrent(variables) &&
        variables.operationId === operationId.current &&
        variables.draftVersion === editDraftVersion.current
      ) {
        operationId.current += 1;
        setEditingRecord(null);
        setRecordConflict(undefined);
        setRecordError("");
        setRecordMessage("开票记录已修改");
      }
      if (variables.authScope === currentSessionScope())
        await queryClient.invalidateQueries({
          queryKey: ["settlement-month", variables.authScope, variables.storeId, variables.month],
        });
    },
    onError: async (error, variables) => {
      if (
        isCurrent(variables) &&
        variables.operationId === operationId.current &&
        variables.draftVersion === editDraftVersion.current
      ) {
        setRecordConflict(conflictForRecord(error, variables));
        setRecordError(friendlyApiError(error, "开票记录修改失败，请重试"));
        setRecordMessage("");
      }
      if (variables.authScope === currentSessionScope())
        await queryClient.invalidateQueries({
          queryKey: ["settlement-month", variables.authScope, variables.storeId, variables.month],
        });
    },
  });
  const deleteRecordMutation = useMutation({
    onSettled: (_data, _error, variables) => refreshReminders(variables),
    mutationFn: (variables: RecordTarget) => {
      assertSessionScope(variables.authScope);
      return api<void>(`/settlements/${variables.storeId}/records/${variables.recordId}`, {
        method: "DELETE",
        body: JSON.stringify({ revision: variables.revision } satisfies components["schemas"]["RevisionBody"]),
      });
    },
    onSuccess: async (_result, variables) => {
      if (isCurrent(variables) && variables.operationId === operationId.current) {
        operationId.current += 1;
        setRecordToDelete(null);
        setRecordConflict(undefined);
        setRecordError("");
        setRecordMessage("开票记录已永久删除");
      }
      if (variables.authScope === currentSessionScope())
        await queryClient.invalidateQueries({
          queryKey: ["settlement-month", variables.authScope, variables.storeId, variables.month],
        });
    },
    onError: async (error, variables) => {
      if (isCurrent(variables) && variables.operationId === operationId.current) {
        setRecordConflict(conflictForRecord(error, variables));
        setRecordError(friendlyApiError(error, "开票记录删除失败，请重试"));
        setRecordMessage("");
      }
      if (variables.authScope === currentSessionScope())
        await queryClient.invalidateQueries({
          queryKey: ["settlement-month", variables.authScope, variables.storeId, variables.month],
        });
    },
  });
  const transitionRecordMutation = useMutation({
    onSettled: (_data, _error, variables) => refreshReminders(variables),
    mutationFn: (variables: RecordTransition) => {
      assertSessionScope(variables.authScope);
      const config = recordTransitionConfig[variables.kind];
      return api<SettlementRecord>(
        `/settlements/${variables.storeId}/records/${variables.recordId}/${config.path}`,
        { method: "POST", body: JSON.stringify({ revision: variables.revision } satisfies components["schemas"]["RevisionBody"]) },
      );
    },
    onSuccess: async (_record, variables) => {
      if (isCurrent(variables) && variables.operationId === operationId.current) {
        operationId.current += 1;
        setRecordTransition(null);
        setRecordConflict(undefined);
        setRecordError("");
        setRecordMessage(recordTransitionConfig[variables.kind].successMessage);
      }
      if (variables.authScope === currentSessionScope())
        await Promise.all([
          queryClient.invalidateQueries({
            queryKey: ["settlement-month", variables.authScope, variables.storeId, variables.month],
          }),
          queryClient.invalidateQueries({ queryKey: ["charts", variables.storeId] }),
        ]);
    },
    onError: async (error, variables) => {
      const config = recordTransitionConfig[variables.kind];
      const current = canonicalConflictRecord(error);
      const targetReached =
        current?.id === variables.recordId && current.status === config.targetStatus;
      if (isCurrent(variables) && variables.operationId === operationId.current) {
        setRecordConflict(conflictForRecord(error, variables));
        setRecordError(friendlyApiError(error, config.errorMessage));
        setRecordMessage("");
      }
      if (variables.authScope === currentSessionScope())
        await Promise.all([
          queryClient.invalidateQueries({
            queryKey: ["settlement-month", variables.authScope, variables.storeId, variables.month],
          }),
          ...(targetReached
            ? [queryClient.invalidateQueries({ queryKey: ["charts", variables.storeId] })]
            : []),
        ]);
    },
  });
  useEffect(() => {
    nameVersion.current += 1;
    recordDraftVersion.current += 1;
    editDraftVersion.current += 1;
    operationId.current += 1;
    setName("");
    setMessage("");
    setFailedAction(null);
    setMonth(initialMonth);
    setCompanyId("");
    setAmount("");
    setRecordError("");
    setRecordMessage("");
    setRecordConflict(undefined);
    setEditingRecord(null);
    setEditCompanyId("");
    setEditAmount("");
    setRecordToDelete(null);
    setCompanyManagementStoreId(null);
    setCompanyTab("active");
    setRecordTransition(null);
    companyMutation.reset();
    recordMutation.reset();
    editRecordMutation.reset();
    deleteRecordMutation.reset();
    transitionRecordMutation.reset();
  }, [selected?.id, initialMonth]);

  const openRecordEditor = (record: SettlementRecord) => {
    operationId.current += 1;
    editDraftVersion.current += 1;
    setRecordToDelete(null);
    setRecordTransition(null);
    setEditingRecord(record);
    setEditCompanyId(String(record.company_id));
    setEditAmount(String(record.amount));
    setRecordError("");
    setRecordMessage("");
    setRecordConflict(undefined);
    editRecordMutation.reset();
  };

  const openRecordTransition = (record: SettlementRecord, kind: RecordTransitionKind) => {
    operationId.current += 1;
    setEditingRecord(null);
    setRecordToDelete(null);
    setRecordError("");
    setRecordMessage("");
    setRecordConflict(undefined);
    transitionRecordMutation.reset();
    setRecordTransition({ record, kind });
  };

  const submitRecordEdit = () => {
    if (
      !selected ||
      !editingRecord ||
      recordConflict !== undefined ||
      !validAmount(editAmount) ||
      !editCompanyId
    )
      return;
    editRecordMutation.mutate({
      storeId: selected.id,
      month: editingRecord.opening_month,
      scopeId: scopeRef.current.id,
      authScope,
      operationId: operationId.current,
      draftVersion: editDraftVersion.current,
      recordId: editingRecord.id,
      companyId: Number(editCompanyId),
      amount: Number(editAmount),
      revision: editingRecord.revision,
    });
  };

  const submitRecordDelete = () => {
    if (!selected || !recordToDelete || recordConflict !== undefined) return;
    deleteRecordMutation.mutate({
      storeId: selected.id,
      month: recordToDelete.opening_month,
      scopeId: scopeRef.current.id,
      authScope,
      operationId: operationId.current,
      recordId: recordToDelete.id,
      revision: recordToDelete.revision,
    });
  };
  const submitRecordTransition = () => {
    if (!selected || !recordTransition || recordConflict !== undefined) return;
    transitionRecordMutation.mutate({
      storeId: selected.id,
      month: recordTransition.record.opening_month,
      scopeId: scopeRef.current.id,
      authScope,
      operationId: operationId.current,
      recordId: recordTransition.record.id,
      revision: recordTransition.record.revision,
      kind: recordTransition.kind,
    });
  };
  const submitCreate = (
    storeId: number,
    submittedName: string,
    scopeId = scopeRef.current.id,
    draftVersion = nameVersion.current,
    scope = authScope,
  ) => {
    if (!isCurrent({ storeId, scopeId, authScope: scope }) || nameVersion.current !== draftVersion)
      return;
    const retry = () => submitCreate(storeId, submittedName, scopeId, draftVersion, scope);
    companyMutation.mutate({
      storeId,
      scopeId,
      authScope: scope,
      draftVersion,
      path: `/settlements/${storeId}/companies`,
      method: "POST",
      body: JSON.stringify({ name: submittedName } satisfies components["schemas"]["CompanyCreate"]),
      retry,
    });
  };
  const create = (event?: FormEvent) => {
    event?.preventDefault();
    if (!selected) return;
    submitCreate(selected.id, name);
  };
  const runCompanyAction = async (
    storeId: number,
    path: string,
    method: string,
    body?: components["schemas"]["CompanyPatch"],
  ) => {
    const scopeId = scopeRef.current.id;
    const scope = authScope;
    const retry = () => {
      if (isCurrent({ storeId, scopeId, authScope: scope }))
        void runCompanyAction(storeId, path, method, body);
    };
    try {
      await companyMutation.mutateAsync({
        storeId,
        scopeId,
        authScope: scope,
        draftVersion: -1,
        path,
        method,
        body: body ? JSON.stringify(body) : undefined,
        retry,
      });
      return isCurrent({ storeId, scopeId, authScope: scope });
    } catch {
      return false;
    }
  };

  const conflictReview = (allowedStatus: SettlementRecord["status"]) =>
    recordConflict !== undefined && (
      <div aria-label="冲突最新记录" className="grid gap-2 rounded-md border p-3" role="group">
        {recordConflict ? (
          <>
            <p>
              最新记录：{recordConflict.company_name}，{euro(recordConflict.amount)}，
              {recordConflict.status === "pending" ? "待到账" : "已确认"}，版本{" "}
              {recordConflict.revision}。
            </p>
            {recordConflict.status === allowedStatus ? (
              <Button
                onClick={() => {
                  if (!recordAction || !recordConflict) return;
                  setRecordAction({ ...recordAction, record: recordConflict });
                  setRecordConflict(undefined);
                  setRecordError("");
                }}
                type="button"
                variant="outline"
              >
                已核对最新记录，使用新版本
              </Button>
            ) : (
              <p>记录状态已改变，此操作不能继续。请关闭后重新选择。</p>
            )}
          </>
        ) : (
          <p>记录已删除或最新状态无法读取。请关闭并刷新列表。</p>
        )}
      </div>
    );

  const changeMonth = (next: string) => {
    recordDraftVersion.current += 1;
    operationId.current += 1;
    setMonth(next);
    setRecordError("");
    setRecordMessage("");
    setRecordConflict(undefined);
    setEditingRecord(null);
    setRecordToDelete(null);
    setRecordTransition(null);
  };

  if (isLoading) return <p role="status">正在加载门店…</p>;
  if (!selected) return <p role="alert">没有可访问的门店。</p>;
  if (!enabled) {
    return (
      <section className="space-y-3" aria-labelledby="settlement-title">
        <h1 id="settlement-title" className="text-2xl font-semibold">
          发票
        </h1>
        <p role="alert">{selected.is_active === false ? "该门店已归档，仅可查看历史数据和经营分析。" : "当前门店未启用发票功能。"}</p>
        <Link className="text-primary underline" to="/">
          返回首页
        </Link>
      </section>
    );
  }
  if (workspace.error)
    return (
      <div className="space-y-3" role="alert">
        <p>{friendlyApiError(workspace.error, "发票加载失败")}</p>
        <Button onClick={() => void workspace.refetch()} type="button" variant="outline">
          重新加载发票
        </Button>
      </div>
    );

  return (
    <section className="settlement-page @container grid min-w-0 gap-3" aria-labelledby="settlement-title">
      {fromAssistant && <BackToAssistant />}
      {linkedRecord && monthSummary.isSuccess && monthSummary.isFetchedAfterMount && !target
        ? <p role="alert">引用的开票记录已删除或变更，请返回助手重新查询。</p> : null}
      <header className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <div>
          <h1 id="settlement-title" className="text-xl font-semibold tracking-tight sm:text-2xl">
            发票
          </h1>
        </div>
        {workspace.data && (
          <div className="flex min-w-0 items-center gap-1 sm:gap-2" role="group" aria-label="月份导航">
            <span aria-hidden="true" className="hidden text-sm text-muted-foreground sm:block">开票月份</span>
            <Button
              aria-label="前一月"
              onClick={() => changeMonth(shiftMonth(month, -1))}
              size="icon"
              type="button"
              variant="outline"
            >
              <ChevronLeft aria-hidden="true" />
            </Button>
            <Input
              aria-label="开票月份"
              className="min-w-0 w-auto"
              max={currentMonth}
              onChange={(event) => changeMonth(event.target.value)}
              required
              type="month"
              value={month}
            />
            <Button
              aria-label="后一月"
              disabled={!month || month >= currentMonth}
              onClick={() => changeMonth(shiftMonth(month, 1))}
              size="icon"
              type="button"
              variant="outline"
            >
              <ChevronRight aria-hidden="true" />
            </Button>
          </div>
        )}
      </header>
      {workspace.data && (
        <>
          <section
            className="grid min-w-0 gap-2 rounded-xl border bg-card p-3 sm:px-4"
            aria-labelledby="monthly-summary-title"
          >
            <h2 className="text-base font-semibold" id="monthly-summary-title">
              月度汇总
            </h2>
            {monthSummary.isLoading ? (
              <p role="status">正在加载月份记录…</p>
            ) : monthSummary.error ? (
              <div role="alert">
                <p>{friendlyApiError(monthSummary.error, "月份记录加载失败")}</p>
                <Button onClick={() => void monthSummary.refetch()} type="button" variant="outline">
                  重试月份记录
                </Button>
              </div>
            ) : (
              monthSummary.data && (
                <dl className="grid grid-cols-2 gap-2 @xl:grid-cols-4 @xl:gap-3">
                  <div className="min-w-0 rounded-lg bg-muted/60 px-3 py-2">
                    <dt className="text-sm text-muted-foreground">日常营业额</dt>
                    <dd className="text-base font-semibold tabular-nums sm:text-lg">
                      {euro(monthSummary.data.daily_ledger_revenue)}
                    </dd>
                  </div>
                  <div className="min-w-0 rounded-lg bg-muted/60 px-3 py-2">
                    <dt className="text-sm text-muted-foreground">已确认公司结算</dt>
                    <dd className="text-base font-semibold tabular-nums sm:text-lg">
                      {euro(monthSummary.data.confirmed_settlement_income)}
                    </dd>
                  </div>
                  <div className="min-w-0 rounded-lg bg-muted/60 px-3 py-2">
                    <dt className="text-sm text-muted-foreground">待到账金额</dt>
                    <dd className="text-base font-semibold tabular-nums sm:text-lg">
                      {euro(monthSummary.data.pending_amount)}
                    </dd>
                  </div>
                  <div className="min-w-0 rounded-lg bg-muted/60 px-3 py-2">
                    <dt className="text-sm text-muted-foreground">月度总收入</dt>
                    <dd className="text-base font-semibold tabular-nums text-primary sm:text-lg">
                      {euro(monthSummary.data.monthly_total)}
                    </dd>
                  </div>
                </dl>
              )
            )}
          </section>
          <section
            className="grid min-w-0 gap-2 rounded-xl border bg-card p-3 sm:px-4"
            aria-labelledby="record-registration-title"
          >
            <h2 className="text-base font-semibold" id="record-registration-title">
              登记开票记录
            </h2>
            <form
              aria-labelledby="record-registration-title"
              className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] gap-2 @xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_auto] @xl:gap-3"
              onSubmit={(event) => {
                event.preventDefault();
                if (!selected || !month || !companyId || !validAmount(amount)) return;
                setRecordError("");
                recordMutation.mutate({
                  storeId: selected.id,
                  month,
                  scopeId: scopeRef.current.id,
                  authScope,
                  draftVersion: recordDraftVersion.current,
                  companyId: Number(companyId),
                  amount: Number(amount),
                });
              }}
            >
              <label className="col-span-full grid min-w-0 gap-1 text-sm font-medium @xl:col-span-1">
                结算公司
                <select
                  aria-label="结算公司"
                  className="h-11 min-w-0 w-full rounded-lg border border-input bg-card px-3 text-base"
                  onChange={(event) => {
                    recordDraftVersion.current += 1;
                    setCompanyId(event.target.value);
                    setRecordError("");
                  }}
                  required
                  value={companyId}
                >
                  <option value="">请选择结算公司</option>
                  {(active.data ?? []).map((company) => (
                    <option key={company.id} value={company.id}>
                      {company.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="grid min-w-0 gap-1 text-sm font-medium">
                金额（整数欧元）
                <Input
                  aria-label="金额（整数欧元）"
                  inputMode="numeric"
                  max={MAX_SETTLEMENT_AMOUNT}
                  min="1"
                  onChange={(event) => {
                    recordDraftVersion.current += 1;
                    setAmount(event.target.value);
                    setRecordError("");
                  }}
                  pattern="[0-9]+"
                  required
                  step="1"
                  type="number"
                  value={amount}
                />
              </label>
              <div className="flex items-end">
                <Button
                  className="px-3"
                  disabled={
                    recordMutation.isPending || !month || !companyId || !validAmount(amount)
                  }
                  type="submit"
                >
                  登记待到账记录
                </Button>
              </div>
            </form>
            {recordError && (
              <div role="alert">
                {recordError}
                <Button
                  className="ml-2"
                  disabled={recordMutation.isPending}
                  onClick={() => {
                    if (
                      recordMutation.isError &&
                      selected &&
                      month &&
                      companyId &&
                      validAmount(amount)
                    )
                      recordMutation.mutate({
                        storeId: selected.id,
                        month,
                        scopeId: scopeRef.current.id,
                        authScope,
                        draftVersion: recordDraftVersion.current,
                        companyId: Number(companyId),
                        amount: Number(amount),
                      });
                  }}
                  type="button"
                  variant="outline"
                >
                  重试保存
                </Button>
              </div>
            )}
          </section>
          <section
            className="grid min-w-0 gap-2 rounded-xl border bg-card p-3 sm:px-4"
            aria-labelledby="records-title"
          >
            <div className="flex flex-wrap items-baseline gap-x-3">
              <h2 className="text-base font-semibold" id="records-title">
                开票记录列表
              </h2>
              <p className="text-[13px] text-muted-foreground">到账确认不会记录单独日期。</p>
            </div>
            {monthSummary.isLoading ? (
              <p role="status">正在加载开票记录…</p>
            ) : monthSummary.error ? (
              <p role="alert">开票记录暂时无法显示。</p>
            ) : (
              monthSummary.data && (
                <>
                  {monthSummary.data.records.length ? (
                    <div>
                      <div
                        aria-hidden="true"
                        className={`hidden gap-3 rounded-md bg-muted/60 px-2 py-1.5 text-sm font-medium text-muted-foreground @xl:grid ${recordGridColumns}`}
                      >
                        <span>公司名称</span>
                        <span className="text-right">金额</span>
                        <span>状态</span>
                        <span className="text-right">操作</span>
                      </div>
                      <ul aria-label={`${month}开票记录`} className="divide-y">
                        {monthSummary.data.records.map((record) => {
                          const transitionKind: RecordTransitionKind =
                            record.status === "pending" ? "confirm" : "revoke";
                          const actionsDisabled =
                            transitionRecordMutation.isPending ||
                            editRecordMutation.isPending ||
                            deleteRecordMutation.isPending;
                          return (
                            <li
                              ref={record.id === target?.id ? linkedRow : undefined}
                              aria-current={record.id === target?.id ? "true" : undefined}
                              className={`grid min-w-0 grid-cols-[minmax(0,1fr)_auto_4.5rem_auto] items-center gap-x-1.5 py-2.5 text-sm aria-current:rounded-lg aria-current:bg-accent aria-current:ring-1 aria-current:ring-primary @xl:gap-x-3 @xl:py-1.5 @xl:px-2 @xl:hover:bg-muted/40 ${recordGridColumns}`}
                              key={record.id}
                            >
                              <div className="min-w-0">
                                <span
                                  className="block font-medium [overflow-wrap:anywhere]"
                                  title={record.company_name}
                                >
                                  {record.company_name}
                                </span>
                                {record.id === target?.id && <small className="text-primary">助手引用 · #{record.id}</small>}
                              </div>
                              <div className="min-w-0 whitespace-nowrap text-right">
                                <span className="font-medium tabular-nums">
                                  {euro(record.amount)}
                                </span>
                              </div>
                              <div className={record.status === "pending" ? "sr-only @xl:not-sr-only" : "justify-self-center @xl:justify-self-start"}>
                                <span
                                  className={`inline-flex rounded-full px-2 py-0.5 text-sm font-medium ring-1 ring-inset ${record.status === "pending" ? "bg-amber-50 text-amber-800 ring-amber-200" : "bg-emerald-50 text-emerald-800 ring-emerald-200"}`}
                                >
                                  {record.status === "pending" ? "待到账" : "已确认"}
                                </span>
                              </div>
                              <div className="contents @xl:flex @xl:justify-end @xl:gap-2">
                                {record.status === "pending" && (
                                  <Button
                                    className="whitespace-nowrap px-1 @xl:px-3"
                                    aria-label={`确认${record.company_name}开票记录到账`}
                                    disabled={actionsDisabled}
                                    onClick={() => openRecordTransition(record, transitionKind)}
                                    type="button"
                                  >
                                    确认到账
                                  </Button>
                                )}
                                <RecordActionsMenu
                                  disabled={actionsDisabled}
                                  onDelete={() => {
                                    operationId.current += 1;
                                    setEditingRecord(null);
                                    setRecordTransition(null);
                                    setRecordError("");
                                    setRecordMessage("");
                                    setRecordConflict(undefined);
                                    deleteRecordMutation.reset();
                                    setRecordToDelete(record);
                                  }}
                                  onEdit={() => openRecordEditor(record)}
                                  onRevoke={() => openRecordTransition(record, transitionKind)}
                                  record={record}
                                />
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  ) : (
                    <p>本月暂无开票记录。</p>
                  )}
                  {recordMessage && <p role="status">{recordMessage}</p>}
                </>
              )
            )}
          </section>
          <Dialog
            open={editingRecord !== null}
            onOpenChange={(open) => {
              if (!open && !editRecordMutation.isPending) {
                operationId.current += 1;
                setEditingRecord(null);
                setRecordConflict(undefined);
                setRecordError("");
                editRecordMutation.reset();
              }
            }}
          >
            <DialogContent aria-label="修改开票记录">
              <DialogHeader>
                <DialogTitle>修改开票记录</DialogTitle>
                <DialogDescription>
                  开票月份保持为 {editingRecord?.opening_month}；只能修改待到账记录。
                </DialogDescription>
              </DialogHeader>
              <label className="grid gap-1 text-sm font-medium">
                编辑结算公司
                <select
                  aria-label="编辑结算公司"
                  className="h-11 min-w-0 w-full rounded-lg border border-input bg-card px-3 text-base"
                  disabled={editRecordMutation.isPending}
                  onChange={(event) => {
                    editDraftVersion.current += 1;
                    setEditCompanyId(event.target.value);
                    setRecordError("");
                  }}
                  value={editCompanyId}
                >
                  {(active.data ?? []).map((company) => (
                    <option key={company.id} value={company.id}>
                      {company.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="grid gap-1 text-sm font-medium">
                编辑金额（整数欧元）
                <Input
                  aria-label="编辑金额（整数欧元）"
                  disabled={editRecordMutation.isPending}
                  inputMode="numeric"
                  max={MAX_SETTLEMENT_AMOUNT}
                  min="1"
                  onChange={(event) => {
                    editDraftVersion.current += 1;
                    setEditAmount(event.target.value);
                    setRecordError("");
                  }}
                  pattern="[0-9]+"
                  required
                  step="1"
                  type="number"
                  value={editAmount}
                />
              </label>
              {editingRecord && recordError && <div role="alert">{recordError}</div>}
              {editingRecord && conflictReview("pending")}
              <DialogFooter>
                <DialogClose asChild>
                  <Button disabled={editRecordMutation.isPending} type="button" variant="outline">
                    取消修改
                  </Button>
                </DialogClose>
                {editRecordMutation.isError && (
                  <Button
                    disabled={editRecordMutation.isPending || recordConflict !== undefined}
                    onClick={submitRecordEdit}
                    type="button"
                    variant="outline"
                  >
                    重试修改
                  </Button>
                )}
                <Button
                  disabled={
                    editRecordMutation.isPending ||
                    recordConflict !== undefined ||
                    !editCompanyId ||
                    !validAmount(editAmount)
                  }
                  onClick={submitRecordEdit}
                  type="button"
                >
                  保存开票记录修改
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
          <AlertDialog
            open={recordToDelete !== null}
            onOpenChange={(open) => {
              if (!open && !deleteRecordMutation.isPending) {
                operationId.current += 1;
                setRecordToDelete(null);
                setRecordConflict(undefined);
                setRecordError("");
                deleteRecordMutation.reset();
              }
            }}
          >
            <AlertDialogContent aria-label="永久删除开票记录？">
              <AlertDialogHeader>
                <AlertDialogTitle>永久删除开票记录？</AlertDialogTitle>
                <AlertDialogDescription>
                  将永久删除 {recordToDelete?.company_name} 的待到账开票记录，此操作无法撤销。
                </AlertDialogDescription>
              </AlertDialogHeader>
              {recordToDelete && recordError && <div role="alert">{recordError}</div>}
              {recordToDelete && conflictReview("pending")}
              <AlertDialogFooter>
                <AlertDialogCancel disabled={deleteRecordMutation.isPending}>
                  取消删除
                </AlertDialogCancel>
                <Button
                  aria-label="确认永久删除开票记录"
                  disabled={deleteRecordMutation.isPending || recordConflict !== undefined}
                  onClick={submitRecordDelete}
                  type="button"
                  variant="destructive"
                >
                  确认永久删除
                </Button>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
          <AlertDialog
            open={recordTransition !== null}
            onOpenChange={(open) => {
              if (!open && !transitionRecordMutation.isPending) {
                setRecordTransition(null);
                setRecordConflict(undefined);
                setRecordError("");
                transitionRecordMutation.reset();
              }
            }}
          >
            <AlertDialogContent
              aria-label={
                recordTransition
                  ? recordTransitionConfig[recordTransition.kind].dialogTitle
                  : undefined
              }
            >
              <AlertDialogHeader>
                <AlertDialogTitle>
                  {recordTransition && recordTransitionConfig[recordTransition.kind].dialogTitle}
                </AlertDialogTitle>
                <AlertDialogDescription>
                  {recordTransition &&
                    recordTransitionConfig[recordTransition.kind].description(
                      recordTransition.record,
                    )}
                </AlertDialogDescription>
              </AlertDialogHeader>
              {recordTransition && recordError && <div role="alert">{recordError}</div>}
              {recordTransition &&
                conflictReview(recordTransition.kind === "confirm" ? "pending" : "confirmed")}
              <AlertDialogFooter>
                <AlertDialogCancel disabled={transitionRecordMutation.isPending}>
                  取消
                </AlertDialogCancel>
                <Button
                  disabled={transitionRecordMutation.isPending || recordConflict !== undefined}
                  onClick={submitRecordTransition}
                  type="button"
                  variant={
                    recordTransition
                      ? recordTransitionConfig[recordTransition.kind].variant
                      : "default"
                  }
                >
                  {recordTransition && recordTransitionConfig[recordTransition.kind].actionLabel}
                </Button>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
          <section className="grid min-w-0 gap-2 rounded-xl border bg-card px-3 py-1.5 sm:px-4" aria-labelledby="company-management-title">
            <h2 id="company-management-title">
              <button
                aria-expanded={companyManagementOpen}
                className="group flex min-h-11 w-full min-w-0 items-center gap-3 py-1 text-left text-base font-semibold text-foreground transition-colors hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
                onClick={() =>
                  setCompanyManagementStoreId((storeId) =>
                    storeId === selected.id ? null : selected.id,
                  )
                }
                type="button"
              >
                <span className="min-w-0">结算公司管理</span>
                {companyManagementOpen && (
                  <span className="sr-only">
                    ，使用中 {active.data?.length ?? 0}，已归档 {archived.data?.length ?? 0}
                  </span>
                )}
                <span aria-hidden="true" className="h-px min-w-0 flex-1 bg-border" />
                <ChevronDown
                  aria-hidden="true"
                  className={`size-5 shrink-0 text-muted-foreground transition-transform duration-200 ${companyManagementOpen ? "rotate-180" : ""}`}
                />
              </button>
            </h2>
            {companyManagementOpen && (
              <Tabs
                className="min-w-0"
                onValueChange={(value) => setCompanyTab(value as "active" | "archived")}
                value={companyTab}
              >
                <TabsList aria-label="结算公司状态" className="grid h-auto w-full grid-cols-2">
                  <TabsTrigger className="min-w-0 px-2" value="active">
                    使用中（{active.data?.length ?? 0}）
                  </TabsTrigger>
                  <TabsTrigger className="min-w-0 px-2" value="archived">
                    已归档（{archived.data?.length ?? 0}）
                  </TabsTrigger>
                </TabsList>
                <TabsContent className="min-w-0" value="active">
                  <form className="mb-2 flex min-w-0 flex-wrap gap-2" onSubmit={create}>
                    <label className="min-w-0 flex-1">
                      <span className="sr-only">新结算公司名称</span>
                      <Input
                        maxLength={120}
                        placeholder="输入结算公司名称"
                        value={name}
                        onChange={(event) => {
                          nameVersion.current += 1;
                          setName(event.target.value);
                          setMessage("");
                          setFailedAction(null);
                        }}
                      />
                    </label>
                    <Button disabled={companyMutation.isPending} type="submit">
                      新增结算公司
                    </Button>
                  </form>
                  <div
                    aria-label={`使用中结算公司（${active.data?.length ?? 0}）`}
                    className="max-h-64 min-w-0 overflow-y-auto overscroll-contain pr-1"
                    role="region"
                    tabIndex={0}
                  >
                    {active.isLoading ? (
                      <p role="status">加载使用中的公司…</p>
                    ) : active.error ? (
                      <div role="alert">
                        <p>{friendlyApiError(active.error, "使用中的公司加载失败")}</p>
                        <Button
                          onClick={() => void active.refetch()}
                          type="button"
                          variant="outline"
                        >
                          重试使用中的公司
                        </Button>
                      </div>
                    ) : (
                      <CompanyList
                        key={`${selected.id}:active`}
                        companies={active.data ?? []}
                        archived={false}
                        busy={companyMutation.isPending}
                        onRename={(company, next) =>
                          runCompanyAction(
                            selected.id,
                            `/settlements/${selected.id}/companies/${company.id}`,
                            "PATCH",
                            { name: next },
                          )
                        }
                        onLifecycle={(company) =>
                          runCompanyAction(
                            selected.id,
                            `/settlements/${selected.id}/companies/${company.id}/archive`,
                            "POST",
                          )
                        }
                        onDelete={(company) =>
                          runCompanyAction(
                            selected.id,
                            `/settlements/${selected.id}/companies/${company.id}`,
                            "DELETE",
                          )
                        }
                      />
                    )}
                  </div>
                </TabsContent>
                <TabsContent className="min-w-0" value="archived">
                  <div
                    aria-label={`已归档结算公司（${archived.data?.length ?? 0}）`}
                    className="max-h-64 min-w-0 overflow-y-auto overscroll-contain pr-1"
                    role="region"
                    tabIndex={0}
                  >
                    {archived.isLoading ? (
                      <p role="status">加载已归档公司…</p>
                    ) : archived.error ? (
                      <div role="alert">
                        <p>{friendlyApiError(archived.error, "已归档公司加载失败")}</p>
                        <Button
                          onClick={() => void archived.refetch()}
                          type="button"
                          variant="outline"
                        >
                          重试已归档公司
                        </Button>
                      </div>
                    ) : (
                      <CompanyList
                        key={`${selected.id}:archived`}
                        companies={archived.data ?? []}
                        archived
                        busy={companyMutation.isPending}
                        onRename={(company, next) =>
                          runCompanyAction(
                            selected.id,
                            `/settlements/${selected.id}/companies/${company.id}`,
                            "PATCH",
                            { name: next },
                          )
                        }
                        onLifecycle={(company) =>
                          runCompanyAction(
                            selected.id,
                            `/settlements/${selected.id}/companies/${company.id}/restore`,
                            "POST",
                          )
                        }
                        onDelete={(company) =>
                          runCompanyAction(
                            selected.id,
                            `/settlements/${selected.id}/companies/${company.id}`,
                            "DELETE",
                          )
                        }
                      />
                    )}
                  </div>
                </TabsContent>
              </Tabs>
            )}
          </section>
          {message && (
            <div role="alert">
              {message}
              {failedAction && (
                <Button className="ml-2" onClick={failedAction} type="button" variant="outline">
                  重试操作
                </Button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
