import type { UserRole } from "@/api/types";

export interface NavigationModule {
  to: string;
  label: string;
  end?: boolean;
}

const settlements = { to: "/settlements", label: "发票", capability: "company_settlement" } as const;

export const mobileModules = [
  { to: "/", label: "首页", end: true },
  { to: "/ledger", label: "记账" },
  { to: "/database", label: "记录" },
  settlements,
  { to: "/more", label: "更多" },
] as const;

const desktopModules = [
  { to: "/", label: "首页", end: true },
  { to: "/ledger", label: "记账" },
  { to: "/database", label: "营业记录" },
  settlements,
] as const;

const adminModule = { to: "/admin", label: "管理中心" } as const;
const assistantModule = { to: "/assistant", label: "AI 助手" } as const;
export function navigationFor(role: UserRole, surface: "desktop" | "mobile", companySettlementEnabled = false): readonly NavigationModule[] {
  const modules = surface === "mobile" ? mobileModules : desktopModules;
  const availableModules = modules.filter((module) => !("capability" in module) || companySettlementEnabled);
  if (surface === "mobile" || role !== "admin") return availableModules;
  return [...availableModules, assistantModule, adminModule];
}
