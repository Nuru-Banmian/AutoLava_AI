import { expect, test, type Page } from "@playwright/test";

type Capture = {
  incomePublish?: unknown;
  createdUser?: unknown;
  updatedUser?: unknown;
  createdStore?: unknown;
  updatedStore?: unknown;
};

const store = { id: 1, name: "Roma", address: "Roma, Italia", latitude: "41.9", longitude: "12.5", timezone: "Europe/Rome", is_active: true, company_settlement_enabled: false, wash_count_enabled: true };
const alternateStore = { id: 2, name: "Milano Nord", address: "Milano, Italia", latitude: "45.4642", longitude: "9.19", timezone: "Europe/Rome", is_active: true, wash_count_enabled: true };

async function mockAdminApi(
  page: Page,
  capture: Capture,
  { isOwner = true, role = "admin" }: { isOwner?: boolean; role?: "admin" | "user" } = {},
) {
  let authenticated = false;
  let databaseBackupRequests = 0;
  let users: unknown[] = [];
  let companySettlementEnabled = false;
  let washCountEnabled = true;
  let accessibleStoresFailed = false;
  let accessibleStoreFailures = 0;
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "geolocation", {
      configurable: true,
      value: {
        getCurrentPosition(success: PositionCallback) {
          success({ coords: { latitude: 41.9, longitude: 12.5 } } as GeolocationPosition);
        },
      },
    });
  });
  await page.route("https://tile.openstreetmap.org/**", (route) => route.fulfill({ status: 204, body: "" }));
  await page.route(/^http:\/\/127\.0\.0\.1:4173\/api\//, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const json = (value: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(value) });

    if (path === "/api/auth/me") return authenticated ? json({ id: 1, username: "administrator", role, is_owner: isOwner }) : json({ detail: "Authentication required" }, 401);
    if (path === "/api/auth/login" && request.method() === "POST") { authenticated = true; return json({ id: 1, username: "administrator", role, is_owner: isOwner }); }
    if (path === "/api/stores/accessible") {
      if (accessibleStoresFailed) {
        accessibleStoreFailures += 1;
        return json({ detail: "Stores unavailable" }, 500);
      }
      return json([{ ...store, company_settlement_enabled: companySettlementEnabled, wash_count_enabled: washCountEnabled }, alternateStore]);
    }
    if (path === "/api/admin/stores" && request.method() === "GET") {
      return json([{ ...store, company_settlement_enabled: companySettlementEnabled, wash_count_enabled: washCountEnabled }]);
    }
    if (path === "/api/admin/users" && request.method() === "GET") return json(users);
    if (path === "/api/admin/users" && request.method() === "POST") {
      capture.createdUser = request.postDataJSON();
      users = [{ id: 2, ...(capture.createdUser as object), is_active: true }];
      return json(users[0], 201);
    }
    if (path === "/api/admin/users/2" && request.method() === "PATCH") {
      capture.updatedUser = request.postDataJSON();
      users = users.map((user) => ({ ...(user as object), ...(capture.updatedUser as object) }));
      return json(users[0]);
    }
    if (path === "/api/admin/alerts") return json([]);
    if (path === "/api/admin/diagnostics") return role === "admin" ? json({ latest_valid_local_backup_at: null, local_snapshot: "no_valid_backup", offsite_copy: "not_configured", isolated_restore: "not_verified", latest_tasks: { weather_refresh: null, sqlite_backup: null } }) : json({ detail: "Administrator access required" }, 403);
    if (path === "/api/admin/task-logs") return json([{ id: 1, store_id: 1, task_type: "weather", status: "success", message: null, retry_count: 0, started_at: "2026-07-16T08:00:00Z", finished_at: "2026-07-16T08:05:00Z", created_at: "2026-07-16T08:00:00Z" }]);
    if (path === "/api/admin/database-backup") {
      databaseBackupRequests += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/vnd.sqlite3",
        headers: {
          "Content-Disposition": 'attachment; filename="autolava-backup-20260723-210000.sqlite3"',
          "Cache-Control": "no-store",
        },
        body: "sqlite-snapshot",
      });
    }
    if (/^\/api\/dashboard\/\d+$/.test(path)) return json([{ card_type: "today", state: "recorded", revenue: 100, weather: "晴", weekday: null, temperature_max: null, temperature_min: null, precipitation: null, hint: null, generated_at: "2026-07-16T08:30:00Z" }]);
    if (path === "/api/income-config/1/current") return json({ store_id: 1, enabled: true, formula: "营业额 = 现金", items: [{ id: 1, store_id: 1, name: "现金", include_in_total: true, is_active: true, sort_order: 0, archived_at: null }] });
    if (path === "/api/admin/income-categories") return json([{ id: 1, store_id: 1, name: "现金", include_in_total: true, is_active: true, sort_order: 0, archived_at: null }]);
    if (path === "/api/admin/stores/1/income-config" && request.method() === "PUT") {
      capture.incomePublish = request.postDataJSON();
      return json({ store_id: 1, enabled: true, formula: "营业额 = 现金 + 其他", items: [
        { id: 1, store_id: 1, name: "现金", include_in_total: true, is_active: true, sort_order: 0, archived_at: null },
        { id: 2, store_id: 1, name: "其他", include_in_total: true, is_active: true, sort_order: 1, archived_at: null },
      ] });
    }
    if (path === "/api/admin/stores/1" && request.method() === "PATCH") {
      capture.updatedStore = request.postDataJSON();
      const update = capture.updatedStore as { company_settlement_enabled?: boolean; wash_count_enabled?: boolean };
      if (typeof update.company_settlement_enabled === "boolean") {
        companySettlementEnabled = update.company_settlement_enabled;
      }
      if (typeof update.wash_count_enabled === "boolean") {
        washCountEnabled = update.wash_count_enabled;
      }
      return json({ ...store, company_settlement_enabled: companySettlementEnabled, wash_count_enabled: washCountEnabled, ...update });
    }
    if (path === "/api/admin/stores/geocode") return json([{ name: "Milano", country: "Italia", latitude: 45.4642, longitude: 9.19, timezone: "Europe/Rome" }]);
    if (path === "/api/admin/stores/timezone") return json({ timezone: "Europe/Rome" });
    if (path === "/api/admin/stores" && request.method() === "POST") {
      capture.createdStore = request.postDataJSON();
      return json({ id: 2, ...(capture.createdStore as object), is_active: true }, 201);
    }
    return json({ detail: `unmocked ${request.method()} ${path}` }, 500);
  });
  return {
    failAccessibleStores: () => { accessibleStoresFailed = true; },
    accessibleStoreFailures: () => accessibleStoreFailures,
    databaseBackupRequests: () => databaseBackupRequests,
  };
}

test("final administrator confirms the sensitive database backup download", async ({ page }) => {
  const api = await mockAdminApi(page, {});
  await page.goto("/login");
  await page.getByLabel("用户名").fill("administrator");
  await page.getByLabel("密码", { exact: true }).fill("password-123");
  await page.getByRole("button", { name: "登录" }).click();
  await page.goto("/admin?tab=status");
  await expect(page.getByText("无有效备份")).toBeVisible();
  await expect(page.getByText("未配置")).toBeVisible();
  await expect(page.getByText("未验证")).toBeVisible();

  await page.getByRole("button", { name: "下载数据库备份" }).click();
  const dialog = page.getByRole("alertdialog", { name: "下载完整数据库备份？" });
  await expect(dialog).toContainText("经营数据");
  await expect(dialog).toContainText("账号信息");
  await expect(dialog).toContainText("密码哈希");
  await expect(dialog.locator('input[type="password"]')).toHaveCount(0);
  await dialog.getByRole("button", { name: "取消" }).click();
  expect(api.databaseBackupRequests()).toBe(0);

  await page.getByRole("button", { name: "下载数据库备份" }).click();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "确认并下载" }).click();
  const download = await downloadPromise;

  expect(download.suggestedFilename()).toBe(
    "autolava-backup-20260723-210000.sqlite3",
  );
  expect(api.databaseBackupRequests()).toBe(1);
});

test("ordinary user cannot open the administrator diagnostics page", async ({ page }) => {
  await mockAdminApi(page, {}, { role: "user", isOwner: false });
  await page.goto("/login");
  await page.getByLabel("用户名").fill("operator");
  await page.getByLabel("密码", { exact: true }).fill("password-123");
  await page.getByRole("button", { name: "登录" }).click();
  await page.goto("/admin?tab=status");
  await expect(page.getByText("最近有效本地备份")).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "系统状态" })).toHaveCount(0);
});

test("ordinary administrator cannot see the database backup entry", async ({ page }) => {
  await mockAdminApi(page, {}, { isOwner: false });
  await page.goto("/login");
  await page.getByLabel("用户名").fill("administrator");
  await page.getByLabel("密码", { exact: true }).fill("password-123");
  await page.getByRole("button", { name: "登录" }).click();
  await page.goto("/admin?tab=status");

  await expect(page.getByRole("heading", { name: "系统管理" })).toBeVisible();
  await expect(page.getByRole("button", { name: "下载数据库备份" })).toHaveCount(0);
});

test("owner configures shared-store income, a user membership, and a mapped store", async ({ page }) => {
  const capture: Capture = {};
  await mockAdminApi(page, capture);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login");
  await page.getByLabel("用户名").fill("administrator");
  await page.getByLabel("密码", { exact: true }).fill("password-123");
  await page.getByRole("button", { name: "登录" }).click();
  await page.goto("/");
  const preAdminStorePicker = page.getByTestId("desktop-store-picker").getByRole("combobox", { name: "门店" });
  await expect(preAdminStorePicker).toHaveValue("1");
  await preAdminStorePicker.selectOption("2");
  await expect(preAdminStorePicker).toHaveValue("2");
  await page.goto("/admin");

  await expect(page.getByRole("combobox", { name: "门店" })).toHaveCount(0);
  await expect(page.getByText("门店加载失败，请重试")).toHaveCount(0);
  await expect(page.getByRole("tab")).toHaveText([
    "门店与收入", "用户与权限", "系统状态",
  ]);
  await expect(page.getByRole("tab", { name: "门店与收入" })).toHaveAttribute("aria-selected", "true");
  await page.getByRole("tab", { name: "用户与权限" }).click();
  await expect(page).toHaveURL(/\/admin\?tab=users$/);
  await page.getByRole("tab", { name: "系统状态" }).click();
  await expect(page).toHaveURL(/\/admin\?tab=status$/);
  await expect(page.getByText("运行状态")).toBeVisible();
  await page.getByRole("tab", { name: "门店与收入" }).click();
  await expect(page).toHaveURL(/\/admin$/);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId("mobile-store-picker")).toHaveCount(0);
  await expect(page.getByTestId("desktop-store-picker")).toHaveCount(0);
  await page.setViewportSize({ width: 1280, height: 900 });
  const directory = page.getByRole("complementary", { name: "门店列表" });
  await directory.getByRole("button", { name: store.name, exact: true }).click();
  await expect(directory).not.toContainText(store.address);
  const storeDetails = page.getByRole("region", { name: "门店资料" });
  await expect(storeDetails.getByText(store.address, { exact: true })).toBeVisible();
  const incomeItems = page.getByRole("region", { name: "收入项目" });
  await expect(storeDetails.getByRole("button", { name: "保存", exact: true })).toBeVisible();
  await expect(incomeItems.getByRole("button", { name: "保存", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "保存门店资料" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "保存并发布" })).toHaveCount(0);
  const settlementToggle = storeDetails.getByLabel("为此门店启用发票功能");
  await settlementToggle.click();
  await expect.poll(() => capture.updatedStore).toMatchObject({ company_settlement_enabled: true });
  await expect(settlementToggle).toBeChecked();
  const washCountToggle = storeDetails.getByLabel("为此门店记录洗车数量");
  await expect(washCountToggle).toBeChecked();
  await washCountToggle.click();
  await expect.poll(() => capture.updatedStore).toMatchObject({ wash_count_enabled: false });
  await expect(washCountToggle).not.toBeChecked();
  await storeDetails.getByLabel("门店名称 Roma").fill("Roma Centro");
  await storeDetails.getByRole("button", { name: "保存", exact: true }).click();
  await expect.poll(() => capture.updatedStore).toMatchObject({ name: "Roma Centro", address: "Roma, Italia" });
  await page.getByLabel("新收入项目名称").fill("其他");
  await page.getByRole("button", { name: "添加收入项目" }).click();
  await incomeItems.getByRole("button", { name: "保存", exact: true }).click();
  await expect.poll(() => capture.incomePublish).toMatchObject({ enabled: true, items: [{ name: "现金" }, { name: "其他" }] });

  await page.getByRole("tab", { name: "用户与权限" }).click();
  await page.getByRole("button", { name: "新建用户" }).click();
  const newUserEditor = page.getByRole("heading", { name: "新建用户" }).locator("..");
  await newUserEditor.getByLabel("用户名").fill("operator");
  await newUserEditor.getByLabel("初始密码").fill("operator-123");
  await newUserEditor.getByLabel("管理归属").selectOption("1");
  await newUserEditor.getByLabel("Roma").check();
  await newUserEditor.getByRole("button", { name: "添加用户" }).click();
  await expect.poll(() => capture.createdUser).toEqual({ username: "operator", password: "operator-123", role: "user", store_ids: [1], manager_id: 1, editor_ids: [] });
  await expect(page.getByRole("heading", { name: "编辑 operator" })).toBeVisible();
  const editUserEditor = page.getByRole("heading", { name: "编辑 operator" }).locator("..");
  const userActions = page.getByTestId("user-editor-actions");
  await expect(userActions.getByRole("button")).toHaveText(["永久删除", "保存用户"]);
  await expect(userActions.getByRole("button", { name: "永久删除" })).toBeVisible();
  const actionPositions = await userActions.getByRole("button").evaluateAll((buttons) => buttons.map((button) => button.getBoundingClientRect().left));
  expect(actionPositions[1]).toBeGreaterThan(actionPositions[0]);
  await expect(page.getByText("门店成员", { exact: true })).toHaveCount(0);
  await expect(page.getByText("用户操作历史", { exact: true })).toHaveCount(0);
  await expect(page.getByText("普通用户看不到管理中心", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "危险操作" })).toHaveCount(0);
  await expect(page.getByText(/该用户有历史记录.*永久删除/)).toHaveCount(0);
  await editUserEditor.getByLabel("重置密码（可选）").fill("operator-reset");
  await editUserEditor.getByRole("button", { name: "保存用户" }).click();
  await expect.poll(() => capture.updatedUser).toEqual({ role: "user", is_active: true, store_ids: [1], manager_id: 1, editor_ids: [], password: "operator-reset" });
  await editUserEditor.getByLabel("账号启用").uncheck();
  await page.getByRole("tab", { name: "门店与收入" }).click();
  const unsavedChanges = page.getByRole("alertdialog", { name: "放弃未保存的修改？" });
  await expect(unsavedChanges).toBeVisible();
  await unsavedChanges.getByRole("button", { name: "放弃修改" }).click();

  await expect(page.getByLabel("纬度")).toHaveCount(0);
  await expect(page.getByLabel("经度")).toHaveCount(0);
  await page.getByRole("button", { name: "新建门店" }).click();
  await page.getByLabel("门店名称", { exact: true }).fill("Milano");
  await page.getByRole("button", { name: "打开地图选择" }).click();
  await page.getByLabel("搜索城市、区域或地点").fill("Milano");
  await page.getByRole("button", { name: "搜索", exact: true }).click();
  await page.getByRole("button", { name: "Milano, Italia" }).click();
  await page.getByRole("button", { name: "确认位置" }).click();
  await page.getByRole("button", { name: "添加门店" }).click();
  await expect.poll(() => capture.createdStore).toEqual({ name: "Milano", address: "Milano, Italia", latitude: 45.4642, longitude: 9.19, timezone: "Europe/Rome" });
  await page.goto("/");
  const globalStorePicker = page.getByTestId("desktop-store-picker").getByRole("combobox", { name: "门店" });
  await expect(globalStorePicker).toBeVisible();
  await expect(globalStorePicker.locator("option:checked")).toHaveText("Milano Nord");
});

test("income controls stay in one row and wide screens show both store panels", async ({ page }) => {
  await mockAdminApi(page, {});
  await page.goto("/login");
  await page.getByLabel("用户名").fill("administrator");
  await page.getByLabel("密码", { exact: true }).fill("password-123");
  await page.getByRole("button", { name: "登录" }).click();
  await page.goto("/admin");
  const income = page.getByRole("region", { name: "收入项目" });
  const details = page.getByRole("region", { name: "门店资料" });
  const row = income.getByRole("listitem").filter({ has: page.getByLabel("项目名称 现金") });
  await expect(row).toBeVisible();
  for (const width of [1440, 1280, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    const [a, b, r] = await Promise.all([income.boundingBox(), details.boundingBox(), row.boundingBox()]);
    expect(r!.height).toBeLessThanOrEqual(56);
    if (width >= 1280) {
      expect(a!.x + a!.width).toBeLessThan(b!.x);
      expect(a!.y).toBeCloseTo(b!.y, 0);
    } else {
      expect(a!.y + a!.height).toBeLessThanOrEqual(b!.y);
    }
    const controls = await row.locator("input, button").evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect()));
    expect(controls).toHaveLength(5);
    for (const [index, box] of controls.entries()) {
      expect(box.width).toBeGreaterThan(0);
      if (index) expect(box.left).toBeGreaterThanOrEqual(controls[index - 1].right);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  const before = (await details.boundingBox())!;
  for (let i = 0; i < 6; i++) {
    await income.getByLabel("新收入项目名称").fill("新增项目 " + i);
    await income.getByRole("button", { name: "添加收入项目" }).click();
  }
  const after = (await details.boundingBox())!;
  expect((await income.boundingBox())!.height).toBeGreaterThan(after.height);
  expect(after.height).toBe(before.height);
  expect(after.y).toBe(before.y);
});

test("store and user creation stays attached to each list across admin breakpoints", async ({ page }) => {
  await mockAdminApi(page, {});
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login");
  await page.getByLabel("用户名").fill("administrator");
  await page.getByLabel("密码", { exact: true }).fill("password-123");
  await page.getByRole("button", { name: "登录" }).click();
  await page.goto("/admin");

  for (const view of [
    { tab: "门店与收入", toolbar: "门店列表操作", list: "门店列表", button: "新建门店", heading: "新建门店" },
    { tab: "用户与权限", toolbar: "用户列表操作", list: "用户列表", button: "新建用户", heading: "新建用户" },
  ]) {
    await page.getByRole("tab", { name: view.tab }).click();
    const toolbar = page.getByRole("toolbar", { name: view.toolbar });
    const list = page.getByRole("complementary", { name: view.list });
    const button = toolbar.getByRole("button", { name: view.button });
    await expect(toolbar).toBeVisible();
    await expect(list).toBeVisible();
    await button.focus();
    await expect(button).toBeFocused();
    const [toolbarBox, listBox] = await Promise.all([toolbar.boundingBox(), list.boundingBox()]);
    expect(toolbarBox).not.toBeNull();
    expect(listBox).not.toBeNull();
    expect(Math.abs(toolbarBox!.x - listBox!.x)).toBeLessThanOrEqual(1);
    expect(toolbarBox!.y + toolbarBox!.height).toBeLessThanOrEqual(listBox!.y);
    await button.click();
    await expect(page.getByRole("heading", { name: view.heading })).toBeVisible();
  }

  for (const width of [390, 320, 768]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/admin");
    for (const view of [
      { tab: "门店与收入", toolbar: "门店列表操作", selector: "门店", button: "新建门店", heading: "新建门店" },
      { tab: "用户与权限", toolbar: "用户列表操作", selector: "用户", button: "新建用户", heading: "新建用户" },
    ]) {
      await page.getByRole("tab", { name: view.tab }).click();
      const toolbar = page.getByRole("toolbar", { name: view.toolbar });
      const selector = toolbar.getByRole("combobox", { name: view.selector });
      const button = toolbar.getByRole("button", { name: view.button });
      const [selectorBox, buttonBox] = await Promise.all([selector.boundingBox(), button.boundingBox()]);
      expect(selectorBox).not.toBeNull();
      expect(buttonBox).not.toBeNull();
      expect(Math.abs(selectorBox!.y - buttonBox!.y)).toBeLessThanOrEqual(1);
      await button.click();
      await expect(page.getByRole("heading", { name: view.heading })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    }
  }
});

test("admin keeps a failed global store load hidden until the user leaves", async ({ page }) => {
  const api = await mockAdminApi(page, {});
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login");
  await page.getByLabel("用户名").fill("administrator");
  await page.getByLabel("密码", { exact: true }).fill("password-123");
  await page.getByRole("button", { name: "登录" }).click();
  await page.goto("/admin");

  api.failAccessibleStores();
  await page.reload();
  await expect.poll(api.accessibleStoreFailures, { timeout: 15_000 }).toBe(4);
  await expect(page.getByRole("heading", { name: "系统管理" })).toBeVisible();
  await expect(page.getByText("门店加载失败，请重试")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "重试门店" })).toHaveCount(0);

  await page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name: "首页" }).click();
  await expect(page.getByText("门店加载失败，请重试")).toBeVisible();
  await expect(page.getByRole("button", { name: "重试门店" })).toBeVisible();
});
