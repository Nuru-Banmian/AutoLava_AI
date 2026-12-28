import { ArrowDown, ArrowUp } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, ApiError, friendlyApiError } from "@/api/client";
import type { components } from "@/api/generated";
import type { IncomeCategory, IncomeConfigResponse } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { invalidateUserData } from "@/lib/user-api";

const configKey = (storeId: number) => ["income-config", storeId, "current"] as const;
const categoriesKey = (storeId: number) => ["admin", "income-categories", storeId] as const;

type CategoryWithArchive = IncomeCategory;
type DraftItem = {
  key: string;
  category_id: number | null;
  name: string;
  include_in_total: boolean;
  is_active: boolean;
  sort_order: number;
};

let nextDraftKey = 0;

function configItems(config: IncomeConfigResponse): DraftItem[] {
  return [...config.items]
    .sort((left, right) => left.sort_order - right.sort_order)
    .map((item, sort_order) => ({
      key: `category-${item.id}`,
      category_id: item.id,
      name: item.name,
      include_in_total: item.include_in_total,
      is_active: item.is_active,
      sort_order,
    }));
}

function ErrorMessage({ error }: { error: unknown }) {
  if (!error) return null;
  return <p role="alert" className="text-sm leading-6 text-destructive [overflow-wrap:anywhere]">{friendlyApiError(error, "请求失败，请稍后重试")}</p>;
}

export interface IncomeItemsPanelProps {
  storeId: number;
  onDirtyChange(dirty: boolean): void;
}

interface OperationState {
  requestId: number;
  storeId: number;
  pending: boolean;
  error: unknown;
}

export function IncomeItemsPanel({ storeId, onDirtyChange }: IncomeItemsPanelProps) {
  const queryClient = useQueryClient();
  const mountedRef = useRef(false);
  const storeIdRef = useRef(storeId);
  const requestSequence = useRef(0);
  const [items, setItems] = useState<DraftItem[]>([]);
  const [draftStoreId, setDraftStoreId] = useState<number | null>(null);
  const [draftEnabled, setDraftEnabled] = useState(false);
  const [draftRevision, setDraftRevision] = useState<number | null>(null);
  const [conflictingConfig, setConflictingConfig] = useState<IncomeConfigResponse | null>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [newName, setNewName] = useState("");
  const [operation, setOperation] = useState<OperationState | null>(null);
  storeIdRef.current = storeId;
  const currentConfig = useQuery({
    queryKey: configKey(storeId),
    queryFn: () => api<IncomeConfigResponse>(`/income-config/${storeId}/current`),
  });
  const categories = useQuery({
    queryKey: categoriesKey(storeId),
    queryFn: () => api<CategoryWithArchive[]>(`/admin/income-categories?store_id=${storeId}`),
  });

  useEffect(() => {
    setItems([]);
    setDraftStoreId(null);
    setDraftEnabled(false);
    setDraftRevision(null);
    setConflictingConfig(null);
    setIsDirty(false);
    setNewName("");
    setOperation(null);
  }, [storeId]);

  useEffect(() => {
    if (currentConfig.data && currentConfig.data.store_id === storeId && !isDirty) {
      setItems(configItems(currentConfig.data));
      setDraftStoreId(currentConfig.data.store_id);
      setDraftEnabled(currentConfig.data.enabled);
      setDraftRevision(currentConfig.data.revision);
    }
  }, [currentConfig.data, isDirty, storeId]);

  useEffect(() => {
    onDirtyChange(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestSequence.current += 1;
      onDirtyChange(false);
    };
  }, [onDirtyChange]);

  async function refreshStore(storeId: number) {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: configKey(storeId), exact: true }),
      queryClient.invalidateQueries({ queryKey: categoriesKey(storeId), exact: true }),
      invalidateUserData(queryClient, storeId),
    ]);
    return queryClient.getQueryData<IncomeConfigResponse>(configKey(storeId));
  }

  function handleConflict(error: unknown) {
    if (!(error instanceof ApiError) || error.status !== 409) return;
    const detail = typeof error.responseBody === "object" && error.responseBody !== null && "detail" in error.responseBody ? error.responseBody.detail : null;
    if (typeof detail !== "object" || detail === null || !("code" in detail) || detail.code !== "income_config_revision_conflict") return;
    if ("current_config" in detail && typeof detail.current_config === "object" && detail.current_config !== null) {
      setConflictingConfig(detail.current_config as IncomeConfigResponse);
    }
  }

  function beginOperation(capturedStoreId: number) {
    const requestId = ++requestSequence.current;
    setOperation({ requestId, storeId: capturedStoreId, pending: true, error: null });
    return requestId;
  }

  function isCurrentRequest(requestId: number, capturedStoreId: number) {
    return mountedRef.current
      && requestSequence.current === requestId
      && storeIdRef.current === capturedStoreId;
  }

  function finishOperation(requestId: number, capturedStoreId: number, error: unknown = null) {
    if (!isCurrentRequest(requestId, capturedStoreId)) return;
    setOperation({ requestId, storeId: capturedStoreId, pending: false, error });
  }

  async function publishDraft() {
    const capturedStoreId = storeId;
    const capturedDraft = items;
    const capturedEnabled = draftEnabled;
    const requestId = beginOperation(capturedStoreId);
    try {
      const config = await api<IncomeConfigResponse>(`/admin/stores/${capturedStoreId}/income-config`, {
      method: "PUT",
      body: JSON.stringify({
        expected_revision: draftRevision,
        enabled: capturedEnabled,
        items: capturedDraft.map(({ category_id, name, include_in_total, is_active }, sort_order) => ({
          category_id,
          name: name.trim(),
          include_in_total,
          is_active,
          sort_order,
        })),
      } satisfies components["schemas"]["IncomeConfigPublishBody"]),
      });
      queryClient.setQueryData(configKey(config.store_id), config);
      await refreshStore(capturedStoreId);
      if (isCurrentRequest(requestId, capturedStoreId)) {
        setItems(configItems(config));
        setDraftStoreId(config.store_id);
        setDraftEnabled(config.enabled);
        setDraftRevision(config.revision);
        setConflictingConfig(null);
        setIsDirty(false);
      }
      finishOperation(requestId, capturedStoreId);
    } catch (error) {
      if (isCurrentRequest(requestId, capturedStoreId)) handleConflict(error);
      finishOperation(requestId, capturedStoreId, error);
    }
  }

  async function archiveCategory(categoryId: number) {
    const capturedStoreId = storeId;
    const expectedRevision = draftRevision;
    const requestId = beginOperation(capturedStoreId);
    try {
      const category = await api<CategoryWithArchive>(`/admin/income-categories/${categoryId}/archive`, { method: "POST", body: JSON.stringify({ expected_revision: expectedRevision }) });
      if (isCurrentRequest(requestId, capturedStoreId)) {
        setItems((current) => current.filter((item) => item.category_id !== category.id).map((item, sort_order) => ({ ...item, sort_order })));
        setIsDirty(true);
      }
      const latest = await refreshStore(capturedStoreId);
      if (isCurrentRequest(requestId, capturedStoreId) && expectedRevision !== null) {
        setDraftRevision(expectedRevision + 1);
        if (latest && latest.revision > expectedRevision + 1) setConflictingConfig(latest);
      }
      finishOperation(requestId, capturedStoreId);
    } catch (error) {
      if (isCurrentRequest(requestId, capturedStoreId)) handleConflict(error);
      finishOperation(requestId, capturedStoreId, error);
    }
  }

  async function restoreCategory(categoryId: number, capturedStoreId: number) {
    const expectedRevision = draftRevision;
    const requestId = beginOperation(capturedStoreId);
    try {
      const category = await api<CategoryWithArchive>(`/admin/income-categories/${categoryId}/restore`, { method: "POST", body: JSON.stringify({ expected_revision: expectedRevision }) });
      if (isCurrentRequest(requestId, capturedStoreId)) {
        setItems((current) => current.some((item) => item.category_id === category.id) ? current : [
          ...current,
          { key: `category-${category.id}`, category_id: category.id, name: category.name, include_in_total: category.include_in_total, is_active: true, sort_order: current.length },
        ]);
        setIsDirty(true);
      }
      await queryClient.invalidateQueries({ queryKey: categoriesKey(capturedStoreId), exact: true });
      const latest = await refreshStore(capturedStoreId);
      if (isCurrentRequest(requestId, capturedStoreId) && expectedRevision !== null) {
        setDraftRevision(expectedRevision + 1);
        if (latest && latest.revision > expectedRevision + 1) setConflictingConfig(latest);
      }
      finishOperation(requestId, capturedStoreId);
    } catch (error) {
      if (isCurrentRequest(requestId, capturedStoreId)) handleConflict(error);
      finishOperation(requestId, capturedStoreId, error);
    }
  }

  async function deleteCategory(categoryId: number, capturedStoreId: number) {
    const expectedRevision = draftRevision;
    const requestId = beginOperation(capturedStoreId);
    try {
      await api<void>(`/admin/income-categories/${categoryId}`, { method: "DELETE", body: JSON.stringify({ expected_revision: expectedRevision }) });
      if (isCurrentRequest(requestId, capturedStoreId)) setIsDirty(true);
      const latest = await refreshStore(capturedStoreId);
      if (isCurrentRequest(requestId, capturedStoreId) && expectedRevision !== null) {
        setDraftRevision(expectedRevision + 1);
        if (latest && latest.revision > expectedRevision + 1) setConflictingConfig(latest);
      }
      finishOperation(requestId, capturedStoreId);
    } catch (error) {
      if (isCurrentRequest(requestId, capturedStoreId)) handleConflict(error);
      finishOperation(requestId, capturedStoreId, error);
    }
  }

  function update(key: string, patch: Partial<DraftItem>) {
    setItems((current) => current.map((item) => item.key === key ? { ...item, ...patch } : item));
    setIsDirty(true);
  }

  function move(index: number, offset: -1 | 1) {
    setItems((current) => {
      const target = index + offset;
      if (target < 0 || target >= current.length) return current;
      const next = [...current];
      [next[index], next[target]] = [next[target], next[index]];
      return next.map((item, sort_order) => ({ ...item, sort_order }));
    });
    setIsDirty(true);
  }

  function addItem() {
    const name = newName.trim();
    if (!name) return;
    setItems((current) => [...current, {
      key: `new-${++nextDraftKey}`,
      category_id: null,
      name,
      include_in_total: true,
      is_active: true,
      sort_order: current.length,
    }]);
    setIsDirty(true);
    setNewName("");
  }

  const included = items.filter((item) => item.is_active && item.include_in_total && item.name.trim()).map((item) => item.name.trim());
  const excluded = items.filter((item) => item.is_active && !item.include_in_total && item.name.trim()).map((item) => item.name.trim());
  const formula = `营业额 = ${included.length ? included.join(" + ") : "0"}${excluded.length ? `；“${excluded.join("、")}”只记录，不计入营业额` : ""}`;
  const archived = categories.data?.filter((category) => category.archived_at !== null) ?? [];
  const operationPending = Boolean(operation?.storeId === storeId && operation?.pending);
  const mutationError = operation?.storeId === storeId ? operation.error : null;

  return <section className="admin-card min-w-0 rounded-xl border border-border bg-card shadow-sm [overflow-wrap:anywhere]" aria-labelledby="income-items-title">
    <div className="flex flex-wrap items-center justify-between gap-x-3">
      <h2 id="income-items-title" className="text-base font-semibold">收入项目</h2>
      <label className="flex min-h-11 cursor-pointer items-center gap-2 text-sm font-medium">
        <input className="size-4 shrink-0 accent-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2" aria-label="启用收入项目明细" checked={draftEnabled} disabled={operationPending || currentConfig.isLoading || draftStoreId !== storeId} type="checkbox" onChange={(event) => {
          setDraftEnabled(event.target.checked);
          setIsDirty(true);
        }} />
        启用明细
      </label>
    </div>
    <ErrorMessage error={currentConfig.error ?? categories.error ?? mutationError} />
    {conflictingConfig && <div role="group" aria-label="最新收入配置" className="min-w-0 space-y-3 rounded-xl border border-primary/20 bg-accent/50 p-4 text-sm leading-6">
      <p>收入配置已变化，草稿已保留。最新修订号：{conflictingConfig.revision}；记账方式：{conflictingConfig.enabled ? "分类记账" : "总额记账"}。</p>
      <p>最新项目：</p><ol className="space-y-2">{[...conflictingConfig.items].sort((left, right) => left.sort_order - right.sort_order).map((item) => <li key={item.id}>{item.sort_order + 1}. {item.name}；{item.include_in_total ? "计入营业额" : "不计入营业额"}；{item.is_active ? "启用" : "停用"}{item.archived_at ? "；已归档" : ""}</li>)}</ol>
      <Button type="button" variant="outline" className="h-auto min-h-11 w-full whitespace-normal text-left sm:w-auto" onClick={() => { setDraftRevision(conflictingConfig.revision); setConflictingConfig(null); setOperation(null); }}>已核对最新配置，继续编辑草稿</Button>
    </div>}
    <>
      <div className="min-w-0 rounded-lg bg-muted/60 px-3 py-2">
        <p className="sr-only">营业额计算预览</p>
        <p className="text-sm leading-5 text-muted-foreground">{formula}</p>
      </div>
      <div className="flex min-w-0 items-center gap-2">
        <Input className="min-w-0 flex-1" aria-label="新收入项目名称" disabled={operationPending} placeholder="例如：现金、刷卡" value={newName} onChange={(event) => setNewName(event.target.value)} />
        <Button className="shrink-0 px-3" disabled={operationPending} type="button" variant="outline" aria-label="添加收入项目" onClick={addItem}>添加项目</Button>
      </div>
      {currentConfig.isLoading ? <p>正在加载收入项目…</p> : <>
        {items.length > 0 && <div aria-hidden="true" className="income-columns income-labels">
          <span>项目名称</span><span>计入营业额</span><span>排序</span><span>操作</span>
        </div>}
        <ol className="divide-y divide-border">
          {items.map((item, index) => <li className="income-columns py-1" key={item.key}>
            <Input aria-label={`项目名称 ${item.name}`} disabled={operationPending} value={item.name} onChange={(event) => update(item.key, { name: event.target.value })} />
            <label className="flex min-h-11 cursor-pointer items-center justify-center text-sm"><input className="size-4 shrink-0 accent-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2" aria-label={`计入营业额 ${item.name}`} checked={item.include_in_total} disabled={operationPending} type="checkbox" onChange={(event) => update(item.key, { include_in_total: event.target.checked })} /></label>
            <div className="flex">
              <Button aria-label={`上移 ${item.name}`} disabled={operationPending || index === 0} type="button" variant="ghost" className="flex-1 px-0" title="上移" onClick={() => move(index, -1)}><ArrowUp aria-hidden /></Button>
              <Button aria-label={`下移 ${item.name}`} disabled={operationPending || index === items.length - 1} type="button" variant="ghost" className="flex-1 px-0" title="下移" onClick={() => move(index, 1)}><ArrowDown aria-hidden /></Button>
            </div>
            {item.category_id !== null
                ? <Button aria-label={`归档 ${item.name}`} disabled={operationPending} type="button" className="px-0 text-muted-foreground" variant="ghost" onClick={() => void archiveCategory(item.category_id!)}>归档</Button>
                : <Button aria-label={`移除 ${item.name}`} disabled={operationPending} type="button" className="px-0 text-destructive" variant="ghost" onClick={() => {
                  setItems((current) => current.filter((candidate) => candidate.key !== item.key).map((candidate, sort_order) => ({ ...candidate, sort_order })));
                  setIsDirty(true);
                }}>移除</Button>}
          </li>)}
        </ol>
      </>}
      <Button className="ml-auto flex" aria-busy={operationPending || undefined} disabled={operationPending || conflictingConfig !== null || currentConfig.isLoading || draftStoreId !== storeId || items.some((item) => !item.name.trim())} type="button" onClick={() => void publishDraft()}>保存</Button>
      {archived.length > 0 && <section className="min-w-0 space-y-1 border-t pt-2 text-sm" aria-label="已归档收入项目">
        <h2 className="font-medium">已归档项目</h2>
        <ul className="space-y-2">{archived.map((category) => <li className="flex flex-wrap items-center justify-between gap-2" key={category.id}>
          <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{category.name}</span>
          <div className="flex min-w-0 flex-wrap gap-2">
            <Button aria-label={`恢复 ${category.name}`} disabled={operationPending} type="button" variant="outline" onClick={() => void restoreCategory(category.id, category.store_id)}>恢复</Button>
            <Button aria-label={`永久删除 ${category.name}`} disabled={operationPending} type="button" variant="outline" onClick={() => {
              if (window.confirm(`永久删除后无法恢复，确定删除“${category.name}”吗？`)) {
                void deleteCategory(category.id, category.store_id);
              }
            }}>永久删除</Button>
          </div>
        </li>)}</ul>
      </section>}
    </>
  </section>;
}
