import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";

import { Snapshot } from "./Snapshot";
import type { Block } from "./types";

const trend: Block = {
  title: "每日营业额", columns: ["日期", "营业额"], type: "line", unit: "€",
  rows: [80, null, 0, null, 0, 40].map((n, i) => ["2026-11-0" + (i + 1), n]),
  statuses: ["营业", "未录入", "营业", "未统计", "休息", "提前休息"],
  note: "只展示 6 天的台账记录",
};

it("keeps both real zeroes, leaves two gaps and announces date, status and amount on the phone and keyboard", () => {
  render(<Snapshot block={trend} />);
  const slider = screen.getByRole("slider", { name: "每日营业额" });
  expect(slider.querySelectorAll("circle")).toHaveLength(4);
  expect(slider.querySelector("path")?.getAttribute("d")?.match(/M/g)).toHaveLength(3);
  expect(slider).toHaveAttribute("aria-valuetext", "2026-11-06 · 提前休息，营业额 €40");
  fireEvent.keyDown(slider, { key: "ArrowLeft" });
  expect(slider).toHaveAttribute("aria-valuetext", "2026-11-05 · 休息，营业额 €0");
  fireEvent.click(screen.getByRole("button", { name: "上一个数据点" }));
  expect(slider).toHaveAttribute("aria-valuetext", "2026-11-04 · 未统计，营业额 —");
  fireEvent.pointerDown(slider, { clientX: 200, pointerType: "touch" });
  expect(slider).toHaveAttribute("aria-valuetext", "2026-11-03 · 营业，营业额 €0");
  fireEvent.pointerMove(slider, { clientX: 120, pointerType: "mouse" });
  expect(slider).toHaveAttribute("aria-valuetext", "2026-11-02 · 未录入，营业额 —");
  fireEvent.click(screen.getByRole("button", { name: "查看表格" }));
  const table = within(screen.getByRole("table"));
  expect(table.getAllByText("—")).toHaveLength(2);
  expect(table.getAllByText("€0")).toHaveLength(2);
  expect(table.getByText("未统计")).toBeInTheDocument();
  expect(screen.getByText(trend.note!)).not.toBeVisible();
  fireEvent.click(screen.getByText("统计说明"));
  expect(screen.getByText(trend.note!)).toBeVisible();
});

it("labels grouped values and formats the snapshot independently from later income updates", () => {
  render(<Snapshot block={{ type: "bar", columns: ["月份", "总收入", "结算"], unit: "€", title: "两月对比",
    rows: [["10 月", 9000, 1200], ["11 月", 8100, 500]] }} />);
  const slider = screen.getByRole("slider");
  expect(slider.querySelectorAll("rect")).toHaveLength(4);
  expect(slider).toHaveAttribute("aria-valuetext", "11 月，总收入 €8.100，结算 €500");
  fireEvent.keyDown(slider, { key: "Home" });
  expect(slider).toHaveAttribute("aria-valuetext", "10 月，总收入 €9.000，结算 €1.200");
});

it("distinguishes adjacent calendar months and partial periods on a narrow chart", () => {
  render(<Snapshot block={{
    type: "bar", title: "收入对比", columns: ["区间", "总收入"], unit: "€",
    rows: [
      ["2025-10-01 至 2025-10-31", 9000],
      ["2025-11-01 至 2025-11-30", 8100],
      ["2025-12-01 至 2025-12-09", 2100],
    ],
  }} />);
  const chart = within(screen.getByRole("slider"));
  expect(chart.getByText("2025-10")).toBeInTheDocument();
  expect(chart.getByText("2025-11")).toBeInTheDocument();
  expect(chart.getByText("12/01–09")).toBeInTheDocument();
  expect(screen.getByRole("slider")).toHaveAttribute("aria-valuetext", "2025-12-01 至 2025-12-09，总收入 €2.100");
});
