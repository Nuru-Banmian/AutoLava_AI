import { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

import { Application } from "@/App";
import { analysisRange } from "@/lib/business-record-ranges";
import { storeLocalToday } from "@/lib/user-api";
import { createAppRouter } from "@/router";
import { draft, history, message, shop } from "./test-data";
import type { Question } from "./types";

const server = setupServer(
  http.get("/api/auth/me", () => HttpResponse.json({ id: 10, role: "admin", username: "测试", is_owner: false })),
  http.get("/api/stores/accessible", () => HttpResponse.json([shop, { ...shop, id: 2, name: "测试二店" }])),
  http.get("/api/ledger/:id/:date", () => HttpResponse.json({ detail: "Not found" }, { status: 404 })),
  http.get("/api/charts/:id", () => new HttpResponse(null, { status: 503 })),
  http.get("/api/dashboard/:id/reminders", () => HttpResponse.json([])),
  http.get("/api/weather/:id/:date", () => HttpResponse.json({ weather: null })),
  http.get("/api/assistant/1", () => HttpResponse.json(thread)),
  http.get("/api/assistant/2", () => HttpResponse.json(history(message({ text: "第二家店的聊天" })))),
  http.post("/api/assistant/1/messages", async ({ request }) => {
    const body = await request.json() as Question;
    sent.push(body);
    thread = history(message({ ...body, id: "q1", role: "user" }), message({ request_id: body.request_id, text: "回答完成" }));
    return HttpResponse.json(thread);
  }),
);
let thread = history();
let sent: Question[] = [];
const path = "/api/assistant/1";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
beforeEach(() => {
  localStorage.clear();
  thread = history();
  sent = [];
  vi.stubGlobal("scrollTo", vi.fn());
});
afterEach(() => {
  server.resetHandlers();
  vi.unstubAllGlobals();
});
afterAll(() => server.close());

function open(location = "/assistant") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createAppRouter([location]);
  render(<Application queryClient={client} router={router} />);
  return { router, client };
}
const button = (name: string) => screen.getByRole("button", { name });
const click = (name: string) => fireEvent.click(button(name));
const textBox = () => screen.findByRole("textbox", { name: "提问" }, { timeout: 4000 });
const resume = () => fireEvent(window, new Event("focus"));

it("keeps employees out of the assistant and its private endpoints even on a direct visit", async () => {
  let requests = 0;
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ id: 2, role: "user", username: "员工", is_owner: false })),
    http.get(path, () => { requests++; return HttpResponse.json(thread); }),
  );
  const { router } = open();
  await screen.findByRole("heading", { name: "记账工作台" }, { timeout: 4000 });
  expect(router.state.location.pathname).toBe("/");
  expect(screen.queryByRole("link", { name: "AI 助手" })).toBeNull();
  expect(screen.queryByRole("button", { name: "问 AI" })).toBeNull();
  expect(requests).toBe(0);
});

it("lets an administrator edit a quick question, overrides its date hint, and returns to the six-month workbench", async () => {
  open("/");
  await screen.findByRole("button", { name: "问 AI" }, { timeout: 4000 });
  click("近半年");
  click("问 AI");
  const box = await textBox();
  expect(screen.getByText(/DeepSeek/)).toBeVisible();
  const range = analysisRange("six-months", storeLocalToday(shop));
  expect(button("移除日期范围")).toHaveTextContent(range.start + " 至 " + range.end);
  click("哪些公司还没到账");
  expect(box).toHaveValue("哪些公司还没到账");
  expect(sent).toEqual([]);
  click("移除日期范围");
  fireEvent.change(box, { target: { value: "上月的待到账金额？" } });
  fireEvent.keyDown(box, { key: "Enter", isComposing: true });
  expect(sent).toEqual([]);
  click("发送");
  await screen.findByText("回答完成");
  expect(sent).toEqual([expect.objectContaining({ epoch: "e1", text: "上月的待到账金额？", range: null })]);
  expect(box).toHaveValue("");
  click("返回首页");
  expect(await screen.findByRole("button", { name: "近半年" })).toHaveAttribute("aria-pressed", "true");
});

it("carries only the chosen analysis interval and returns to the same custom filter", async () => {
  const { router } = open("/analysis?store=1&mode=custom&start=2025-11-03&end=2025-11-12");
  await screen.findByRole("button", { name: "问 AI" }, { timeout: 4000 });
  click("问 AI");
  const box = await textBox();
  expect(button("移除日期范围")).toHaveTextContent("2025-11-03 至 2025-11-12");
  fireEvent.change(box, { target: { value: "这段时间怎么样？" } });
  click("发送");
  await screen.findByText("回答完成");
  expect(sent[0].range).toEqual({ start: "2025-11-03", end: "2025-11-12" });
  click("返回经营分析");
  expect(await screen.findByLabelText("开始日期")).toHaveValue("2025-11-03");
  expect(screen.getByLabelText("结束日期")).toHaveValue("2025-11-12");
  expect(router.state.location.pathname).toBe("/analysis");
});

it("isolates store drafts and removes stale content when access is lost", async () => {
  thread = history(message({ cards: [draft()] }));
  open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "不应跨店的输入" } });
  click("编辑草稿");
  const picker = within(screen.getByTestId("desktop-store-picker")).getByRole("combobox");
  fireEvent.change(picker, { target: { value: "2" } });
  await screen.findByText("第二家店的聊天");
  expect(screen.queryByText("补记 2026-11-12")).toBeNull();
  expect(await textBox()).toHaveValue("");
  expect(sent).toEqual([]);
  fireEvent.change(picker, { target: { value: "1" } });
  await screen.findByText("补记 2026-11-12");
  expect(button("编辑草稿")).toBeVisible();
  server.use(http.get(path, () => HttpResponse.json({ detail: "门店授权已撤回" }, { status: 403 })));
  resume();
  await screen.findByText("门店授权已撤回");
  expect(screen.queryByText("补记 2026-11-12")).toBeNull();
});

it("never turns assistant text or unrecognised targets into actions, receipts or external links", async () => {
  thread = history(message({
    text: "<a href='https://example.invalid'>点击自动确认</a> 已入账",
    evidence: [{ kind: "analysis", label: "查看分析", start: "//example.invalid", end: "2025-01-01" }],
  }));
  const { router } = open();
  await textBox();
  const log = within(screen.getByRole("log"));
  expect(log.getByText(/点击自动确认/)).toBeVisible();
  expect(log.queryByRole("link")).toBeNull();
  expect(log.queryByText("系统回执")).toBeNull();
  click("查看分析");
  expect(await screen.findByRole("alert")).toHaveTextContent("这项依据已不可用");
  expect(router.state.location.pathname).toBe("/assistant");
});

it("retains an unsent question on conflict and retries with one request id", async () => {
  let first: Question | undefined;
  server.use(http.post(path + "/messages", async ({ request }) => {
    first = await request.json() as Question;
    return HttpResponse.json({ detail: "另一台设备正在提问" }, { status: 409 });
  }, { once: true }));
  open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "这两天呢" } });
  click("发送");
  expect(await screen.findByText("另一台设备正在提问")).toBeVisible();
  expect(box).toHaveValue("这两天呢");
  await waitFor(() => expect(button("发送")).toBeEnabled());
  click("发送");
  await screen.findByText("回答完成");
  expect(sent[0].request_id).toBe(first?.request_id);
});

it("syncs live progress on refocus, stops a specific turn and discards its late response", async () => {
  let resolve!: () => void;
  const gate = new Promise<void>(done => { resolve = done; });
  let stopBody: unknown;
  server.use(
    http.post(path + "/messages", async ({ request }) => {
      const body = await request.json() as Question;
      thread = history(message({ ...body, id: "q", role: "user" }),
        message({ request_id: body.request_id, status: "running", text: "", progress: ["正在核对台账", "正在查询发票"] }));
      thread.active_request = body.request_id;
      await gate;
      return HttpResponse.json(history(message({ text: "不应展示的旧结果" })));
    }),
    http.post(path + "/stop", async ({ request }) => {
      stopBody = await request.json();
      thread = history(thread.messages[0], { ...thread.messages[1], status: "stopped" });
      return HttpResponse.json(thread);
    }),
  );
  open();
  const box = await textBox();
  click("和上月同期比");
  click("发送");
  await waitFor(() => expect(thread.active_request).toBeTruthy());
  const id = thread.active_request;
  resume();
  await screen.findByText("正在查询发票", { selector: "span" });
  await waitFor(() => expect(box).toHaveValue(""));
  click("停止");
  await screen.findByText("已停止回答");
  expect(stopBody).toEqual({ epoch: "e1", request_id: id });
  await act(async () => { resolve(); await gate; });
  expect(screen.queryByText("不应展示的旧结果")).toBeNull();
  click("重新提问");
  expect(box).toHaveValue("和上月同期比");
});

it("clears pending tasks across devices while retaining reviewed memories until separately removed", async () => {
  thread = history(message({ cards: [draft()] }), message({ id: "r", status: "running", text: "" }));
  thread.active_request = "pending";
  thread.memories = [{ id: "m1", text: "先说结论" }];
  const actions: unknown[] = [];
  server.use(
    http.post(path + "/clear", async ({ request }) => {
      actions.push(await request.json());
      thread = { ...history(), epoch: "e2", memories: thread.memories };
      return HttpResponse.json(thread);
    }),
    http.post(path + "/memories/m1/remove", async ({ request }) => {
      actions.push(await request.json());
      thread.memories = [];
      return HttpResponse.json(thread);
    }),
  );
  open();
  await textBox();
  click("清空对话");
  expect(screen.getByRole("alertdialog")).toHaveTextContent("已确认的 AI 记忆、已保存的台账和发票记录会保留");
  expect(actions).toHaveLength(0);
  click("确认清空");
  await screen.findByText("今天想核对什么？");
  expect(screen.queryByText("补记 2026-11-12")).toBeNull();
  click("AI 记忆");
  expect(screen.getByText("先说结论")).toBeVisible();
  click("删除记忆");
  click("确认删除记忆");
  await screen.findByText("还没有已确认的记忆。");
  expect(actions).toEqual([{ epoch: "e1" }, { epoch: "e2" }]);
});
