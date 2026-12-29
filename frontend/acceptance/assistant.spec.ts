import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const password = "ci-acceptance-password";
const day = "2025-11-12";

async function fixtures(request: APIRequestContext, pendingAmount = 300) {
  const session = await request.post("/api/auth/login", { data: { username: "ci-owner", password } });
  expect(session.ok()).toBe(true);
  const shop = await request.post("/api/admin/stores", { data: {
    name: "查账验收-" + randomUUID().slice(0, 8), address: "Rome", latitude: "41.9", longitude: "12.5",
  } });
  expect(shop.ok()).toBe(true);
  const id: number = (await shop.json()).id;
  for (const feature of ["wash-count", "company-settlement"]) {
    const response = await request.patch("/api/admin/stores/" + id, { data: feature === "wash-count"
      ? { wash_count_enabled: false } : { company_settlement_enabled: true } });
    expect(response.ok()).toBe(true);
  }
  const username = "assistant-" + randomUUID().slice(0, 9);
  const user = await request.post("/api/admin/users", { data: {
    username, password, role: "admin", store_ids: [id],
  } });
  expect(user.ok()).toBe(true);
  const path = "/api/ledger/" + id + "/";
  for (const [date, amount] of [
    ["2025-10-01", 7800], ["2025-11-01", 7600], [day, null], ["2025-11-13", null],
    ["2025-12-29", 290],
  ] as const) {
    const config = await request.get(path + date + "/form-config");
    const saved = await request.put(path + date, { data: {
      expected_identity: null, expected_revision: null, daily_revenue: amount,
      expected_config_revision: (await config.json()).config_revision,
      is_open: amount === null ? "未统计" : "营业",
    } });
    expect(saved.status()).toBe(201);
  }
  const settlement = "/api/settlements/" + id;
  const registered = await request.post(settlement + "/companies", { data: { name: "已结算公司" } });
  const registeredId = (await registered.json()).id;
  for (const [opening_month, amount] of [["2025-10", 1200], ["2025-11", 500]] as const) {
    const created = await request.post(settlement + "/records", { data: {
      company_id: registeredId, opening_month, amount,
    } });
    expect(created.status()).toBe(201);
    const record = await created.json();
    const paid = await request.post(settlement + "/records/" + record.id + "/confirm", {
      data: { revision: record.revision },
    });
    expect(paid.ok()).toBe(true);
  }
  const company = await request.post(settlement + "/companies", { data: { name: "测试公司" } });
  const invoice = await request.post(settlement + "/records", { data: {
    company_id: (await company.json()).id, opening_month: "2025-11", amount: pendingAmount,
  } });
  expect(invoice.status()).toBe(201);
  return { username, id, path, settlement };
}

async function login(page: Page, username: string) {
  await page.goto("/login");
  await page.getByLabel("用户名", { exact: true }).fill(username);
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("heading", { name: "记账工作台" })).toBeVisible();
}

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });

async function ask(page: Page, text: string) {
  await page.getByLabel("提问", { exact: true }).fill(text);
  await button(page, "发送").click();
}

async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
}

test("模型根据门店当地时间回答星期，刷新后仍可查看", async ({ page, request }) => {
  const { username } = await fixtures(request);
  await login(page, username);
  await button(page, "问 AI").click();
  await page.getByLabel("提问", { exact: true }).fill("今天是星期几？");
  const answer = page.locator("strong").filter({ hasText: /^星期[一二三四五六日]$/ });
  await test.step("点击发送到显示星期", async () => {
    await button(page, "发送").click();
    await answer.waitFor({ state: "visible" });
  });
  await expect(page.getByLabel("提问", { exact: true })).toHaveValue("");
  await expect(page.getByText("查看核对过程", { exact: true })).toHaveCount(0);
  await expect(page.getByText(/AI 回复仅供参考/)).toHaveCount(0);
  await page.reload();
  await expect(answer).toHaveCount(1);
  await expect(answer).toBeVisible();
  await fits(page);
});

test("简答突出金额和未录入日期，保留明细、核对入口和 Markdown", async ({ page, request }) => {
  const { username } = await fixtures(request);
  await login(page, username);
  await button(page, "问 AI").click();
  await ask(page, "12 月 28 至 29 日收入多少");
  const answer = page.getByRole("article", { name: "AI 回复" }).first();
  await expect(answer.locator("strong").filter({ hasText: "€290" })).toBeVisible();
  await expect(answer.locator("strong").filter({ hasText: "12 月 28 日未录入" })).toBeVisible();
  await expect(answer.getByText(/经营日均台账营业额 €290/)).not.toBeVisible();
  await fits(page);
  await expect(answer.getByText("2025-12-28 未录入", { exact: true })).not.toBeVisible();
  await answer.getByText("查看依据", { exact: true }).click();
  await expect(answer.getByText(/经营日均台账营业额 €290/)).toBeVisible();
  await answer.getByText("查看依据", { exact: true }).click();
  await ask(page, "给我整理桌面的建议");
  await expect(page.locator("strong").filter({ hasText: "清空桌面" })).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: "工具归位" })).toBeVisible();
  await page.reload();
  await expect(answer.locator("strong").filter({ hasText: "€290" })).toBeVisible();
  await answer.getByText("查看依据", { exact: true }).click();
  await button(page, "2025-12-28 未录入").click();
  await expect(page).toHaveURL(/database\?.*date=2025-12-28/);
  await fits(page);
});

test("追问原因时展示模型的新增解释，核算明细仍能单独展开", async ({ page, request }) => {
  const { username } = await fixtures(request);
  await login(page, username);
  await button(page, "问 AI").click();
  await ask(page, "比较这两个月");
  await expect(page.locator("strong").filter({ hasText: "少了 €900" })).toBeVisible();
  await ask(page, "为什么？");
  const why = page.getByRole("article", { name: "AI 回复" }).last();
  await expect(why.locator("strong").filter({ hasText: "结算 -700 欧" })).toBeVisible();
  await expect(why.locator(".assistant-markdown").first()).not.toContainText("少了 €900");
  await expect(why.getByText("这里对比的是已录入的收入。")).toBeHidden();
  await why.getByText("查看依据", { exact: true }).click();
  await expect(why.getByText("这里对比的是已录入的收入。")).toBeInViewport();
  await expect(why.getByText(/总收入差额 −€900/)).toBeVisible();
  await fits(page);
});

test("两端在同一段对话中查账、修改草稿、提交、复查和独立清空记忆", async ({
  page, request, browser, baseURL,
}) => {
  test.setTimeout(60_000);
  const { username, path, settlement } = await fixtures(request, 400);
  await login(page, username);
  await page.getByRole("link", { name: "经营分析", exact: true }).click();
  await page.getByLabel("月份", { exact: true }).fill("2025-11");
  await button(page, "问 AI").click();
  await expect(page.getByText("2025-11-01 至 2025-11-30", { exact: true })).toBeVisible();
  await expect(page.getByText("今天想核对什么？")).toBeVisible();
  await button(page, "本月收入怎么构成").click();
  await expect(page.getByLabel("提问", { exact: true })).toHaveValue("本月收入怎么构成");
  await ask(page, "比较这两个月");
  await expect(page.locator("strong").filter({ hasText: "少了 €900" })).toBeVisible();
  await expect(page.locator(".assistant-markdown").getByText(/建议先核对未统计日期/)).toHaveCount(0);
  await page.getByText("查看依据", { exact: true }).click();
  await expect(page.getByText(/未统计日期为 2025-11-12、2025-11-13/)).toBeVisible();
  const chart = page.getByRole("slider", { name: "收入对比" });
  await expect(chart).toHaveAttribute("aria-valuetext", /总收入 €8\.100，台账营业额 €7\.600，已确认结算 €500/);
  await button(page, "上一个数据点").click();
  await expect(chart).toHaveAttribute("aria-valuetext", /总收入 €9\.000，台账营业额 €7\.800，已确认结算 €1\.200/);
  await button(page, "2025-11-12 未统计").click();
  await expect(page).toHaveURL(/\/database\?date=2025-11-12$/);
  if (page.viewportSize()!.width >= 1024) {
    await expect(page.getByRole("row", { name: /2025年11月12日 .*未统计/, selected: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: /2025年11月12日/ })).toBeVisible();
  } else {
    await expect(page.getByRole("region", { name: "2025-11-12 营业记录详情" })).toBeVisible();
  }
  await button(page, "返回 AI 助手").click();
  await button(page, "返回经营分析").click();
  await expect(page.getByLabel("月份", { exact: true })).toHaveValue("2025-11");
  await button(page, "问 AI").click();
  await expect(chart).toHaveAttribute("aria-valuetext", /总收入 €8\.100/);
  await fits(page);
  await ask(page, "12 号改成 510 欧");
  await button(page, "编辑草稿").click();
  await page.getByLabel("当日营业额", { exact: true }).fill("520");
  await button(page, "更新预览").click();
  await expect(button(page, "确认保存")).toBeVisible();
  expect((await (await request.get(path + day)).json()).is_open).toBe("未统计");
  const other = await browser.newPage({ baseURL, viewport: { width: 320, height: 750 } });
  try {
    await login(other, username);
    await button(other, "问 AI").click();
    await expect(other.locator("strong").filter({ hasText: "少了 €900" })).toBeVisible();
    await fits(other);
    await button(other, "确认保存").click();
    await expect(other.getByText(/每日台账已修改/)).toBeVisible();
    await expect(page.getByText(/每日台账已修改/)).toBeVisible({ timeout: 15_000 });
    expect((await (await request.get(path + day)).json()).daily_revenue).toBe(520);
    expect((await (await request.get(path + "2025-11-13")).json()).is_open).toBe("未统计");
    const month = await (await request.get(settlement + "/months/2025-11")).json();
    expect(month).toMatchObject({
      pending_amount: 400, daily_ledger_revenue: 8120, confirmed_settlement_income: 500,
    });
    await ask(page, "现在差多少");
    await expect(page.locator("strong").filter({ hasText: "少了 €380" })).toBeVisible();
    await expect(chart.first()).toHaveAttribute("aria-valuetext", /总收入 €8\.100/);
    await expect(chart.last()).toHaveAttribute("aria-valuetext", /总收入 €8\.620/);
    await ask(page, "记住我的偏好");
    await button(page, "记住").click();
    await expect(page.getByText("已记住。", { exact: true })).toBeVisible();
    await button(page, "清空对话").click();
    await button(page, "确认清空").click();
    await expect(other.getByText("今天想核对什么？")).toBeVisible({ timeout: 15_000 });
    await button(other, "AI 记忆").click();
    await expect(other.getByText("回答时先给结论")).toBeVisible();
    await button(other, "删除记忆").click();
    await button(other, "确认删除记忆").click();
    await expect(other.getByText("还没有已确认的记忆。")).toBeVisible();
  } finally {
    await other.close();
  }
});

test("到账与撤销、停止回答和单笔删除再次确认", async ({ page, request }) => {
  const { username, settlement, path } = await fixtures(request);
  await login(page, username);
  await button(page, "问 AI").click();
  await ask(page, "等一下");
  await button(page, "停止").click();
  await expect(page.getByText(/已停止本次回答/)).toBeVisible();
  const pending = async () => (await (await request.get(settlement + "/months/2025-11")).json()).pending_amount;
  await ask(page, "确认测试公司到账");
  await expect(button(page, "确认整笔到账")).toBeVisible();
  expect(await pending()).toBe(300);
  await button(page, "确认整笔到账").click();
  await expect.poll(pending).toBe(0);
  await ask(page, "撤销测试公司到账");
  await button(page, "撤销到账确认").click();
  await expect.poll(pending).toBe(300);
  await ask(page, "删除 12 号的台账");
  await button(page, "删除这笔台账").click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toBeVisible();
  expect((await request.get(path + day)).status()).toBe(200);
  await dialog.getByRole("button", { name: "取消删除", exact: true }).click();
  await expect(page.getByText("已取消", { exact: true })).toBeVisible();
  expect((await request.get(path + day)).status()).toBe(200);
  await ask(page, "删除 12 号的台账");
  await button(page, "删除这笔台账").click();
  await dialog.getByRole("button", { name: "确认删除", exact: true }).click();
  await expect.poll(async () => (await request.get(path + day)).status()).toBe(404);
  await fits(page);
});

test("同一浏览器的登录账号变化时拦截未发出的内容和旧草稿", async ({ page, request }) => {
  const { username, id, path } = await fixtures(request);
  const secondAdmin = "second-" + randomUUID().slice(0, 8);
  const created = await request.post("/api/admin/users", { data: {
    username: secondAdmin, password, role: "admin", store_ids: [id],
  } });
  expect(created.ok()).toBe(true);
  await login(page, username);
  await button(page, "问 AI").click();
  await ask(page, "12 号改成 510 欧");
  await expect(button(page, "确认保存")).toBeVisible();
  await page.getByLabel("提问", { exact: true }).fill("原账号的未发送内容");

  // A second tab shares the cookie, even when storage notifications are unavailable.
  const other = await page.context().newPage();
  const switched = await other.request.post("/api/auth/login", { data: { username: secondAdmin, password } });
  expect(switched.ok()).toBe(true);
  const outgoing: string[] = [];
  page.on("request", req => {
    if (req.method() === "POST" && req.url().includes("/api/assistant/")) outgoing.push(req.url());
  });
  await button(page, "发送").click();
  await expect(page.getByLabel("提问", { exact: true })).toHaveCount(0);
  await expect(button(page, "确认保存")).toHaveCount(0);
  expect(outgoing).toEqual([]);
  const own = await other.request.get("/api/assistant/" + id);
  expect(own.ok()).toBe(true);
  expect((await own.json()).messages).toEqual([]);
  expect((await (await request.get(path + day)).json()).is_open).toBe("未统计");
  await other.close();
});
