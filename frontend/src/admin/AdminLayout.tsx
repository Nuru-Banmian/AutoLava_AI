import type { ReactNode } from "react";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import "./AdminLayout.css";

export type AdminTab = "stores" | "users" | "status";

export const orderedAdminTabs: { value: AdminTab; label: string }[] = [
  { value: "stores", label: "门店与收入" },
  { value: "users", label: "用户与权限" },
  { value: "status", label: "系统状态" },
];

export function isAdminTab(value: string | null): value is AdminTab {
  return orderedAdminTabs.some((tab) => tab.value === value);
}

export function AdminLayout({ tab, onTabChange, panels }: {
  tab: AdminTab;
  onTabChange: (tab: AdminTab) => void;
  panels: Record<AdminTab, ReactNode>;
}) {
  return (
    <section className="admin-page min-w-0">
      <Tabs className="grid min-w-0 items-center gap-3 lg:gap-y-5 sm:grid-cols-[auto_minmax(0,1fr)]" value={tab} onValueChange={(value) => onTabChange(value as AdminTab)}>
        <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">系统管理</h1>
        <TabsList className="h-auto min-h-0 w-full gap-1 border-border p-1 shadow-sm sm:w-auto sm:justify-self-end lg:justify-self-start lg:ml-4">
          {orderedAdminTabs.map((item) => <TabsTrigger className="min-h-11 min-w-0 flex-1 whitespace-normal px-1 sm:flex-none sm:px-4" key={item.value} value={item.value}>{item.label}</TabsTrigger>)}
        </TabsList>
        {orderedAdminTabs.map((item) => <TabsContent className="col-span-full mt-0 min-w-0 space-y-3" key={item.value} value={item.value}>{panels[item.value]}</TabsContent>)}
      </Tabs>
    </section>
  );
}
