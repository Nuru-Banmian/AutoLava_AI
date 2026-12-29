import { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

import { Application } from "@/App";
import { accountChangeKey } from "@/auth/AuthProvider";
import { currentSessionScope } from "@/auth/sessionScope";
import { analysisRange } from "@/lib/business-record-ranges";
import { storeLocalToday } from "@/lib/user-api";
import { createAppRouter } from "@/router";
import type { components } from "@/api/generated";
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

it("forgets the entry date hint after clearing while preserving the route back to the analysis", async () => {
  open("/analysis?store=1&mode=custom&start=2025-11-03&end=2025-11-12");
  await screen.findByRole("button", { name: "问 AI" }, { timeout: 4000 });
  click("问 AI");
  await textBox();
  expect(button("移除日期范围")).toBeVisible();
  thread = { ...history(), epoch: "new" };
  resume();
  await waitFor(() => expect(screen.queryByRole("button", { name: "移除日期范围" })).toBeNull());
  expect(button("返回经营分析")).toBeVisible();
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

it("shows the accepted question before the regular progress poll while the model is still busy", async () => {
  let finish!: () => void;
  const gate = new Promise<void>(resolve => { finish = resolve; });
  server.use(http.post(path + "/messages", async ({ request }) => {
    const body = await request.json() as Question;
    sent.push(body);
    const question = message({ ...body, id: "q", role: "user" });
    thread = history(question, message({
      request_id: body.request_id, status: "running", text: "", progress: ["正在理解问题"],
    }));
    thread.active_request = body.request_id;
    await gate;
    thread = history(question, message({ request_id: body.request_id, text: "已回复" }));
    return HttpResponse.json(thread);
  }));
  open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "需要时间的提问" } });
  click("发送");
  try {
    await screen.findByText("正在理解问题", { selector: "span" }, { timeout: 1000 });
    expect(screen.getByText("需要时间的提问")).toBeVisible();
    expect(box).toHaveValue("");
    fireEvent.change(box, { target: { value: "下一条草稿" } });
  } finally {
    finish();
  }
  await screen.findByText("已回复");
  expect(box).toHaveValue("下一条草稿");
  expect(sent).toHaveLength(1);
  expect(screen.getAllByText("需要时间的提问")).toHaveLength(1);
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

it("stops a request immediately before the first progress poll", async () => {
  let resolve!: () => void;
  const gate = new Promise<void>(done => { resolve = done; });
  let requested: string | undefined;
  let stopped: string | undefined;
  server.use(
    http.post(path + "/messages", async ({ request }) => {
      requested = (await request.json() as Question).request_id;
      await gate;
      return HttpResponse.json(history(message({ text: "迟来的草稿", cards: [draft()] })));
    }),
    http.post(path + "/stop", async ({ request }) => {
      stopped = (await request.json() as Question).request_id;
      thread = history(message({ request_id: stopped, role: "user", id: "fast", text: "马上停" }),
        message({ request_id: stopped, status: "stopped", text: "其余核对未完成" }));
      return HttpResponse.json(thread);
    }),
  );
  open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "马上停" } });
  click("发送");
  expect(button("停止")).toBeEnabled();
  await waitFor(() => expect(requested).toBeTruthy());
  click("停止");
  await screen.findByText("其余核对未完成");
  expect(stopped).toBeTruthy();
  expect(stopped).toBe(requested);
  await act(async () => { resolve(); await gate; });
  expect(screen.queryByText("迟来的草稿")).toBeNull();
  expect(screen.queryByText("确认保存")).toBeNull();
});

it("stops locally during the login check before any text leaves the tab", async () => {
  open();
  const box = await textBox();
  let resolve!: () => void;
  const gate = new Promise<void>(done => { resolve = done; });
  server.use(http.get("/api/auth/me", async () => {
    await gate;
    return HttpResponse.json({ id: 10, role: "admin", username: "测试", is_owner: false });
  }));
  fireEvent.change(box, { target: { value: "先等等" } });
  click("发送");
  click("停止");
  await screen.findByText(/提问尚未发送/);
  await act(async () => { resolve(); await gate; });
  expect(sent).toEqual([]);
  expect(box).toHaveValue("先等等");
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
  expect(screen.getByRole("alertdialog")).toHaveTextContent("已确认的 AI 记忆、已保存的台账和开票记录会保留");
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

type Decision = components["schemas"]["CardCommand"];

it("edits just the changed field, requires the revised version and never treats a preview as a receipt", async () => {
  const first = draft();
  const second = draft({ id: "draft-2", title: "补记 2026-11-13" });
  first.fields.push({ key: "activity", label: "事件", type: "text", value: "开业", required: false });
  thread = history(message({ cards: [first, second] }));
  const requests: Decision[] = [];
  server.use(http.post(path + "/cards/:card", async ({ request, params }) => {
    const body = await request.json() as Decision;
    requests.push(body);
    const item = params.card === first.id ? first : second;
    if (body.command === "edit") {
      item.lines[0].after = "€570";
      item.fields[0].value = "570";
    } else if (body.command === "skip") item.status = "skipped";
    else {
      item.status = "done";
      item.processed_at = "2026-11-13T09:12:00Z";
      item.result = "营业记录已保存，收入 €570";
    }
    item.version++;
    return HttpResponse.json(thread);
  }));
  const { client } = open();
  const affected = [["dashboard", 1], ["charts", 1], ["ledger", "record", 1], ["database", "records", 1], ["settlement-month", currentSessionScope(), 1]];
  affected.forEach(key => client.setQueryData(key, {}));
  client.setQueryData(["charts", 2], {});
  await textBox();
  const card = within(screen.getByRole("region", { name: first.title }));
  const other = within(screen.getByRole("region", { name: second.title }));
  fireEvent.click(card.getByText("编辑草稿"));
  const amount = card.getByLabelText("营业额");
  fireEvent.change(amount, { target: { value: "5.00" } });
  expect(button("更新预览")).toBeDisabled();
  fireEvent.change(amount, { target: { value: "570" } });
  expect(card.queryByText("确认保存")).toBeNull();
  click("更新预览");
  await card.findByText("€570");
  expect(card.queryByText("系统回执")).toBeNull();
  expect(requests).toEqual([{ epoch: "e1", version: 1, command: "edit", fields: { revenue: "570" } }]);
  fireEvent.click(other.getByText("跳过"));
  await other.findByText("已跳过");
  const submit = card.getByText("确认保存");
  fireEvent.click(submit);
  fireEvent.click(submit);
  await card.findByText("系统回执");
  expect(card.getByText("营业记录已保存，收入 €570")).toBeInTheDocument();
  expect(card.queryByText("确认保存")).toBeNull();
  expect(other.queryByText("系统回执")).toBeNull();
  expect(requests.slice(1)).toEqual([
    { epoch: "e1", version: 1, command: "skip" },
    { epoch: "e1", version: 2, command: "confirm" },
  ]);
  affected.forEach(key => expect(client.getQueryState(key)?.isInvalidated).toBe(true));
  expect(client.getQueryState(["charts", 2])?.isInvalidated).toBe(false);
});

it.each([
  ["ledger_delete", "删除这笔台账", "确认删除", "取消删除"],
  ["ledger_save", "确认清除", "确认清除", "取消变更"],
] as const)("requires independent review and second confirmation for %s", async (kind, start, confirm, cancel) => {
  const item = draft({ kind, fields: [], warning: "将失去原金额和分类明细。", requires_review: true, confirm_label: confirm });
  thread = history(message({ cards: [item] }));
  const decisions: Decision[] = [];
  server.use(http.post(path + "/cards/draft-1", async ({ request }) => {
    const body = await request.json() as Decision;
    decisions.push(body);
    item.version++;
    item.status = body.command === "review_delete" ? "delete_review" : body.command === "skip" ? "skipped" : "done";
    item.result = item.status === "done" ? "已执行" : null;
    return HttpResponse.json(thread);
  }));
  open();
  await textBox();
  click(start);
  const dialog = await screen.findByRole("alertdialog");
  expect(dialog).toHaveTextContent("将失去原金额和分类明细。");
  expect(decisions).toEqual([{ epoch: "e1", command: "review_delete", version: 1 }]);
  fireEvent.click(within(dialog).getByText(cancel));
  await screen.findByText(kind === "ledger_delete" ? "已取消" : "已跳过");
  expect(decisions[1].command).toBe("skip");
  expect(screen.queryByText("系统回执")).toBeNull();
  item.status = "pending";
  item.version++;
  resume();
  await screen.findByText(start);
  click(start);
  const second = await screen.findByRole("alertdialog");
  fireEvent.click(within(second).getByRole("button", { name: confirm }));
  await screen.findByText("已执行");
  expect(decisions.map(body => body.command)).toEqual(["review_delete", "skip", "review_delete", "confirm"]);
  expect(decisions[3].version).toBe(5);
});

it("shows two distinct invoice candidates before a single whole-payment preview", async () => {
  const item = draft({
    kind: "settlement_confirm", title: "开票记录", subtitle: "请选择一笔", confirm_label: "确认到账", lines: [],
    status: "incomplete", fields: [{ key: "record_id", type: "select", label: "候选发票", required: true, value: "",
      options: [31, 32].map(id => ({ label: "开票 #" + id + " 罗马 2026-11 €300 待到账", value: String(id) })) }],
  });
  thread = history(message({ cards: [item] }));
  const calls: Decision[] = [];
  server.use(http.post(path + "/cards/draft-1", async ({ request }) => {
    calls.push(await request.json() as Decision);
    item.status = "pending";
    item.lines = [{ label: "11 月总收入", before: "€8.100", after: "€8.400" }];
    item.version++;
    return HttpResponse.json(thread);
  }));
  open();
  await textBox();
  expect(screen.getAllByRole("radio")).toHaveLength(2);
  expect(button("更新预览")).toBeDisabled();
  fireEvent.click(screen.getByRole("radio", { name: /#32/ }));
  expect(screen.queryByText("确认到账")).toBeNull();
  expect(calls).toHaveLength(0);
  click("更新预览");
  await screen.findByText("€8.400");
  expect(button("确认到账")).toBeEnabled();
  expect(calls).toEqual([{ command: "edit", epoch: "e1", version: 1, fields: { record_id: "32" } }]);
});

it("reconciles a lost confirmation response by reading the receipt without replaying the write", async () => {
  const item = draft();
  thread = history(message({ cards: [item] }));
  let writes = 0;
  server.use(http.post(path + "/cards/draft-1", () => {
    writes++;
    item.status = "done";
    item.version++;
    item.result = "服务器已保存 520 欧元";
    return HttpResponse.error();
  }));
  open();
  await textBox();
  click("确认保存");
  await screen.findByText("服务器已保存 520 欧元");
  expect(screen.queryByText("确认保存")).toBeNull();
  expect(writes).toBe(1);
});

it("blocks a stale invoice or ledger, requeries the preview and displays the new difference", async () => {
  const item = draft();
  thread = history(message({ cards: [item] }));
  const actions: Decision[] = [];
  server.use(http.post(path + "/cards/draft-1", async ({ request }) => {
    const body = await request.json() as Decision;
    actions.push(body);
    item.version++;
    if (body.command === "confirm") {
      item.status = "stale";
      return HttpResponse.json({ detail: "其他设备刚改过原记录" }, { status: 409 });
    }
    item.status = "pending";
    item.lines[0].before = "€410";
    return HttpResponse.json(thread);
  }));
  open();
  await textBox();
  click("确认保存");
  await screen.findByText("需要重新核对");
  expect(screen.queryByText("确认保存")).toBeNull();
  click("重新核对");
  await screen.findByText("€410");
  expect(screen.getByText("€520")).toBeVisible();
  expect(actions[1]).toEqual({ epoch: "e1", version: 2, command: "refresh" });
  expect(button("确认保存")).toBeEnabled();
});

it("does not confuse a recreated ledger or invoice with the one referenced in a snapshot", async () => {
  const date = "2025-11-13";
  thread = history(message({ evidence: [
    { kind: "ledger", label: "原始台账", date, identity: "old" },
    { kind: "settlement", label: "原始发票", month: "2025-11", record_id: 9, identity: "old" },
    { kind: "settlement", label: "缺少身份的发票", month: "2025-11", record_id: 9 },
  ] }));
  server.use(
    http.get("/api/ledger/1/" + date, () => HttpResponse.json({ date, store_id: 1, identity: "new" })),
    http.get("/api/settlements/1/months/2025-11", () => HttpResponse.json({
      records: [{ id: 9, opening_month: "2025-11", identity: "new" }],
    })),
  );
  const { router } = open();
  await textBox();
  click("原始台账");
  await screen.findByText(/这天的记录已删除或变更/);
  click("原始发票");
  await screen.findByText(/这笔开票记录已删除或变更/);
  click("缺少身份的发票");
  await screen.findByText(/这笔开票记录已删除或变更/);
  expect(router.state.location.pathname).toBe("/assistant");
});

it("opens a verified day, returns to the chat and rejects a deletion between the two reads", async () => {
  const record = { store_id: 1, date: "2025-11-12", id: 11, identity: "original", is_open: "营业", daily_revenue: 510 };
  thread = history(message({ evidence: [{ kind: "ledger", date: record.date, identity: record.identity, label: "核对当天" }] }));
  let present = true;
  server.use(
    http.get("/api/ledger/1/" + record.date, () => HttpResponse.json(record)),
    http.get("/api/database/1/records", () => HttpResponse.json({
      items: present ? [record] : [], categories: [], total: present ? 1 : 0,
    })),
  );
  const { router } = open();
  await textBox();
  click("核对当天");
  const detail = await screen.findByRole("region", { name: "2025-11-12 营业记录详情" }, { timeout: 4000 });
  expect(router.state.location.state.assistantEvidence.evidence).not.toHaveProperty("label");
  expect(detail).toHaveTextContent("€510");
  click("返回 AI 助手");
  await textBox();
  present = false;
  click("核对当天");
  await screen.findByText(/这天的记录已删除或变更/);
  expect(screen.queryByText("€510")).toBeNull();
});

it("opens the referenced month, marks the correct one of two otherwise identical invoices, and goes back", async () => {
  thread = history(message({ evidence: [{ kind: "settlement", label: "核对收款", month: "2025-11", record_id: 2, identity: "i2" }] }));
  const bills = [1, 2].map(id => ({
    id, identity: "i" + id, opening_month: "2025-11", amount: 300, company_name: "罗马客户", company_id: 1, status: "pending",
  }));
  server.use(
    http.get("/api/settlements/1", () => HttpResponse.json({ store_id: 1, store_name: shop.name, company_settlement_enabled: true })),
    http.get("/api/settlements/1/companies", () => HttpResponse.json([])),
    http.get("/api/settlements/1/months/2025-11", () => HttpResponse.json({
      opening_month: "2025-11", records: bills, daily_ledger_revenue: 0, confirmed_settlement_income: 0, pending_amount: 600, monthly_total: 0,
    })),
  );
  open();
  await textBox();
  click("核对收款");
  const match = await screen.findByText("助手引用 · #2", {}, { timeout: 4000 });
  expect(screen.getByLabelText("开票月份")).toHaveValue("2025-11");
  expect(match.closest("li")).toHaveAttribute("aria-current", "true");
  expect(screen.getAllByText("罗马客户")).toHaveLength(2);
  click("返回 AI 助手");
  expect(await textBox()).toBeEnabled();
});

it("opens the original invoice page for maintenance without selecting a record", async () => {
  thread = history(message({
    text: "请在发票页面选择开票月份或结算公司后手动办理。",
    evidence: [{ kind: "settlement", label: "打开发票页面", month: "2025-11" }],
  }));
  server.use(
    http.get("/api/settlements/1", () => HttpResponse.json({ store_id: 1, store_name: shop.name, company_settlement_enabled: true })),
    http.get("/api/settlements/1/companies", () => HttpResponse.json([])),
    http.get("/api/settlements/1/months/2025-11", () => HttpResponse.json({
      opening_month: "2025-11", records: [], daily_ledger_revenue: 0, confirmed_settlement_income: 0, pending_amount: 0, monthly_total: 0,
    })),
  );
  open();
  await textBox();
  click("打开发票页面");
  expect(await screen.findByLabelText("开票月份", {}, { timeout: 4000 })).toHaveValue("2025-11");
  expect(await screen.findByRole("form", { name: "登记开票记录" })).toBeVisible();
  expect(screen.queryByText(/助手引用/)).toBeNull();
});

it("loads earlier messages, preserves newer ones and rechecks the history window after an older card decision", async () => {
  const older = draft();
  const recent = Array.from({ length: 40 }, (_, n) => message({
    id: "recent" + n, role: n % 2 ? "assistant" : "user", text: "近期消息 " + n,
  }));
  const latest = { ...history(...recent), has_more: true };
  server.use(
    http.get(path, ({ request }) => {
      const limit = Number(new URL(request.url).searchParams.get("limit"));
      return HttpResponse.json(limit > 40
        ? history(message({ id: "q", role: "user", text: "更早的问题" }), message({ cards: [older] }), ...recent)
        : latest);
    }),
    http.post(path + "/cards/draft-1", () => {
      older.status = "done";
      older.result = "较早的操作也有回执";
      older.version++;
      return HttpResponse.json(latest);
    }),
  );
  open();
  await textBox();
  expect(screen.queryByText("更早的问题")).toBeNull();
  click("加载更早的消息");
  await screen.findByText("更早的问题");
  click("确认保存");
  await screen.findByText("较早的操作也有回执");
  expect(screen.getAllByText("近期消息 39")).toHaveLength(1);
});

it("drops pending text and a delayed server answer when another device clears the conversation", async () => {
  let resolve!: () => void;
  const gate = new Promise<void>(done => { resolve = done; });
  let pending = false;
  server.use(http.post(path + "/messages", async () => {
    pending = true;
    await gate;
    return HttpResponse.json(history(message({ text: "旧的回答", cards: [draft()] })));
  }));
  open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "原对话" } });
  click("发送");
  await waitFor(() => expect(pending).toBe(true));
  thread = { ...history(), epoch: "cleared" };
  resume();
  await waitFor(() => expect(button("发送")).toBeDisabled());
  await act(async () => { resolve(); await gate; });
  expect(screen.queryByText("旧的回答")).toBeNull();
  expect(screen.queryByText("补记 2026-11-12")).toBeNull();
  expect(await textBox()).toHaveValue("");
});

it("uses explicit accept and decline decisions for suggested memories", async () => {
  const memory = draft({
    kind: "memory", title: "建议记忆", fields: [], subtitle: "确认后仅用于本店", lines: [{ label: "内容", after: "先说结论" }],
  });
  thread = history(message({ cards: [memory, { ...memory, id: "m2", title: "另一条建议", lines: [{ label: "内容", after: "先看发票" }] }] }));
  const decisions: Decision[] = [];
  server.use(http.post(path + "/cards/:id", async ({ request, params }) => {
    const body = await request.json() as Decision;
    decisions.push(body);
    const card = thread.messages[0].cards.find(item => item.id === params.id)!;
    card.status = body.command === "confirm" ? "done" : "skipped";
    if (card.status === "done") {
      thread.memories.push({ id: card.id, text: card.lines[0].after });
      card.result = "已记住";
    }
    return HttpResponse.json(thread);
  }));
  open();
  await textBox();
  expect(decisions).toHaveLength(0);
  fireEvent.click(within(screen.getByRole("region", { name: "另一条建议" })).getByText("不记"));
  await screen.findByText("未记住");
  click("记住");
  await screen.findByText("已记住");
  click("AI 记忆");
  expect(screen.getByRole("dialog")).toHaveTextContent("先说结论");
  expect(screen.getByRole("dialog")).not.toHaveTextContent("先看发票");
  expect(decisions.map(d => d.command)).toEqual(["skip", "confirm"]);
});

it("disables only the assistant when no model is available", async () => {
  thread.available = false;
  open();
  expect(await textBox()).toBeDisabled();
  expect(screen.getByText(/AI 助手暂不可用/)).toBeVisible();
  expect(button("发送")).toBeDisabled();
  expect(screen.getByRole("link", { name: "营业记录" })).toHaveAttribute("href", "/database");
  expect(sent).toEqual([]);
});

it("clears the old account's chat, card and input immediately on a cross-tab login or logout", async () => {
  thread = history(message({ text: "旧账号的私密历史", cards: [draft()] }));
  const { router } = open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "旧账号的草稿" } });
  fireEvent(window, new StorageEvent("storage", { key: accountChangeKey, newValue: "10" }));
  expect(box).toHaveValue("旧账号的草稿");
  fireEvent(window, new StorageEvent("storage", { key: accountChangeKey, newValue: "11" }));
  await screen.findByLabelText("用户名", {}, { timeout: 4000 });
  expect(router.state.location.pathname).toBe("/login");
  expect(screen.queryByText("旧账号的私密历史")).toBeNull();
  expect(screen.queryByText("补记 2026-11-12")).toBeNull();
  expect(screen.queryByDisplayValue("旧账号的草稿")).toBeNull();
  expect(sent).toEqual([]);
});

it("rejects another administrator's same-store history even without a storage notification", async () => {
  thread = history(message({ text: "本人历史" }));
  open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "只属于原账号" } });
  thread = {
    ...history(message({ text: "新账号的聊天", cards: [draft()] })),
    owner_id: 11, epoch: "another", memories: [{ id: "private", text: "他人的偏好" }],
  };
  resume();
  await screen.findByLabelText("用户名", {}, { timeout: 4000 });
  expect(screen.queryByText("本人历史")).toBeNull();
  expect(screen.queryByText("新账号的聊天")).toBeNull();
  expect(screen.queryByDisplayValue("只属于原账号")).toBeNull();
  expect(sent).toEqual([]);
});

it("checks the shared login cookie before posting old text, even before the next poll", async () => {
  open();
  const box = await textBox();
  fireEvent.change(box, { target: { value: "只属于原账号" } });
  server.use(http.get("/api/auth/me", () =>
    HttpResponse.json({ id: 11, role: "admin", username: "另一位", is_owner: false })));
  click("发送");
  await screen.findByLabelText("用户名", {}, { timeout: 4000 });
  expect(sent).toEqual([]);
  expect(screen.queryByDisplayValue("只属于原账号")).toBeNull();
});
