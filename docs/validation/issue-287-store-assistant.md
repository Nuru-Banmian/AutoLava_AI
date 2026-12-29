# 门店 AI 助手本地验收

[总需求 #287](https://github.com/Nuru-Banmian/AutoLava_AI/issues/287) 定义了 10 项工作和 A01–A18 验收场景。下表沿用原编号，方便按功能复核。编号仅用于本地清单。

## 先试用虚构门店

在仓库根目录用 PowerShell 准备依赖和生产前端。首次运行需要 Python 3.12 或更高版本、uv、Node.js 22 和 npm。当前目录已经具备这些依赖和构建产物时，可直接进入 `backend` 运行下方的试用命令。

```powershell
Set-Location frontend
npm ci
npm run build
Set-Location ../backend
uv sync --frozen --extra dev
```

### 离线演示

```powershell
.\.venv\Scripts\python.exe -m acceptance.assistant_sandbox
```

在本机打开 [试用门店](http://127.0.0.1:5187/login)，用户名 `demo`，临时演示密码 `demo-287`。登录后门店名为「虚构门店 · 离线演示」。可以用同一电脑的两个独立浏览器窗口或浏览器隐私窗口，登录相同账号测试同步。

试用命令仅在本机回环地址监听。每次启动都会在临时目录新建 SQLite 数据库、执行迁移，并通过业务 API 创建虚构账目。按 Ctrl+C 停止后删除试用数据。原有门店数据库、账号和备份均不使用。离线演示固定使用测试响应，所有实际核算、权限检查、确认和保存仍由业务服务执行。离线模式没有外部模型调用，页面中的 DeepSeek 提示描述正常接入模型时的数据用途。

1. 在经营分析选择 2025 年 11 月，点「问 AI」，发送 **比较这两个月**。应显示 11 月收入 €8.100、10 月收入 €9.000。差额 −€900 来自台账 −€200 和已确认结算 −€700。未到账 €400 独立列示。可切换表格、打开 12 日和 13 日的原记录，返回后继续追问。
2. 发送 **12 号改成 510 欧**。点「编辑草稿」把金额改成 520，再更新预览。也可以发送 **12 号改成 520 欧** 直接查看该金额的预览。此时原记录仍为未统计。在另一个登录窗口点「确认保存」，两端应显示系统回执。
3. 发送 **现在差多少**。11 月收入更新为 €8.620，差额缩小到 −€380，13 日仍为未统计，原对比图保留 €8.100。
4. 发送 **哪些公司还没到账**、**确认测试公司到账** 和 **撤销测试公司到账**。后两项需分别点击确认。待到账从 €400 变为 €0，再恢复到 €400。每日台账不变。
5. 发送 **删除 12 号的台账**，先取消以检查数据保留，再重新发送并二次确认。仅该日变为未录入。
6. 发送 **记住我的偏好**，点「记住」后清空对话。已确认记忆仍可在「AI 记忆」里单独删除。已入账记录和业务审计保留。

可另试四个快捷提问和 **画最近七天的折线图**。演示库包含几天近期的示例业务，明确录入零元和未录入会有不同显示。其他自由提问请切换到官方 API 试用。

### DeepSeek 官方 API 试用

1. 在仓库根目录本机 `.env` 中填写 `AUTOLAVA_DEEPSEEK_API_KEY`，按需设置 `AUTOLAVA_DEEPSEEK_MODEL`。不要把密钥放进前端、聊天记录、测试报告或 Git。
2. 在同一个 `backend` 目录启动下面的命令。按提示输入一条 8–128 位的临时登录密码。用户名为 `demo`。若离线演示仍在 5187 端口运行，请用独立的隐私窗口打开[官方 API 试用](http://127.0.0.1:5188/login)，避免不同端口共用本机浏览器的登录信息。只用虚构的内容试用。此模式会发送提问、相关历史、确认后的记忆和查询所需的数据到 DeepSeek，产生真实用量。
3. 确认页面为「虚构门店 · DeepSeek」。先闲聊、算一道有括号的算式，再用自然语言问「2025 年 11 月收入为什么比 10 月少？画一张对比图，列出未统计日期」。追问「把 2025 年 11 月 12 日补记成营业，营业额 520 欧」。先发「好」确认未写入，再点卡片确认，最后问「现在差多少？」。
4. 核对前述金额、证据和原记录。记录模型名、成功与失败步骤、错误类别即可。禁止在报告中附上密钥和完整对话。

```powershell
.\.venv\Scripts\python.exe -m acceptance.assistant_sandbox --live --port 5188
```

缺少密钥时 `--live` 会提示补齐配置后退出。普通网站仍按 README 里的 `scripts/start-local.ps1` 启动，使用自己的持久数据库，缺少密钥时显示助手暂不可用。自动验收无需联网调用模型。

## 功能与验收对照

| 项 | 可检查的结果 | 对应实现与测试 | 场景 | 主要本地提交 |
| --- | --- | --- | --- | --- |
| 1 | 管理员入口、站内自由提问、工具调用、停止和重试 | `app/assistant/deepseek.py`、`runner.py`、`test_assistant_deepseek.py`、`test_protocol.py` | A01、A02、A04、A17 | `8272670`、`06f5f8f` |
| 2 | 每人每店唯一对话、换店、清空和跨端同步 | `threads.py`、`useAssistantThread.ts`、`test_conversation.py`、`test_history_privacy.py` | A01、A03、A13、A15 | `8ad02b0`、`87d7107`、`c8fdce9` |
| 3 | 核对收入差额与来源、日历范围、数据覆盖和算术 | `query_analysis.py`、`query_calculation.py`、`test_assistant_queries.py` | A04、A05、A08 | `bab771f`、`63d7975` |
| 4 | 证据往返、表格、柱状图、断点折线图、历史快照 | `query_blocks.py`、`Snapshot.test.tsx`、`assistant.spec.ts` | A02、A05、A06、A07 | `7a742d2`、`996e879` |
| 5 | 仅查询有权限的开票记录、待到账和功能关闭后的可见性 | `query_details.py`、`test_history_privacy.py`、`test_assistant_queries.py` | A08、A11、A12、A13 | `bab771f`、`9fc7d88` |
| 6 | 新增、补记、修改、逐笔编辑和确认、冲突及重试 | `action_ledger.py`、`cards.py`、`test_accounting.py`、`test_assistant_actions.py` | A06、A09、A13、A14 | `3b6f8ee`、`dd2f821`、`e758670` |
| 7 | 单笔删除前预览、取消与二次确认 | `ActionCard.tsx`、`test_accounting.py`、`assistant.spec.ts` | A10、A12、A13 | `3b6f8ee`、`0b5757c` |
| 8 | 多笔候选、整笔到账和撤销的影响 | `action_settlement.py`、`test_settlement_boundaries.py`、`test_assistant_actions.py` | A11、A12、A13、A14 | `c985ff4`、`84b6df0` |
| 9 | 记忆批准、拒绝和删除，清空不影响已确认偏好 | `memory.py`、`ConversationTools.tsx`、`test_conversation.py` | A03、A15、A16 | `dd2f821`、`f3855a6` |
| 10 | 空库与升级库、异常响应、桌面与手机浏览器、虚构门店试用 | `test_assistant_migration.py`、`test_protocol.py`、`AssistantPage.test.tsx`、`assistant.spec.ts`、本页试用步骤 | A01–A18 | `5d4beaa`、`69110e6`、`413fca3`、`70a17e5` |

后端实现位于 `backend/app/assistant/`，测试位于 `backend/tests/`、`backend/tests/api/assistant/` 和 `backend/tests/services/`。前端相关文件位于 `frontend/src/assistant/` 和 `frontend/acceptance/`。静态审查发现的并发风险用复用记录编号、两端确认、申请和确认之间撤权、清空与旧回复交错等场景回归。

## 复跑自动验收

在仓库根目录打开 PowerShell。运行浏览器验收前确保 8000、4173 端口可用。自动验收启动临时数据库和本地服务，无需启动普通网站。

```powershell
Set-Location backend
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\python.exe -m scripts.export_openapi --check
.\.venv\Scripts\python.exe -m pytest -q tests -n 3 --dist loadscope
.\.venv\Scripts\python.exe -m pytest -q acceptance
$env:ACCEPTANCE_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
Set-Location ../frontend
npm run generate:api-types
git diff --exit-code -- src/api/generated.ts src/api/openapi.json
npm test -- --maxWorkers=4
npm run build
npm run test:acceptance
npm run test:e2e -- responsive.spec.ts shared-navigation.spec.ts home-ledger-flow.spec.ts --workers=2
```

真实接口测试使用模拟提供商，另有测试只在模型 HTTP 边界截获请求，验证参数分片、工具结果关联、限流和中断。浏览器测试实际登录、跨客户端确认并经原业务接口回读。手机测试使用 Chromium 窄视口，不能替代实体手机输入法、语音转写或系统键盘试用。

## 2026 年 12 月 29 日本机验证

| 检查 | 结果 |
| --- | --- |
| 后端全量 | 640 项通过，含 8 项联调回归测试。Starlette 的测试客户端提示当前 httpx 集成将弃用。 |
| 前端全量和生产构建 | 38 个文件、411 项通过。构建成功。模拟浏览器报告未实现 `scrollTo`，另用真实 Chromium 验证页面往返。 |
| HTTP 验收 | 16 项通过 |
| Playwright 生产构建验收 | 14 项通过，包含两次登录、共享登录状态换号、二次确认、图表和回读 |
| 原站响应式布局、导航和首页记账 | 23 项通过 |
| Ruff、迁移、接口契约 | Ruff 通过。空库和已有库可升级至 `0035_store_assistant`，OpenAPI 与 TypeScript 重新生成后一致。 |
| 官方模型 | 已通过 DeepSeek 官方 API 联调，配置模型为 `deepseek-flash`。只使用新建的虚构门店，验证了闲聊、算术、跨端查账、生成草稿、人工确认和追问。 |

实测原图 €8.100 保持不变，补记后新图 €8.620，差额从 −€900 变为 −€380。11 月 13 日仍为未统计。试用库中整笔到账与撤销令待到账合计依次为 €400、€0、€400。停止和清空均未自动提交草稿。

### 官方模型联调记录

通过正式前端登录独立的临时数据库。使用两个独立的 Chromium 会话模拟电脑和手机，确认卡片后经每日台账、公司结算的原接口回读。联调完成后关闭该测试库。以下记录不含密钥和完整对话。

| 复测步骤 | 结果 |
| --- | --- |
| 闲聊与算术 | 闲聊没有生成业务卡片，带括号的算式得到 520。 |
| 电脑端从 2025 年 11 月经营分析进入 | 10 月总收入 €9.000，11 月 €8.100。总差额 −€900，其中台账 −€200、已确认结算 −€700。两期在一张柱状图中展示，12 日和 13 日标记为未统计。点击 12 日的证据能打开原记录并返回。 |
| 补记和确认 | 助手生成 12 日营业、€520 的单笔草稿。发送简短肯定语后仍为未统计，11 月台账合计仍是 €7.600。手机尺寸窗口从首页进入，在卡片核对后点击确认，台账合计更新为 €8.120。 |
| 跨端追问 | 重新查询后，11 月总收入 €8.620，总差额 −€380，13 日仍未统计。已确认结算仍为 €500，待到账 €400 未计入收入。页面同时保留了原图和新图。 |

首次联调发现模型把两个月拆成两次汇总，缺少可直接核对的差额。现在优先用一次对比查询，必要时让后端在同一份数据库快照中重新核对两期。还发现跨端追问可能丢失日期，或使用手机首页自动带入的本月。现在明确的简短追问可沿用原收入对比日期，只有确认记录确实影响对应期间时才覆盖不同的默认页面范围。用户明确指定新日期时仍按新问题查询。简短肯定语只提示到卡片操作，不提交数据。

修复提交为 `3e06431`，回归场景见 `backend/tests/api/assistant/test_comparison_followup.py`。本次官方模型试用只覆盖上表，发票到账和撤销、删除、记忆及故障场景由模拟模型的自动验收覆盖。

## Standards

按项目门店范围和领域文档复核，四项规范问题已处理。

1. 历史读取使用统一 SQLite 快照，同时匹配对话和请求标识，防止清空后数字主键复用导致的卡片串读。
2. 业务金额按指标、日期和方向由查询结果生成。不能把待到账金额、天数或其他工具的数字当作收入。
3. 有洗车数的经营日与全部经营日同时显示，数据不足会标出覆盖范围。
4. 发票业务统一使用「开票记录」。

另有四项维护建议。已统一公司名匹配、台账字段标签和开票记录跳转校验。保留准备、编辑、执行的显式分支，因为这三处接受的字段和权限检查不同。

## Spec

按总需求复核，八项行为问题已处理。

1. 受限业务信息仅在有权时供紧邻的下一轮追问使用。关闭功能后隐藏原明细和相关复述，更远的追问可能需要重查。
2. 系统回执只来自业务接口。模型自报到账、张冠李戴的金额和颠倒的差额方向均有回归用例。
3. 清空与读取交错时，旧轮次不能获得新账号或其他店的卡片。
4. 已知部分到账、收款金额不匹配时提示核实，不提供可直接提交的整笔确认。
5. 查询单日营业额时默认不传事件、天气和分类。请求详情后才读取相关字段。
6. 跨标签换号用登录状态通知、发出前检查和响应归属检查共同防护。旧页面不能向另一账号提交未发送文字。
7. 停止后保留已完成查询的摘要和证据。停止先于提问到达时，同一请求不会再启动模型。
8. 登记或修改开票记录、维护公司等请求显示操作边界，授权有效时提供原页面入口。

规范复核共有 4 项规范问题和 4 项维护建议，最关键的是跨门店读取隔离。需求复核共有 8 项问题，最关键的是受限历史的传播和财务结果的真实性。
