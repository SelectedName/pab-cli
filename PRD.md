# pab-cli 产品需求文档

**文档版本**：1.0（Approved）
**日期**：2026-08-25
**项目名**：`pab-cli`
**评审状态**：已通过，可作为首版实施基线
**产品形态**：Bash 可调用的本地 CLI，Python 3.12 标准库实现，SQLite 持久化；首版同时交付独立的 MCP stdio 适配层

**Demo 取舍**：默认单进程、低并发、单本地用户和单 SQLite 文件；优先保证流程可演示、规则可理解、数据可重置，不追求生产级并发、性能、容灾或合规能力。

> **重要声明**：`pab-cli` 是面向 Agent 的银行业务仿真 Demo，不是平安银行官方客户端，不连接平安银行或任何第三方金融服务，不产生真实资金、授信、投资或支付结果。所有身份、账户、交易、产品和收益均为合成数据或本地计算结果。

## 1. 产品概述

### 1.1 一句话定义

`pab-cli` 为 Agent 提供一组稳定、可发现、可审计的本地银行业务工具，用于演示账户查询、账单处理、转账确认和金融计算等流程。

### 1.2 背景与产品映射

公开资料显示，平安口袋银行已经从单一手机银行入口扩展为综合金融服务入口：

- 平安银行 2026 年 2 月发布的 App 8.0 介绍了资产全景、存款/理财/信用卡/贷款汇总、消费账单分析、AI 对话式查询和业务办理、财富产品匹配、权益与商城等能力。
- 平安银行公开功能页还列出了账户查询、转账汇款、收款、定活互转、信用卡账单与还款、分期、理财/基金、个人贷款、手机充值、缴费、保险、票务、商城和网点查询等能力。

本项目不逐项复制 App 菜单，而是选取最适合 Agent 调用和本地验证的闭环：

```text
资产总览 -> 流水查询 -> 业务报价 -> 用户确认 -> 模拟入账 -> 审计核对
```

公开参考：

- [平安口袋银行 App 8.0 官方介绍](https://bank.pingan.com/about/news/1770795167660.shtml)
- [平安口袋银行公开功能介绍](https://bank.pingan.com/youhui/kdyh/)

## 2. 目标与非目标

### 2.1 产品目标

1. 让 Agent 能通过 CLI 或 MCP 自主发现可用能力、参数和风险等级。
2. 在离线环境中完成可重复的账户、流水、账单和转账模拟。
3. 让所有资金/账务写操作具备报价、用户确认、幂等和审计能力。
4. 让余额、费用、最低还款和贷款计划可解释、可重算。
5. 让开发者通过版本化 fixture、可注入时钟和内部测试 harness 稳定复现问题。

### 2.2 非目标

- 不接入真实平安银行、银联、支付机构、行情、征信或短信 API。
- 不实现真实登录、KYC、开户、密码、OTP、指纹/人脸或设备风控。
- 不执行真实支付清算、银行卡扣款、贷款审批/放款、基金交易或保险承保理赔。
- 不提供投资建议、信用评分或生产级反欺诈决策。
- 不做多租户远程银行服务，不承诺生产级高可用、灾备或监管认证。
- 不允许 Agent 执行任意 SQL、Shell 或网络请求。

## 3. 用户与核心场景

### 3.1 用户角色

| 角色 | 目标 | 主要入口 |
|---|---|---|
| Agent | 查询、计算、发起并核对模拟业务 | JSON CLI 或 MCP tools |
| 开发者/测试人员 | 构造场景、复现边界、检查账本 | 内部测试 harness + CLI/MCP + 审计 |
| 演示观察者 | 看懂每一步的变更和风险 | JSON 示例脚本 |

### 3.2 首批用户故事

- 作为 Agent，我希望先读取 `capabilities`，再知道哪些操作只读、哪些操作会修改数据、哪些操作必须得到确认。
- 作为 Agent，我希望查询用户的账户余额、信用卡可用额度和最近流水，并得到稳定 JSON。
- 作为 Agent，我希望在转账前得到手续费、限额、余额变化和报价过期时间。
- 作为 Agent，我希望用户确认后执行转账，重复提交不会重复扣款。
- 作为开发者，我希望切换到“余额不足”或“账单逾期”场景，并得到完全可复现的结果。
- 作为开发者，我希望通过审计日志回答“谁在何时以何种请求改变了什么”。

### 3.3 标准演示流程

1. 首次启动自动装载 `baseline` fixture。
2. 查询账户和最近流水。
3. 查询预置收款人。
4. 生成转账报价，展示费用、限额和变更前后余额。
5. 获得用户确认后提交转账。
6. 重复提交相同幂等键，验证返回原结果。
7. 查询并缴纳一张 MOCK 账单。
8. 查询信用卡账单并完成一次还款。
9. 生成一份等额本息贷款还款计划。
10. 查询流水和审计，核对业务结果。

## 4. 功能范围

### 4.1 范围优先级

| 领域 | 首版 | 后续 | 暂不实现 |
|---|---|---|---|
| 场景与环境 | 内部 fixture/bootstrap、固定场景语义和可注入时钟 | 故障注入、更多 fixture | 面向客户端的开发控制命令、真实环境切换 |
| 账户 | 用户、借记/储蓄账户、余额、状态、资产总览 | 定期存款快照 | 真实开户、绑卡 |
| 流水 | 复式账本、查询、筛选、分页、收支分类 | 更复杂的洞察 | 外部流水同步 |
| 转账 | 自有账户和预置 MOCK 收款人、报价/确认、即时模拟入账、限额、幂等 | 跨行 pending 模拟、预约转账 | 真实清算、扫码支付 |
| 账单 | MOCK 水电/话费/平台账单、缴费报价/确认 | 更多缴费场景 | 真实缴费渠道 |
| 信用卡 | 账单、已还/未还、最低还款、可用额度、还款 | 分期规则、冻结/解冻 | 发卡、真实授信 |
| 贷款 | 等额本息试算、还款计划 | 模拟申请状态 | 审批、放款、征信 |
| 财富 | 不纳入首个 MVP | MOCK 产品和持仓估值 | 实时行情、申购赎回 |
| 生活/权益 | 静态说明或延期 | 积分、商城、网点、客服 fixture | 交易、保险投保理赔 |
| Agent 接口 | JSON-only CLI、错误码、`capabilities`、审计、MCP stdio 适配器 | 视需要扩展新的业务工具 | HTTP API、MCP HTTP/SSE、远程生产 API |

### 4.2 MVP 功能需求

| 编号 | 需求 | 优先级 | 验收要点 |
|---|---|---|---|
| FR-001 | 本地数据库与 fixture 装载（内部） | Must | 进程启动发现数据库文件不存在时自动创建 schema、装载默认版本化 fixture 和版本信息；发现文件不是 SQLite、损坏或 schema 不兼容时直接重新初始化；有效数据库不得被覆盖；不暴露为 CLI/MCP 客户端命令 |
| FR-002 | 场景和时钟（内部） | Must | 正常运行使用系统 UTC，内部测试 harness 可注入固定/可推进时钟；不暴露为 CLI/MCP 客户端命令 |
| FR-003 | 用户和账户总览 | Must | 返回掩码账号、余额、可用余额、状态和币种 |
| FR-004 | 流水查询 | Must | 支持账户、日期、类别、状态、分页和游标 |
| FR-005 | 收款人查询 | Must | 只返回预置合成收款人及掩码信息 |
| FR-006 | 转账报价 | Must | 校验账户、收款人、余额、限额、手续费并返回 `quote_id` |
| FR-007 | 转账确认 | Must | 仅接受未过期报价和确认令牌；单事务完成借贷分录 |
| FR-008 | 账单查询与缴费 | Must | MOCK 账单可查询；缴费具备报价、确认和幂等 |
| FR-009 | 信用卡账单与还款 | Must | 返回账单日、到期日、应还、最低还款和还款后额度 |
| FR-010 | 审计日志 | Must | 写操作、报价和失败的变更尝试可追踪；支持列表和导出；普通只读查询默认不写审计记录 |
| FR-011 | Agent 能力描述 | Must | 返回命令参数、风险级别、是否修改数据和确认要求 |
| FR-012 | 稳定错误契约 | Must | 错误码、退出码和 JSON 字段跨版本保持兼容 |
| FR-013 | MCP 工具适配器 | Must | 通过本地 stdio 将核心只读、报价和确认用例暴露为 MCP tools；与 CLI 共用同一应用层和安全规则 |
| FR-014 | 贷款还款计划 | Must | 支持本金、期限、利率输入，返回逐期本金/利息/剩余本金和总成本；零利率边界可预测 |

## 5. CLI 与 Agent 契约

### 5.1 命令树

首版命令名固定为 `pab-cli`，内部 Python 包名为 `pab_cli`。

```text
pab-cli health
pab-cli capabilities
pab-cli profile show
pab-cli account list
pab-cli transaction list
pab-cli payee list
pab-cli transfer quote|commit
pab-cli bill list|pay-quote|pay-commit
pab-cli card statement|repay-quote|repay-commit
pab-cli loan repayment-plan
pab-cli audit list|export
pab-cli mcp serve [--db <path>]
```

上述公开命令除 `mcp serve`（协议启动入口）外，都必须有一一对应的 MCP tool。首版不包含现金流、财富命令。`init`、`seed`、`reset`、场景切换和虚拟时间控制属于内部 fixture/test harness，不作为 CLI 或 MCP 客户端命令。

首版不提供 HTTP API、Streamable HTTP/SSE 传输或人类交互界面。MCP Host 以本地子进程方式启动 `pab-cli mcp serve`，通过 stdin/stdout 交换 JSON-RPC 消息，诊断日志只能写 stderr。MCP 是 `pab-cli` 的另一种客户端接入形式，与 CLI 共享同一配置、数据库、领域计算和安全策略；MCP 不负责选择 Mock 数据或改变 Mock 规则。

### 5.2 MCP 适配器契约

- MCP 通过标准握手协商协议版本和能力；服务端不得把某一个协议版本写死为唯一可用版本。
- 首版 MCP 工具必须与 CLI 的所有公开能力保持一致；不得存在只在某一个客户端公开的业务能力，差异只能来自 CLI 与 MCP 的协议封装。
- MCP 工具名固定使用稳定的 `pabank_` 前缀和 snake_case，不随内部 Python 模块或 CLI 实现重命名。首版工具包括：`pabank_health`、`pabank_capabilities`、`pabank_profile_get`、`pabank_accounts_list`、`pabank_transactions_list`、`pabank_payees_list`、`pabank_transfer_quote`、`pabank_transfer_commit`、`pabank_bills_list`、`pabank_bill_pay_quote`、`pabank_bill_pay_commit`、`pabank_card_statement`、`pabank_card_repay_quote`、`pabank_card_repay_commit`、`pabank_loan_repayment_plan`、`pabank_audit_list` 和 `pabank_audit_export`。
- `tools/list` 返回稳定的 `inputSchema`、`outputSchema` 和副作用描述；工具描述必须标明 `simulationOnly`、只读/写入、是否需要确认和是否要求幂等键。
- MCP 不单独定义数据源、Mock 模式或计算规则；它调用与 CLI 相同的 application use cases，并遵守相同的本地 SQLite、模拟数据、确认、幂等和审计策略。
- 所有资金或账务变更工具必须遵循 `quote -> explicit confirmation -> commit`；MCP 不得因为没有人类交互界面而省略确认步骤。
- `explicit confirmation` 必须由最终用户通过客户端 Host 产生：MCP 路径由 MCP Host 收集，CLI 路径由调用 CLI 的 Agent Host/编排器收集。Agent 自己声明“已确认”、工具描述中的 annotation 或自然语言意图均不能作为授权凭据。服务端必须校验与报价绑定的确认凭据后才能入账。
- MCP Host 支持 elicitation 时可使用交互式确认；不支持时，Host 在用户确认后必须按版本化的标准确认凭据回传给 `commit`，两条路径的授权语义和服务端校验必须一致。
- 标准确认凭据至少包含 `quote_id`、一次性 `confirmation_token`、`confirmed: true` 和 `idempotency_key`。token 绑定报价哈希、确认上下文和过期时间；MCP 的确认上下文为 Host 会话，CLI 为 quote 返回的 flow ID。数据库只存 token 哈希；成功提交后一次性消费，幂等重试只回放原结果。该凭据是 Demo 的流程防护，不是身份认证或不可伪造的授权证明。
- stdout 只允许出现 JSON-RPC 消息，日志、诊断和异常堆栈写 stderr；不得通过 MCP 暴露原始 SQLite、文件路径、任意 SQL 或 Shell。
- 工具结果沿用统一响应 envelope，并在 `meta` 中返回 `simulation`、`side_effects`、`request_id`、`schema_version` 和 `audit_id`（如有）。
- 业务拒绝（参数业务冲突、余额不足、报价过期、确认失败、幂等冲突等）通过合法 `tools/call` 响应返回，设置 `isError: true` 并携带统一 `error.code`、`retryable` 和 `details`；只有非法 JSON-RPC、未知方法或握手失败才返回 JSON-RPC protocol error。CLI 与 MCP 共用错误码和重试语义。
- MCP 与 CLI 一一映射全部公开客户端命令；两者都不暴露场景、虚拟时间、reset 等内部开发控制能力，也不因 MCP 接入而另造一套 Mock 管理接口。首版 MCP 只提供 tools，不提供 resources、prompts 或订阅。

### 5.3 通用参数

```text
--db <path>                 默认 ./data/pab-cli.sqlite3，也可使用 PAB_CLI_DB
--request-id <id>
--limit <n> --cursor <cursor>   仅列表命令
--idempotency-key <key>         仅 commit 命令必填
```

`request_id` 未提供时由客户端适配器生成；审计 actor 由适配器标记为 `cli` 或 MCP client 信息，不接受业务调用方任意切换合成用户。quote 已承担 dry-run/预览职责，因此不另设公共 `--dry-run`。

### 5.4 资金操作协议

转账、账单缴费和信用卡还款遵循：

```text
quote -> explicit confirmation -> commit
```

Quote 至少包含：

- `quote_id`、`operation`、`expires_at`
- 规则版本和报价时间
- 金额、币种、手续费和总扣款
- 变更前/变更后余额或额度
- 限额检查结果、拒绝原因（如有）
- `requires_confirmation: true`

Quote 默认在 10 个时钟分钟后过期。quote 可以保存报价和审计元数据，但不得改变账户余额、账单已还金额或信用额度。

客户端 Host 在请求用户确认前必须展示完整交易摘要：金额和币种、来源账户与收款方的掩码信息、手续费和总扣款、变更后的余额或额度、报价有效期，以及 `simulation: true` 仿真提示。CLI 不弹交互提示，由调用它的 Agent Host 展示摘要并在用户确认后调用独立 commit。上述任一字段或底层账户/账单状态发生变化时，原 `quote_id` 和确认 token 必须失效，必须重新报价。

Commit 必须同时校验报价未过期、确认令牌、请求哈希和幂等键。由于首版只有一个合成用户，幂等范围固定为 `(operation, idempotency_key)`，不因 CLI/MCP 客户端不同而变化。相同幂等范围与相同请求再次提交时，原样返回第一次结果并在 `meta.replayed` 标记，不得产生第二笔分录；同一幂等键对应不同请求时返回 `IDEMPOTENCY_CONFLICT`。成功回放仍视为成功，校验顺序先查已提交幂等结果，再检查一次性 token。

### 5.5 JSON 输出

成功响应：

```json
{
  "ok": true,
  "data": {},
  "meta": {
    "request_id": "req_demo_001",
    "schema_version": "1",
    "simulation": true,
    "as_of": "2026-08-24T08:00:00Z",
    "warnings": []
  }
}
```

失败响应：

```json
{
  "ok": false,
  "error": {
    "code": "INSUFFICIENT_FUNDS",
    "message": "available balance is insufficient",
    "retryable": false,
    "details": {}
  },
  "meta": {
    "request_id": "req_demo_002",
    "schema_version": "1",
    "simulation": true
  }
}
```

CLI 仅支持 JSON；stdout 始终只输出单个统一 JSON envelope，列表数据放在 envelope 的 `data` 中，不提供 JSONL 或 table 格式。诊断日志输出 stderr。建议退出码：

| 退出码 | 含义 |
|---:|---|
| 0 | 成功 |
| 2 | 参数或格式错误 |
| 3 | 资源不存在 |
| 4 | 业务规则拒绝 |
| 5 | 冲突、报价过期或幂等键对应不同请求 |
| 6 | SQLite/存储错误 |
| 7 | 未预期内部错误 |

首版稳定业务错误码如下；后续可新增，但不得改变既有含义：

| 错误码 | 含义 | `retryable` |
|---|---|---|
| `INVALID_ARGUMENT` | 参数格式、金额或范围不合法 | false |
| `NOT_FOUND` | 账户、收款人、账单、账单项或报价不存在 | false |
| `INSUFFICIENT_FUNDS` | 借记账户余额不足 | false |
| `LIMIT_EXCEEDED` | 超出单笔或当日累计限额 | false |
| `ALREADY_PAID` | 生活账单或信用卡账单已结清 | false |
| `AMOUNT_EXCEEDS_OUTSTANDING` | 信用卡还款超过未还金额 | false |
| `QUOTE_EXPIRED` | 报价已过期，需要重新报价 | true |
| `QUOTE_STALE` | 账户、账单或规则已变化，需要重新报价 | true |
| `CONFIRMATION_REQUIRED` | 尚未提供 Host 用户确认 | false |
| `CONFIRMATION_INVALID` | 确认凭据错误或不匹配 | false |
| `IDEMPOTENCY_CONFLICT` | 同一幂等键对应不同请求 | false |
| `STORAGE_ERROR` | SQLite 操作失败 | true |
| `INTERNAL_ERROR` | 未预期错误 | false |

### 5.6 辅助命令

- `profile show` / `pabank_profile_get` 只返回 `user_id`、`display_name`、固定 Mock `customer_level`、展示用 `risk_level` 和 `simulation: true`；不返回身份证、手机号、地址、生日或完整账号，也不支持修改。
- `health` 返回进程状态、数据库状态、`schema_version`、`fixture_version` 和 `simulation: true`。
- `capabilities` 返回所有公开操作的名称、输入版本、是否改变账务、是否需要确认和是否要求幂等键。
- `audit list` 返回分页后的 Demo 审计记录；`audit export` 仍使用统一 JSON envelope，不输出 JSONL。

### 5.7 列表与标识

- `transaction list` 和 `audit list` 使用不透明 cursor；默认 `limit=50`，最大 `limit=200`，按业务时间倒序、ID 倒序稳定排序。账户、收款人和预置账单数量固定且很小，首版不分页。
- 所有 ID 是带领域前缀的不透明字符串，例如 `acct_`、`txn_`、`quote_`，调用方不得解析其内部结构。
- 所有时间字段使用 RFC3339 UTC；所有金额字段使用整数 `amount_minor` 并显式返回 `currency: "CNY"`。

## 6. 领域规则与计算

### 6.1 金额、时间和身份

- 金额使用 `INTEGER amount_minor`，人民币以分存储，禁止浮点数。
- 利率使用整数基点 `rate_bps`；舍入方式、日计数方式和计算版本必须显式返回。
- 时间统一保存 RFC3339 UTC。正常 CLI/MCP 使用系统 UTC；领域服务只依赖统一 Clock 接口，测试 harness 可注入固定或可推进时钟。
- 所有用户、卡号、账号和收款人均为合成 ID；输出只允许掩码信息。
- 首版固定为一个合成用户、仅 CNY、一个本地 SQLite 文件；不实现真实登录、用户切换、租户隔离或跨币种结算。
- CLI 与 MCP 使用同一数据库路径解析规则，优先级为 `--db <path>` > `PAB_CLI_DB` > `./data/pab-cli.sqlite3`。自动创建缺失的父目录；数据库不存在时创建并装载默认 fixture，文件不是 SQLite、损坏或 schema 不兼容时按 7.2 的重建策略处理。
- 固定 fixture 包含一个主借记账户、一个储蓄账户、一个信用卡账户和两个预置合成收款人。信用卡账户不参与普通转账；必要的系统清算账户只用于复式记账，不通过 CLI/MCP 暴露。
- 借记账户和储蓄账户不允许透支，首版不计算存款利息。`baseline`、`low-balance`、`overdue` 场景沿用相同实体 ID，只改变余额、账单和状态。
- PRD 只固定场景语义和领域不变量，不固定具体余额、账单金额、信用额度、商户流水或限额数值。这些数据保存在版本化的 `fixtures/*.json` 中，于实现阶段单独评审；调整 fixture 数值不视为 PRD 范围变更，但必须同步 fixture 版本和 golden 测试。
- `baseline`：新数据库自动装载的起始状态；账户状态正常且余额足够，存在未支付但未逾期的生活账单和信用卡账单。
- `low-balance`：通过测试序列中的已确认转账/缴费逐步减少主借记账户余额后触发；账户状态正常，但主借记账户不足以完成至少一项预置资金操作，储蓄账户仍有余额，用于验证余额不足和自有账户调拨。
- `overdue`：由测试 harness 注入或推进模拟时钟越过账单到期日后触发；至少一张生活账单和信用卡账单已逾期，不计算滞纳金或循环利息，账户仍允许正常缴费和还款。
- 三个场景使用相同实体 ID 和规则版本；fixture 日期相对 bootstrap 时的 Clock 生成，测试使用固定 Clock 保证可重复。

### 6.2 账本不变量

1. 每笔已入账交易的借贷分录按币种相等。
2. 失败、拒绝或过期操作不产生业务分录。
3. 不允许透支的账户可用余额不能小于零。
4. 余额可以由分录和截止时间重新计算。
5. 同一幂等键只能对应一个最终业务结果。

### 6.3 计算范围

- 首版不模拟冻结资金或透支额度；主借记/储蓄账户的可用余额等于已入账余额。
- 转账费用使用版本化的固定或比例 Mock 规则。
- 首版转账只支持自有账户和预置 MOCK 收款人，并在确认后同步模拟入账；核心状态为 `quoted -> confirmed -> posted`。不实现跨行异步 `pending/success/failed` 流转或清算取消。
- 自有账户互转手续费固定为 0；向预置 MOCK 收款人转账使用版本化 Mock 费率，允许结果为 0。两类转账都校验单笔限额和每日累计限额，具体数值放在版本化规则 fixture 中。
- 报价必须锁定费率和限额规则版本；规则版本变化后旧报价失效。首版不实现月累计限额、次数限额、节假日或渠道差异。
- MOCK 账单只覆盖预置的水电、话费和平台账单，并且只允许从借记账户全额支付。首版不支持部分缴费、自动扣款、退款或撤销；逾期只改变状态，不计算滞纳金。确认后同步变为 `paid`，同一账单不得重复支付，幂等重试只回放原结果。
- 首版不模拟未入账消费或冻结金额；信用卡可用额度 = 授信额度 - 当前未还账单金额。
- 首版最低还款公式固定为“未还账单金额的 10%，至少 1 分且不超过未还金额”，使用 `ROUND_HALF_UP`，并返回规则版本和公式元数据。
- 首版提供一个预置 MOCK 信用卡及当前账单明细，只允许从借记账户还款。支持全额、最低额和自定义金额；自定义金额必须大于 0 且不得超过未还金额，不支持溢缴款。账单状态仅有 `outstanding`、`partially_paid`、`paid` 和 `overdue`。
- 首版不计算信用卡循环利息或违约金，也不支持分期、退款、撤销、自动还款或其他卡片管理操作。
- 贷款试算使用等额本息；零利率作为独立边界处理。
- 贷款域是无业务写入副作用的还款计划计算器，不创建贷款账户，不保存申请，也不模拟审批或放款。首版只支持固定年利率、按月等额本息，输入本金、年利率、期数和首次还款日。
- 贷款金额按分并使用 `ROUND_HALF_UP` 舍入，最后一期吸收累计舍入差；输出每期本金、利息、还款额、剩余本金以及总利息和总还款。首版不支持等额本金、提前还款、罚息、利率调整或宽限期。
- 贷款期数允许 1-360 个月，固定年利率允许 0-10000 bps；超出范围返回 `INVALID_ARGUMENT`。
- 还款日按首次还款日逐月递增；目标月份不存在相同日期时取该月最后一日，例如 1 月 31 日的下一期为 2 月最后一日。

## 7. 数据与技术架构

### 7.1 分层

```text
bin/pab-cli
  -> Python CLI parser / JSON adapter
  -> application use cases
  -> domain rules / state machines / calculators
  -> SQLite repositories
  -> deterministic seed / scenario / virtual clock

独立适配层（在 CLI/应用契约稳定后接入）：
pab-cli mcp serve
  -> MCP stdio / JSON-RPC adapter
  -> 同一组 application use cases
```

首版核心只使用 Python 3.12 标准库；纯 Bash 入口只负责定位 Python 运行时和转发参数，不在 Bash 中实现金额、JSON 或账本逻辑。MCP adapter 不直接访问 SQLite 或实现领域规则，必须复用已稳定的 application 契约；允许把维护良好的 MCP Python SDK 作为仅适配层使用的运行时依赖，不向核心层渗透。未来若单文件分发成为主要目标，再单独评估 Go 实现，不纳入首版。

### 7.2 SQLite 核心表

| 表 | 用途 |
|---|---|
| `app_meta` | schema、fixture 和规则版本；首版不做原地迁移 |
| `users` | 最小化合成用户资料 |
| `accounts` | 借记、储蓄、信用卡等账户 |
| `ledger_transactions` | 业务流水头 |
| `ledger_lines` | 复式借贷分录 |
| `payees` | 预置合成收款人 |
| `operation_quotes` | 转账、缴费和还款报价、token 哈希、过期时间、规则快照 |
| `bills`、`bill_payments` | MOCK 账单和缴费 |
| `credit_cards`、`card_statements`、`card_statement_items` | 信用卡、账单和明细 |
| `idempotency_keys` | 请求去重和结果回放 |
| `audit_events` | Demo 级追加式审计事件 |

数据库开启外键约束；所有写入使用基本 SQLite 事务，业务变更和审计事件必须同事务提交。首版假设单进程/低并发，不要求 WAL、锁重试、跨进程并发控制或生产级数据库调优。首版不做 schema 原地迁移：启动时发现非 SQLite、损坏或 schema 版本不兼容的文件，输出 stderr 警告后直接删除并装载默认 fixture；这是明确允许丢失 Demo 数据的行为，不创建恢复备份。

### 7.3 审计与脱敏

审计事件记录：`request_id`、actor、命令、动作、目标、脱敏输入摘要、结果码、变更前后摘要、UTC 时间和规则版本。首版只记录写操作、报价和失败的变更尝试；普通只读查询默认不写审计记录，以保持 fixture 可重放。审计是 Demo 级 append-only 记录，不提供哈希链、篡改检测或不可抵赖保证。

确认令牌、密码、完整账号、完整卡号和任何真实个人信息不得进入日志。本项目不提供审计篡改检测或银行级不可抵赖能力。

## 8. 非功能需求

| 类别 | 要求 |
|---|---|
| 离线 | 正常运行不访问 DNS、HTTP 或外部服务 |
| 可重复 | 相同 fixture 版本、规则版本和注入时钟得到相同结果 |
| 一致性 | 写操作原子提交，失败不留下半笔业务 |
| 可诊断 | 稳定错误码、request_id、审计和可读 stderr |
| 安全 | 合成数据、字段脱敏、最小化存储；内部 fixture 可重建 |
| 兼容性 | macOS/Linux，Python 3.12 |
| 可维护性 | schema/fixture 版本明确、领域计算纯函数、客户端适配器不直接写 SQL |
| 性能与并发 | 仅保证 Demo 规模下可用；不承诺 P95、跨进程并发、吞吐、容灾或生产 SLA |

## 9. 风险与防护

| 风险 | 防护 |
|---|---|
| 被误认为官方银行客户端 | 项目名、README、CLI 响应持续标记 `simulation: true`；不使用官方 Logo/素材 |
| Agent 重试导致重复扣款 | 强制幂等键、唯一约束、结果回放 |
| 未经确认发生写操作 | quote/commit 分离，Host 用户确认和确认令牌校验 |
| 商户名、备注或账单描述包含不可信指令 | 所有业务文本只作为数据返回，统一转义；禁止 eval、任意 SQL、Shell 或从业务文本派生工具调用 |
| 无效数据库被自动重建导致数据丢失 | stderr 明确警告；文档声明 Demo 数据可丢弃，不得用于保存真实或重要数据 |
| 超出 Demo 复杂度 | 保持单进程/低并发假设；不把生产级并发控制和性能优化带入首版 |
| 规则结果无法解释 | 规则版本、公式元数据和 Clock 时间随响应返回 |
| Mock 逐渐变成伪生产系统 | 明确单用户、单币种、单文件和非目标，暂不引入网络服务 |
| 审计被误解为生产能力 | 文档明确审计只是 Demo 级 append-only 记录，不提供篡改检测或不可抵赖保证 |

## 10. 实施路线

### P0：契约和骨架，1-2 天

- 初始化 Git、`pyproject.toml`、`pab_cli` 包和 `bin/pab-cli`。
- 固定 Python 3.12 和标准库运行时边界；Bash 入口只做进程转发。
- 确定 JSON Schema、错误码、退出码、金额/时间规范。
- 实现 `health`、`capabilities`、配置和 schema 校验入口；fixture/bootstrap 作为内部测试/启动模块，不注册为客户端命令。

**出口条件**：首次进程启动可自动创建数据库并装载默认 fixture；无效数据库文件会按既定策略重新初始化，有效数据库不会被覆盖；客户端只暴露契约内业务命令；JSON stdout 可被 `jq` 解析。

### P1：五域只读快照，3-5 天

- 完成 schema、版本化 fixture、内部 reset/rebuild、可注入时钟和 baseline/low-balance/overdue 场景。
- 实现用户、账户、余额、流水、收款人、MOCK 账单、信用卡账单和贷款试算查询。
- 建立固定 fixture 和 golden JSON 测试。

**出口条件**：五个业务域均有可调用的只读/计算用例；余额可由分录重建；相同 fixture 版本和注入 Clock 得到一致结果；分页无遗漏或重复。

### P2：五域写入闭环，5-7 天

- 实现转账、账单缴费和信用卡还款的 quote/commit。
- 加入账户状态、余额/额度、账单状态、过期报价、幂等和事务回滚。
- 完成审计事件查询和导出。

**出口条件**：五域查询和计算可用；资金类写操作成功业务借贷平衡；余额/额度不足、过期和重复请求无副作用或可预测回放；在 Demo 的单进程假设下结果稳定。

### P3：MCP 适配与首版验收，3-5 天

- 完善 `capabilities`、命令帮助和端到端示例。
- 增加少量故障注入、schema 不兼容重建、跨平台和离线检查。
- 在 CLI/application 契约稳定后，完成独立的 stdio MCP adapter、工具 schema、危险操作确认描述和 Agent 端到端示例；不实现 HTTP API、SSE 或 Streamable HTTP。

**出口条件**：CLI 与 MCP 所有公开能力一致；没有内部知识的 Agent 仅通过 `capabilities` 和结构化输出完成五域标准演示流程。

### P4：首版之后的能力扩展

- 现金流汇总。
- MOCK 财富产品/持仓只读快照，可选固定规则估值。
- 更多生活服务、积分、客服和跨行 pending 场景。

**出口条件**：新增能力有独立规则、测试和 CLI/MCP 对等接口，不破坏首版契约。

## 11. 验收场景（Definition of Done）

### 场景 A：可复现初始化

在全新目录首次启动进程时自动创建数据库并装载默认 fixture；客户端查询到的账户、流水和账单结果与 golden fixture 一致。有效数据库再次启动不会被覆盖；损坏、非 SQLite 或 schema 不兼容的文件会直接重新初始化；测试 fixture 的场景切换由内部 harness 完成，客户端命令本身不提供 reset 或场景切换。

### 场景 B：成功转账

报价显示费用、限额、过期时间和 before/after；确认后源账户减少、目标账户增加、账本借贷平衡，且产生审计事件。

### 场景 C：幂等重试

使用同一幂等键重复提交，返回第一次的 `operation_id` 和结果，不产生第二笔流水。

### 场景 D：失败无副作用

余额不足、超出限额、报价过期、报价已失效或确认令牌错误时，余额、分录和账单均不改变。

### 场景 E：账单和还款

查询信用卡账单得到应还和最低还款；确认还款后，账单已还金额和可用额度按规则更新。

### 场景 F：审计与离线

审计列表能展示关键写操作和失败尝试；在禁用网络的环境中由内部 harness 准备数据库，再完整运行查询和模拟写操作。

### 场景 G：MCP stdio

MCP Host 能启动 `pab-cli mcp serve` 并完成握手；`tools/list` 的业务工具 schema 与副作用标记正确；stdout 无非 JSON-RPC 内容；MCP 与 CLI 对同一业务请求产生一致结果，并共同遵守报价、用户确认、幂等和审计校验。

### 场景 H：状态触发测试顺序

场景通过内部测试 harness 和正常业务用例触发，不提供客户端场景切换命令。推荐顺序如下：

1. **Baseline 建立**：首次启动空数据库，自动装载默认 fixture；查询账户、流水、收款人、生活账单、信用卡账单和贷款计划，确认所有实体处于正常状态。
2. **正常写入闭环**：完成一次自有账户转账、一次 MOCK 收款人转账、一次生活账单全额缴费和一次信用卡部分或全额还款；每一步都执行 quote、Host 用户确认、commit，并核对流水、余额、账单和审计。
3. **Low-balance 触发**：用多次已确认的合法扣款（优先使用 MOCK 收款人转账和账单缴费）将主借记账户降到不足以完成下一笔预置操作；再次报价应返回余额不足，commit 不得产生分录，储蓄账户调拨仍可成功。
4. **Overdue 触发**：测试 harness 将注入 Clock 推进到生活账单和信用卡账单到期日之后；查询应显示 `overdue`，不产生滞纳金或循环利息；随后完成生活账单缴费和信用卡还款，验证状态恢复及可用额度变化。
5. **边界与恢复**：重复支付已结清账单、超额信用卡还款、过期报价、错误确认 token、零利率贷款和贷款舍入边界均应得到稳定错误/结果；审计记录可查询且账本不变量保持通过。

上述顺序是验收测试顺序，不是公开 CLI/MCP 命令；测试 harness 可以直接准备 fixture 或注入 Clock，但不得绕过客户端业务用例验证结果。

## 12. 首版完成标准

首版不以“覆盖多少个金融菜单”为完成标准，而以以下闭环为准：

```text
capabilities
  -> account list
  -> transaction list
  -> payee list
  -> transfer quote
  -> explicit confirmation
  -> transfer commit
  -> transaction/audit query
```

当上述流程以及账单缴费、信用卡账单/还款、贷款还款计划通过 CLI 和 MCP 在全新目录、固定 fixture/Clock、无网络和重复请求条件下均能稳定运行，首版才算完成。

## 附录 A：实现默认值（已确认）

以下项目已按 Demo 优先原则确认为首版实现默认值；如需修改，应同步更新 PRD 或 fixture 版本：

1. Profile 只返回 `user_id`、`display_name`、Mock 客户等级、展示用风险等级和仿真标记，不支持修改。
2. CLI 仅输出 JSON；MCP 首版只提供 tools，不提供 resources、prompts、订阅或 HTTP/SSE 传输。
3. Quote 有效期为 10 分钟；quote 可记录元数据，但不得改变余额、账单或额度。
4. transaction/audit 列表默认 50 条、最多 200 条，按时间和 ID 倒序，使用不透明 cursor。
5. 幂等范围为 `(operation, idempotency_key)`；同请求回放按成功处理，不同请求复用同一 key 返回冲突。
6. 最低还款额为未还金额的 10%，最少 1 分且不超过未还金额，使用 `ROUND_HALF_UP`。
7. 贷款支持 1-360 期和 0-10000 bps；月末日期向目标月份最后一日收敛，最后一期吸收金额舍入差。
8. 账户、交易、报价等 ID 使用带领域前缀的不透明字符串；金额均为整数分，时间均为 RFC3339 UTC。
9. 核心保持 Python 3.12 标准库；MCP adapter 可以隔离使用维护良好的 MCP Python SDK。
10. 无效或 schema 不兼容的 SQLite 文件直接重建且不备份；这是明确允许丢失 Demo 数据的行为。
11. 具体余额、额度、账单金额、费率、限额和商户流水不在 PRD 固定，统一放在版本化 `fixtures/*.json` 中另行评审。

## 附录 B：待确认需求变更项

### CR-001：待确认操作改为本地 HTML 交易密码验证

**状态**：待确认，不纳入当前 1.0 Approved 实现基线。

**变更提议**：对于转账、生活账单缴费和信用卡还款等待确认操作，quote 响应不再主要引导客户端通过自然语言回复“确认”。响应应嵌入一个本地 HTML 验证地址，例如 `verification_url`，引导最终用户打开本地页面并输入 Demo 交易密码。页面验证成功后，由客户端 Host 获取与 quote 绑定的标准确认凭据，再调用独立的 commit；Agent 不得自行把自然语言意图当成确认凭据。

**拟议交互**：

```text
quote
  -> 响应返回交易摘要和本地 HTML verification_url
  -> 用户打开页面并输入交易密码
  -> 本地页面验证成功
  -> Host 获得 quote_id、一次性 confirmation_token、confirmed=true、idempotency_key
  -> commit
```

**拟议响应字段**：

```json
{
  "requires_confirmation": true,
  "verification": {
    "method": "LOCAL_HTML_TRANSACTION_PASSWORD",
    "verification_url": "<local-html-address>",
    "expires_at": "<RFC3339>",
    "instruction": "请打开本地页面完成交易密码验证"
  }
}
```

**待确认边界**：

1. 本地地址采用 `file://` 静态 HTML，还是 `http://127.0.0.1:<port>` 的临时本地服务；该选择会影响当前“无 HTTP API、无客户端 UI”的边界描述。
2. HTML 页面由 `pab-cli` 生成/托管，还是由 MCP Host 托管；页面生命周期、端口占用和关闭时机需要确定。
3. Demo 交易密码的来源、默认值、失败次数和错误文案需要确定；密码不得进入 CLI stdout、MCP 响应或审计日志。
4. 页面验证成功后，确认凭据如何回到 Host：浏览器回调、一次性本地文件、剪贴板还是 Host 轮询；必须保持一次性消费、quote 绑定和十分钟过期规则。
5. 页面打开但未验证、验证失败、关闭页面和重复验证的状态及审计记录需要确定。
6. CLI 与 MCP 是否都返回同一 `verification_url`，以及纯 CLI 调用方没有浏览器 Host 时的失败提示需要确定。

**实现影响**：在 CR-001 确认前，CLI/MCP 继续使用当前 `quote -> Host 明确确认 -> commit` 契约；不新增 HTML 文件、临时本地服务、交易密码字段或新的确认回传协议。确认后应同步更新 CLI/MCP schema、Skill 安装与演示流程、审计字段、测试和 `TECH_DESIGN.md`。

CR-002 中的首次验密属于 Skill 安装/账户访问激活流程；除非后续明确合并两者，否则不自动替代 CR-001 针对具体转账、缴费或还款操作的交易确认。

### CR-002：Skill 安装前收集客户 `account_key`

**状态**：待确认，不纳入当前 1.0 Approved 实现基线。

**变更提议**：Agent 开始安装 `pab-cli` Skill 或其安装包前，必须先向客户索取 `account_key`。`account_key` 是需要远程 Mock 服务验证的账户访问凭据，不是真实银行凭证。缺少该 key 时不得下载、创建虚拟环境、写入 Demo 数据库或生成 MCP 配置。提交 key 到 Mock 验证服务并验证成功后，再引导客户打开本地 HTML 页面完成交易密码验证。

**拟议安装顺序**：

```text
客户提供 account_key
  -> Agent 校验格式并向远程 Mock 账户验证服务提交
  -> Mock 服务验证成功并返回一次性 verification_url
  -> 客户打开本地 HTML 页面输入 Demo 交易密码
  -> 页面验证成功并向 Host/安装流程回传一次性安装凭据
  -> 下载并校验 Skill/安装包
  -> 安装 pab-cli
  -> 生成本地 MCP 配置
```

**数据边界**：`account_key` 只允许出现在发往指定 Mock 账户验证服务的受保护请求体中，不得拼入网盘下载 URL、命令行参数、MCP args、CLI/MCP stdout、普通审计事件或错误消息。验证服务不得连接真实银行或第三方金融服务；服务返回的 `verification_url`、会话标识和安装凭据必须一次性、可过期且不得包含明文 key。是否需要本地持久化、如何脱敏以及是否允许通过环境变量传递，待确认后确定。

**待确认边界**：

1. Mock 验证服务的固定 URL、请求/响应 schema、TLS 和服务不可用错误契约。
2. `account_key` 的格式、长度、是否可重复使用以及校验规则。
3. 本地 HTML 验密页面采用 `file://` 还是临时 `127.0.0.1` 地址，以及页面如何回传安装凭据。
4. Demo 交易密码的来源、失败次数、过期时间和是否与 CR-001 的业务交易验密共用。
5. 安装成功后是否保存 key 的哈希、加密副本或完全不落盘。
6. Skill 安装失败、重复安装和更换设备时的 key 生命周期。

**实现影响**：CR-002 确认前，Skill 仍按当前“版本 + 直链 + SHA-256”安装流程运行，不调用远程 Mock 验证服务、不要求或保存 `account_key`，也不生成验密页面；确认后再同步修改 Skill 安装脚本、release manifest、安装结果、MCP 配置和测试。
