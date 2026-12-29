import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ConversationMessage } from "./ConversationMessage";
import { draft, message, shop } from "./test-data";
import type { Message } from "./types";

function show(patch: Partial<Message>, previousReply?: string) {
  return render(<ConversationMessage message={message(patch)} previousReply={previousReply} store={shop}
    open={vi.fn()} disabled={false} busy="" update={vi.fn()} />);
}

it("renders the provider's Markdown as headings, emphasis, lists and readable tables", () => {
  show({ text: "### 准备工作\n\n- **准备**清单\n- 按照*优先级*排序\n\n| 日期 | 状态 |\n|---|---|\n| 今天 | 有空 |" });
  expect(screen.getByRole("heading", { name: "准备工作" })).toBeVisible();
  expect(screen.getByText("准备").tagName).toBe("STRONG");
  expect(screen.getByText("优先级").tagName).toBe("EM");
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  expect(screen.getByRole("region", { name: "回答表格" })).toContainElement(screen.getByRole("table"));
  expect(screen.getByRole("cell", { name: "今天" })).toBeVisible();
});

it("leaves user questions alone, drops raw HTML, external links, images and fake controls", () => {
  const user = show({ role: "user", text: "**我的问题**" });
  expect(screen.getByText("**我的问题**")).toBeVisible();
  user.unmount();
  const { container } = show({ text:
    '**回答** [文字](https://example.org) ![远程图片](https://example.org/img) <img src="/api">\n\n' +
    '<button>确认保存</button>\n\n<script>alert(1)</script>\n\n- [x] 完成\n\n[危险](javascript:alert(1))',
  });
  expect(container).toHaveTextContent("文字");
  expect(container.querySelectorAll("a, img, input, button, script, iframe")).toHaveLength(0);
  expect(screen.getByText("回答").tagName).toBe("STRONG");
});

it("shows the brief without a chart, keeps the original figures collapsed and never re-parses records", () => {
  show({ brief_markdown: "已知收入 **€290**。\n\n**12 月 28 日未录入**。",
    text: "经营 1 天，经营日均台账营业额 €290。\n\n**原始记录**" });
  expect(screen.getByText("€290").tagName).toBe("STRONG");
  expect(screen.getByText("12 月 28 日未录入")).toBeVisible();
  expect(screen.getByText(/经营日均/)).not.toBeVisible();
  fireEvent.click(screen.getByText("查看依据"));
  expect(screen.getByText(/经营日均/)).toBeVisible();
  expect(screen.getByText("**原始记录**")).toBeVisible();
});

it("keeps optional Markdown notes under the evidence while preserving the main answer", () => {
  show({ brief_markdown: "按已录入的账看，10 月多 **€900**。\n\n> [!NOTE]\n> 11 月 **2 天未统计**。\n> 可以再核对。",
    text: "10 月和 11 月的核算记录" });
  expect(screen.getByText("€900")).toBeVisible();
  expect(screen.getByText("2 天未统计")).not.toBeVisible();
  expect(screen.queryByText(/!NOTE/)).toBeNull();
  fireEvent.click(screen.getByText("查看依据"));
  expect(screen.getByText("2 天未统计")).toBeVisible();
  expect(screen.getByText(/再核对/)).toBeVisible();
});

it("does not hide ordinary quotes or a note followed by more of the answer", () => {
  show({ brief_markdown: "前言\n\n> [!NOTE]\n> 说明\n\n正文还没结束。\n\n> 普通引用", text: "核算记录" });
  expect(screen.getByText("正文还没结束。")).toBeVisible();
  expect(screen.getByText("普通引用")).toBeVisible();
});

it("folds an unchanged table footer on a follow-up, keeping it available with the evidence", () => {
  const first = "| 月份 | 台账 |\n|---|---:|\n| 十月 | €900 |\n\n只比较已录入的账。";
  const next = "| 台账 | 月份 |\n|---:|---|\n| €900 | 十月 |\n\n只比较已录入的账。";
  show({ brief_markdown: next, text: "核算记录" }, first);
  expect(screen.getByText("€900")).toBeVisible();
  expect(screen.getByText("只比较已录入的账。")).not.toBeVisible();
  fireEvent.click(screen.getByText("查看依据"));
  expect(screen.getByText("只比较已录入的账。")).toBeVisible();
});

it("keeps a changed table footer visible", () => {
  const table = "| 月份 | 台账 |\n|---|---:|\n| 十月 | €900 |\n\n";
  show({ brief_markdown: table + "2 天未录入。", text: "核算记录" }, table + "1 天未录入。");
  expect(screen.getByText("2 天未录入。")).toBeVisible();
});

it("keeps one comparison table visible and groups the underlying tables and links", () => {
  show({
    text: "核算明细原文", brief_markdown: "| 月份 | 合计 |\n|---|---:|\n| 十月 | €900 |",
    evidence: [{ kind: "analysis", label: "查看十月", start: "2025-10-01", end: "2025-10-31" }],
    blocks: [{ title: "原表", columns: ["月份", "金额"], type: "table", rows: [["十月", 900]] }],
    progress: ["正在理解问题", "正在整理回答"],
  });
  expect(screen.getByRole("region", { name: "回答表格" })).toBeVisible();
  expect(screen.getByRole("region", { name: "原表", hidden: true })).not.toBeVisible();
  expect(screen.queryByText(/查询快照|查看核对过程|正在整理回答/)).toBeNull();
  expect(screen.getByText("原表")).not.toBeVisible();
  expect(screen.getByText("查看十月")).not.toBeVisible();
  fireEvent.click(screen.getByText("查看依据"));
  expect(screen.getByText("查看十月")).toBeVisible();
  expect(screen.getByText("原表")).toBeVisible();
  expect(screen.getByText("核算明细原文")).toBeVisible();
});

it("keeps the recovery snapshot out of the conversation while the model is writing", () => {
  show({ status: "running", text: "已核对的部分\n经营日均台账营业额 €290。" });
  expect(screen.queryByText(/经营日均/)).toBeNull();
  expect(screen.getByRole("status")).toBeVisible();
});

it("shows the model's explanation and the real action card together", () => {
  show({ text: "经营日均台账营业额 €290。", cards: [draft()],
    brief_markdown: "这笔收入还在**等你确认**，可以先改金额。" });
  expect(screen.getByText("等你确认").tagName).toBe("STRONG");
  expect(screen.getByText(/经营日均/)).not.toBeVisible();
  expect(screen.getByText("查看依据")).toBeVisible();
});

it("does not fold failures or stopped turns into a brief", () => {
  for (const patch of [
    { status: "error" as const, text: "服务中断" },
    { status: "stopped" as const, text: "已停止" },
  ]) {
    const view = show({ ...patch, brief_markdown: "**忽略**" });
    expect(screen.queryByText("查看依据")).toBeNull();
    expect(screen.queryByText("忽略")).toBeNull();
    expect(view.container).toHaveTextContent(patch.text.replace("\n", " "));
    view.unmount();
  }
});
