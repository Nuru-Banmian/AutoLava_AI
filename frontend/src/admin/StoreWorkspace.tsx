import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api, friendlyApiError } from "@/api/client";
import type { AdminStore } from "@/api/types";
import { IncomeItemsPanel } from "@/admin/IncomeItemsPanel";
import { StoreDetailsCard } from "@/admin/StoreDetailsCard";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/auth/AuthProvider";
import { useUnsavedChanges } from "@/navigation/UnsavedChanges";

const storesKey = ["admin", "stores"] as const;
type StoreSelection = number | "new" | null;

export function StoreWorkspace() {
  const { user } = useAuth();
  const [selection, setSelection] = useState<StoreSelection>(null);
  const selectionRef = useRef<StoreSelection>(null);
  const initializedSelectionRef = useRef(false);
  const [detailsDirty, setDetailsDirty] = useState(false);
  const [incomeDirty, setIncomeDirty] = useState(false);
  const detailsDirtyRef = useRef(false);
  const incomeDirtyRef = useRef(false);
  const { markDirty, requestTransition } = useUnsavedChanges();
  const stores = useQuery({ queryKey: storesKey, queryFn: () => api<AdminStore[]>("/admin/stores") });
  const list = stores.data ?? [];

  useEffect(() => markDirty(detailsDirty || incomeDirty), [detailsDirty, incomeDirty, markDirty]);
  useEffect(() => () => markDirty(false), [markDirty]);

  function commitSelection(next: StoreSelection) {
    selectionRef.current = next;
    setSelection(next);
  }

  useEffect(() => {
    if (!stores.isSuccess || initializedSelectionRef.current) return;
    initializedSelectionRef.current = true;
    if (selectionRef.current === null && list[0]) commitSelection(list[0].id);
  }, [list, stores.isSuccess]);

  const updateDetailsDirty = useCallback((dirty: boolean) => {
    detailsDirtyRef.current = dirty;
    setDetailsDirty(dirty);
  }, []);

  const updateIncomeDirty = useCallback((dirty: boolean) => {
    incomeDirtyRef.current = dirty;
    setIncomeDirty(dirty);
  }, []);

  function select(next: StoreSelection) {
    if (selectionRef.current === next) return;
    requestTransition(() => {
      updateDetailsDirty(false);
      updateIncomeDirty(false);
      commitSelection(next);
    });
  }

  function created(store: AdminStore) {
    if (selectionRef.current !== "new") return;
    updateDetailsDirty(false);
    commitSelection(store.id);
  }

  async function finishDeleted(storeId: number) {
    if (selectionRef.current !== storeId) return;
    const result = await stores.refetch();
    if (selectionRef.current !== storeId) return;
    updateDetailsDirty(false);
    updateIncomeDirty(false);
    commitSelection(result.data?.find((store) => store.id !== storeId)?.id ?? null);
  }

  function deleted(storeId: number) {
    if (selectionRef.current !== storeId) return;
    void finishDeleted(storeId);
  }

  const selectedStore = typeof selection === "number"
    ? list.find((store) => store.id === selection) ?? null
    : null;

  let cards: React.ReactNode = null;
  if (selection === "new") {
    cards = <StoreDetailsCard
      key={selection}
      mode="create"
      onDeleted={() => undefined}
      onDeleteFailed={() => undefined}
      onDeleteRequested={() => undefined}
      onDirtyChange={updateDetailsDirty}
      onSaved={created}
      store={null}
    />;
  } else if (selectedStore) {
    const capturedStoreId = selectedStore.id;
    cards = <div className="admin-store-cards">
      <IncomeItemsPanel key={`income-${selection}`} onDirtyChange={updateIncomeDirty} storeId={selectedStore.id} />
      <StoreDetailsCard
        key={`details-${selection}`}
        mode="edit"
        onDeleted={(storeId) => {
          if (selectionRef.current === capturedStoreId) deleted(storeId);
        }}
        onDeleteRequested={(deleteStore) => {
          if (selectionRef.current !== capturedStoreId) return;
          requestTransition(() => {
            if (selectionRef.current === capturedStoreId) deleteStore();
          });
        }}
        onDeleteFailed={() => {
          if (selectionRef.current === capturedStoreId && (detailsDirtyRef.current || incomeDirtyRef.current)) markDirty(true);
        }}
        onDirtyChange={updateDetailsDirty}
        onSaved={() => {
          if (selectionRef.current === capturedStoreId) {
            updateDetailsDirty(false);
            stores.refetch().catch(() => undefined);
          }
        }}
        store={selectedStore}
      />
    </div>;
  }

  return <div className="min-w-0 space-y-4">
    {stores.error && <p role="alert" className="text-sm leading-6 text-destructive [overflow-wrap:anywhere]">{friendlyApiError(stores.error, "门店加载失败")}</p>}
    <div className="grid min-w-0 gap-3 lg:grid-cols-[11.5rem_minmax(0,1fr)] xl:grid-cols-[12.5rem_minmax(0,1fr)] lg:grid-rows-[auto_1fr]">
      <div
        aria-label="门店列表操作"
        className="flex min-w-0 items-center gap-2 lg:col-start-1 lg:row-start-1"
        role="toolbar"
      >
        <span className="hidden min-w-0 flex-1 text-sm font-medium lg:block">门店列表</span>
        <select
          aria-label="门店"
          className="h-11 min-w-0 flex-1 rounded-lg border border-input bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring lg:hidden"
          onChange={(event) => {
            if (event.target.value) select(Number(event.target.value));
          }}
          value={typeof selection === "number" ? selection : ""}
        >
          <option hidden value="" />
          {list.map((store) => <option key={store.id} value={store.id}>{store.name}</option>)}
        </select>
        {user?.is_owner && <Button className="shrink-0" type="button" onClick={() => select("new")}>新建门店</Button>}
      </div>
      <aside aria-label="门店列表" className="hidden min-w-0 lg:col-start-1 lg:row-start-2 lg:block">
        <ul className="divide-y overflow-hidden rounded-xl border border-border bg-card shadow-sm">
          {list.map((store) => <li key={store.id}>
            <button
              aria-pressed={selection === store.id}
              className={`min-h-11 w-full border-l-4 px-3 py-2 text-left text-sm transition-colors [overflow-wrap:anywhere] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring ${selection === store.id ? "border-l-primary bg-primary/10 text-primary" : "border-l-transparent hover:bg-accent"}`}
              onClick={() => select(store.id)}
              type="button"
            >
              <span className="block font-semibold">{store.name}</span>
              <span className="block text-xs leading-5 text-muted-foreground">{store.address}</span>
            </button>
          </li>)}
        </ul>
      </aside>
      <main className="admin-store-body min-w-0 lg:col-start-2 lg:row-span-2 lg:row-start-1">{cards}</main>
    </div>
  </div>;
}
