import type { QueryClient } from "@tanstack/react-query";
import { api, ApiError } from "@/api/client";
import type { AccessibleStore, CategoryDescriptor, DatabaseResponse, LedgerStatus, RecordSnapshot } from "@/api/types";

export const categoryCatalogKey = (storeId: number, start: string, end = start) => ["categoryCatalog", storeId, start, end] as const;
export const incomeConfigKey = (storeId: number) => ["income-config", storeId, "current"] as const;
export const ledgerRecordKey = (storeId: number, date: string) => ["ledger", "record", storeId, date] as const;
export const ledgerMonthKey = (storeId: number, month: string) => ["ledgerMonth", storeId, month] as const;
export const recentKey = (storeId: number) => ["ledger", "recent", storeId, 7] as const;
export const dashboardKey = (storeId: number) => ["dashboard", storeId] as const;
export const chartsKey = (storeId: number, query: string) => ["charts", storeId, query] as const;
export const databaseKey = (storeId: number, query: string) => ["database", "records", storeId, query] as const;

const DATABASE_PAGE_SIZE = 200;

export async function loadLedgerRecord(storeId: number, date: string, signal?: AbortSignal): Promise<RecordSnapshot | null> {
  try {
    return await api<RecordSnapshot>(`/ledger/${storeId}/${date}`, { signal });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404 && error.detail !== "Store not found") return null;
    throw error;
  }
}

async function loadRecordPages(
  storeId: number,
  start: string,
  end: string,
  signal?: AbortSignal,
  status?: LedgerStatus | null,
): Promise<DatabaseResponse[]> {
  const pages: DatabaseResponse[] = [];
  let page = 1;
  let total = 0;

  do {
    const query = new URLSearchParams({ start, end, page: String(page), page_size: String(DATABASE_PAGE_SIZE) });
    if (status) query.set("status", status);
    const response = await api<DatabaseResponse>(`/database/${storeId}/records?${query}`, { signal });
    pages.push(response);
    total = response.total;
    page += 1;
  } while ((page - 1) * DATABASE_PAGE_SIZE < total);

  return pages;
}

function mergedCategories(pages: DatabaseResponse[]): CategoryDescriptor[] {
  const categories = new Map<number, CategoryDescriptor>();
  pages.forEach((response) => response.categories.forEach((category) => categories.set(category.id, category)));
  return [...categories.values()].sort((left, right) => left.sort_order - right.sort_order || left.id - right.id);
}

export async function loadBusinessRecords(
  storeId: number,
  start: string,
  end: string,
  signal?: AbortSignal,
  status?: LedgerStatus | null,
): Promise<DatabaseResponse> {
  const pages = await loadRecordPages(storeId, start, end, signal, status);
  return {
    ...pages[0],
    items: pages.flatMap((response) => response.items),
    categories: mergedCategories(pages),
    page: 1,
    page_size: DATABASE_PAGE_SIZE,
  };
}

export async function loadCategoryCatalog(storeId: number, start: string, end: string, signal?: AbortSignal): Promise<DatabaseResponse> {
  const pages = await loadRecordPages(storeId, start, end, signal);

  return {
    ...pages[0],
    categories: mergedCategories(pages),
  };
}

export function storeLocalToday(store: Pick<AccessibleStore, "timezone">, now = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: store.timezone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(now);
  const value = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${value.year}-${value.month}-${value.day}`;
}

export async function invalidateUserData(client: QueryClient, storeId: number) {
  await client.invalidateQueries({ predicate: ({ queryKey }) => {
    if (queryKey[0] === "ledger" || queryKey[0] === "database") return queryKey[2] === storeId;
    if (queryKey[0] === "ledgerMonth") return queryKey[1] === storeId;
    if (queryKey[0] === "charts" || queryKey[0] === "dashboard" || queryKey[0] === "categoryCatalog") return queryKey[1] === storeId;
    return false;
  } });
}

export function parseWholeAmount(value: string): { value: number } | { error: string } {
  if (!/^(0|[1-9]\d*)$/.test(value)) return { error: "金额必须是大于等于 0 的整数" };
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed)) return { error: "金额超出可保存范围" };
  return { value: parsed };
}

export function formatWholeEuro(value: number | null): string {
  if (value === null) return "—";
  const digits = new Intl.NumberFormat("de-DE", {
    maximumFractionDigits: 0,
    minimumFractionDigits: 0,
  }).format(value);
  return `€${digits}`;
}
