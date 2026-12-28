import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ChartsResponse } from "@/api/types";
import { HomeTrend, trendPoints } from "./HomeTrend";

const data = {
  daily: [
    { date: "2026-01-01", revenue: 80 },
    { date: "2026-01-03", revenue: 0 },
    { date: "2026-01-04", revenue: null, is_open: "未统计" },
    { date: "2026-01-05", revenue: 60 },
  ],
  monthly: [
    { month: "2025-10", monthly_total_income: 0 },
    { month: "2025-11", monthly_total_income: null },
    { month: "2025-12", monthly_total_income: 100 },
    { month: "2026-01", monthly_total_income: 140 },
  ],
  comparison_daily: [{ date: "2025-12-01", revenue: 9999 }],
  income_summary: { daily_ledger_revenue: 140 },
} as ChartsResponse;

it("distinguishes gaps from real zeros and never displays the comparison", () => {
  const { container } = render(<HomeTrend data={data} monthly={false} today="2026-01-05" />);
  const slider = screen.getByRole("slider");
  expect(container.querySelectorAll("path")).toHaveLength(1);
  expect(container.querySelector("path")?.getAttribute("d")?.match(/M/g)).toHaveLength(3);
  expect(container.querySelectorAll("circle")).toHaveLength(3);
  expect(container.textContent).not.toMatch(/上月|上期|增幅|9.999/);
  for (const label of ["未统计", "€0", "未录入", "€80"]) {
    fireEvent.keyDown(slider, { key: "ArrowLeft" });
    expect(slider.getAttribute("aria-valuetext")).toContain(label);
  }
});

it("retains six calendar months over New Year and uses monthly totals only", () => {
  const rows = trendPoints(data, "2026-01-05", true);
  expect(rows.map(row => row.date)).toEqual(["2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01"]);
  expect(rows.map(row => row.amount)).toEqual([null, null, 0, null, 100, 140]);
  expect(trendPoints(data, "2026-01-01", false)).toHaveLength(1);
});
