import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ConversationMessage } from "./ConversationMessage";
import { draft, message, shop } from "./test-data";
import type { Message } from "./types";

function show(patch: Partial<Message>) {
  return render(<ConversationMessage message={message(patch)} store={shop}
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
  fireEvent.click(screen.getByText("查看核算明细"));
  expect(screen.getByText(/经营日均/)).toBeVisible();
  expect(screen.getByText("**原始记录**")).toBeVisible();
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
  expect(screen.getByText("查看核算明细")).toBeVisible();
});

it("does not fold failures or stopped turns into a brief", () => {
  for (const patch of [
    { status: "error" as const, text: "服务中断" },
    { status: "stopped" as const, text: "已停止" },
  ]) {
    const view = show({ ...patch, brief_markdown: "**忽略**" });
    expect(screen.queryByText("查看核算明细")).toBeNull();
    expect(screen.queryByText("忽略")).toBeNull();
    expect(view.container).toHaveTextContent(patch.text.replace("\n", " "));
    view.unmount();
  }
});
