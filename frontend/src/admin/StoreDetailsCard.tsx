import { useEffect, useRef, useState, type FormEvent } from "react";

import { api, ApiError } from "@/api/client";
import type { components } from "@/api/generated";
import type { AdminStore } from "@/api/types";
import { currentSessionScope } from "@/auth/sessionScope";
import { StoreLocationPicker } from "@/components/StoreLocationPicker";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { MapLocation } from "@/maps/types";
import { accessibleStoresKey } from "@/stores/StoreProvider";
import { useQueryClient } from "@tanstack/react-query";

const storesKey = ["admin", "stores"] as const;

export interface StoreDetailsCardProps {
  mode: "create" | "edit";
  store: AdminStore | null;
  onDirtyChange(dirty: boolean): void;
  onSaved(store: AdminStore): void;
  onDeleteRequested(deleteStore: () => void): void;
  onDeleteFailed(): void;
  onDeleted(storeId: number): void;
}

interface StoreDraft {
  name: string;
  location: MapLocation | null;
}

function draftFor(store: AdminStore | null): StoreDraft {
  return store ? {
    name: store.name,
    location: {
      label: store.address,
      latitude: Number(store.latitude),
      longitude: Number(store.longitude),
      timezone: store.timezone,
    },
  } : { name: "", location: null };
}

function sameDraft(left: StoreDraft, right: StoreDraft) {
  return left.name === right.name
    && JSON.stringify(left.location) === JSON.stringify(right.location);
}

function ErrorMessage({ error, deletion }: { error: unknown; deletion: boolean }) {
  if (!error) return null;
  if (deletion && error instanceof ApiError && error.status === 409) {
    return <p role="alert" className="text-sm leading-6 text-destructive [overflow-wrap:anywhere]">该门店已有经营或历史记录，只能停用门店。</p>;
  }
  return <p role="alert" className="text-sm leading-6 text-destructive [overflow-wrap:anywhere]">{error instanceof ApiError ? error.detail : "请求失败"}</p>;
}

export function StoreDetailsCard({ mode, store, onDirtyChange, onSaved, onDeleteRequested, onDeleteFailed, onDeleted }: StoreDetailsCardProps) {
  const queryClient = useQueryClient();
  const initialRef = useRef(draftFor(store));
  const [name, setName] = useState(initialRef.current.name);
  const [location, setLocation] = useState<MapLocation | null>(initialRef.current.location);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [errorOperation, setErrorOperation] = useState<"save" | "delete" | null>(null);
  const mountedRef = useRef(false);
  const requestSequence = useRef(0);
  const dirty = !sameDraft({ name, location }, initialRef.current);
  const canSave = Boolean(location && name.trim());
  const title = mode === "create" ? "新建门店" : "门店资料";

  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestSequence.current += 1;
      onDirtyChange(false);
    };
  }, [onDirtyChange]);

  function beginRequest() {
    const requestId = ++requestSequence.current;
    setPending(true);
    setError(null);
    setErrorOperation(null);
    return requestId;
  }

  function isCurrent(requestId: number) {
    return mountedRef.current && requestSequence.current === requestId;
  }

  async function invalidateStores() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: storesKey, exact: true }),
      queryClient.invalidateQueries({ queryKey: accessibleStoresKey }),
    ]);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSave || !location || (mode === "edit" && !store)) return;
    const requestId = beginRequest();
    const sessionScope = currentSessionScope();
    const body = {
      name: name.trim(),
      address: location.label,
      latitude: mode === "create" ? location.latitude : String(location.latitude),
      longitude: mode === "create" ? location.longitude : String(location.longitude),
      timezone: location.timezone,
    } satisfies Omit<components["schemas"]["StoreCreate"], "wash_count_enabled">;
    try {
      const saved = mode === "create"
        ? await api<AdminStore>("/admin/stores", { method: "POST", body: JSON.stringify(body) })
        : await api<AdminStore>(`/admin/stores/${store!.id}`, { method: "PATCH", body: JSON.stringify(body satisfies components["schemas"]["StorePatch"]) });
      if (sessionScope !== currentSessionScope()) return;
      await invalidateStores();
      if (!isCurrent(requestId)) return;
      const next = draftFor(saved);
      initialRef.current = next;
      setName(next.name);
      setLocation(next.location);
      setPending(false);
      onDirtyChange(false);
      onSaved(saved);
    } catch (reason) {
      if (!isCurrent(requestId)) return;
      setPending(false);
      setErrorOperation("save");
      setError(reason);
    }
  }

  async function toggleActive() {
    if (!store) return;
    const requestId = beginRequest();
    try {
      await api<AdminStore>(`/admin/stores/${store.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !store.is_active } satisfies components["schemas"]["StorePatch"]),
      });
      void invalidateStores();
      if (!isCurrent(requestId)) return;
      setPending(false);
    } catch (reason) {
      if (!isCurrent(requestId)) return;
      setPending(false);
      setErrorOperation("save");
      setError(reason);
    }
  }

  async function toggleStoreSetting(
    changes: Partial<Pick<AdminStore, "company_settlement_enabled" | "wash_count_enabled">>,
  ) {
    if (!store) return;
    const requestId = beginRequest();
    try {
      const saved = await api<AdminStore>(`/admin/stores/${store.id}`, {
        method: "PATCH",
        body: JSON.stringify(changes),
      });
      await invalidateStores();
      if (!isCurrent(requestId)) return;
      setPending(false);
      if (!dirty) onSaved(saved);
    } catch (reason) {
      if (!isCurrent(requestId)) return;
      setPending(false);
      setErrorOperation("save");
      setError(reason);
    }
  }

  async function remove() {
    if (!store || !window.confirm(`确定永久删除门店“${store.name}”吗？只有从未使用的门店可以删除。`)) return;
    onDeleteRequested(() => void deleteStore());
  }

  async function deleteStore() {
    if (!store) return;
    const requestId = beginRequest();
    try {
      await api<void>(`/admin/stores/${store.id}`, { method: "DELETE" });
      void invalidateStores();
      if (!isCurrent(requestId)) return;
      setPending(false);
      onDirtyChange(false);
      onDeleted(store.id);
    } catch (reason) {
      if (!isCurrent(requestId)) return;
      setPending(false);
      setErrorOperation("delete");
      setError(reason);
      onDeleteFailed();
    }
  }

  return <section className="admin-card min-w-0 rounded-xl border border-border bg-card shadow-sm [overflow-wrap:anywhere]" aria-labelledby="store-details-title">
    <h2 id="store-details-title" className="text-base font-semibold">{title}</h2>
    <ErrorMessage deletion={errorOperation === "delete"} error={error} />
    <fieldset className="admin-store-details min-w-0" disabled={pending}>
      <form className="admin-store-form grid min-w-0 items-end gap-2" onSubmit={(event) => void save(event)}>
        <div className="min-w-0 space-y-1">
          <label className="block text-sm font-medium leading-6" htmlFor={`store-name-${mode}-${store?.id ?? "new"}`}>门店名称{mode === "edit" && <span className="sr-only"> {store?.name}</span>}</label>
          <Input
            id={`store-name-${mode}-${store?.id ?? "new"}`}
            required
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        {mode === "edit" ? <>
          <div className="min-w-0 space-y-1">
            <p className="text-sm font-medium">位置摘要</p>
            <p className="text-sm leading-6 text-muted-foreground">{location?.label ?? store?.address}</p>
          </div>
          <StoreLocationPicker buttonLabel="修改位置" onConfirm={setLocation} value={location} />
          <Button aria-busy={pending || undefined} disabled={!canSave} type="submit">保存</Button>
        </> : <>
          <div className="min-w-0 space-y-1">
            <p className="text-sm font-medium">门店位置</p>
            <StoreLocationPicker onConfirm={setLocation} value={location} />
            {location && <p className="text-sm leading-6 text-muted-foreground">{location.label}</p>}
          </div>
          <Button className="self-end" disabled={!canSave} type="submit">{pending ? "添加中…" : "添加门店"}</Button>
        </>}
      </form>
      {mode === "edit" && store && <section aria-labelledby={`settlement-setting-${store.id}`} className="border-t pt-2 lg:pt-3">
        <h3 id={`settlement-setting-${store.id}`} className="sr-only">发票</h3>
        <label className="flex min-h-11 cursor-pointer items-start gap-2">
          <input
            checked={store.company_settlement_enabled ?? false}
            className="mt-1 size-4 shrink-0 accent-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
            onChange={() => void toggleStoreSetting({
              company_settlement_enabled: !store.company_settlement_enabled,
            })}
            type="checkbox"
          />
          <span className="min-w-0">
            <span className="block text-sm font-medium">为此门店启用发票功能</span>
            <span className="block text-[13px] leading-5 text-muted-foreground">关闭后保留历史记录，暂停发票登记和到账操作。</span>
          </span>
        </label>
      </section>}
      {mode === "edit" && store && <section aria-labelledby={`wash-count-setting-${store.id}`} className="border-t pt-2 lg:pt-3">
        <h3 id={`wash-count-setting-${store.id}`} className="sr-only">记录洗车数量</h3>
        <label className="flex min-h-11 cursor-pointer items-start gap-2">
          <input
            checked={store.wash_count_enabled ?? true}
            className="mt-1 size-4 shrink-0 accent-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
            onChange={() => void toggleStoreSetting({
              wash_count_enabled: !(store.wash_count_enabled ?? true),
            })}
            type="checkbox"
          />
          <span className="min-w-0">
            <span className="block text-sm font-medium">为此门店记录洗车数量</span>
            <span className="block text-[13px] leading-5 text-muted-foreground">关闭后记账时不再录入数量，历史数据保留。</span>
          </span>
        </label>
      </section>}
      {mode === "edit" && store && <section aria-label="危险操作" className="flex flex-wrap items-center justify-between gap-2 border-t border-destructive/30 pt-3 lg:border-border">
        <p className="min-w-0 flex-[1_1_13rem] text-[13px] leading-5 text-muted-foreground">有经营记录的门店只能停用。仅未使用的误建门店可永久删除。</p>
        <div className="flex flex-wrap gap-2">
          <Button aria-label={`${store.is_active ? "停用" : "启用"}门店 ${store.name}`} type="button" variant="outline" onClick={() => void toggleActive()}>{store.is_active ? "停用" : "启用"}</Button>
          <Button aria-label={`永久删除门店 ${store.name}`} type="button" variant="destructive" className="lg:border lg:border-destructive/30 lg:bg-card lg:text-destructive lg:hover:bg-destructive/10" onClick={() => void remove()}>永久删除</Button>
        </div>
      </section>}
    </fieldset>
  </section>;
}
