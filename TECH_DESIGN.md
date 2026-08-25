# pab-cli 技术设计

## 1. 实施基线

本实现以 `PRD.md` 1.0（Approved）为产品权威，Python 3.12 标准库承担核心业务、SQLite 持久化和 JSON CLI，`bin/pab-cli` 只定位源码并转发参数。MCP 是调用同一应用服务的 stdio 适配器。

目标文档中超出或冲突于 PRD 的条目按以下方式收敛：

| 目标文档条目 | 首版技术解释 |
|---|---|
| table 输出 | PRD 固定 JSON-only，因此不实现 |
| `init/scenario/time/reset` 公共命令 | 仅保留内部 fixture harness，CLI/MCP 不暴露 |
| transfer status/cancel 与异步状态 | 首版确认后即时入账，不公开 status/cancel |
| 贷款账户 | 贷款仅为无副作用的等额本息计算器 |
| 燃气、部分缴费、丰富账单状态 | 只实现预置水电、话费、平台账单和全额缴费 |
| cashflow、wealth | 属于 PRD P4，首版不公开 |
| audit verify/篡改检测 | PRD 明确为普通 append-only 审计，不提供哈希链或 verify |
| WAL、生产并发与恢复 | 按 PRD 的单进程、低并发 Demo 假设实施 |
| `baseline/low_balance/overdue/executive` 公共重置 | fixture 存在并供测试/演示 harness 使用，不构成客户端能力 |

## 2. 分层与依赖

```text
bin/pab-cli -> cli.py / mcp/server.py -> BankService -> Database -> SQLite
                                           |
                                           +-> 纯领域计算（金额、费用、贷款）
```

- 适配层只解析协议并包装统一 envelope。
- `BankService` 负责用例、校验、事务、幂等和审计。
- `Database` 负责 schema、fixture bootstrap 和通用查询；CLI 不包含 SQL。
- 测试通过显式 Clock 与内部 reset API 获得确定性。

## 3. 数据与账本

用户资产账户和隐藏系统账户都进入 `accounts`。`ledger_lines.amount_minor` 使用有符号整数：用户账户增加为正、减少为负；每个 `POSTED` 交易的所有行合计必须为零。账户余额永远由分录聚合得到，不维护可漂移的余额缓存。

启动时执行完整性与 `app_meta.schema_version` 检查。文件缺失则创建并装载 baseline；非 SQLite、损坏或版本不兼容则向 stderr 警告并重建，不备份 Demo 数据。

## 4. 报价、确认与幂等

资金变更统一走 `quote -> Host 用户确认 -> commit`。quote 固化请求、规则和业务快照，返回 `flow_id` 及一次性 token；SQLite 只保存 token SHA-256。commit 校验：

1. 先按 `(operation, idempotency_key)` 查成功结果，相同请求回放原结果；
2. 校验 `confirmed=true`、报价、未过期和 token；
3. 重算业务快照，变化则返回 `QUOTE_STALE`；
4. 在同一事务内写分录、业务状态、token 消费、幂等结果和审计。

报价和失败变更尝试写 append-only 审计。普通只读不写审计。

## 5. MCP

MCP server 实现本地 newline-delimited JSON-RPC 2.0 的 `initialize`、`notifications/initialized`、`tools/list` 和 `tools/call`。业务错误仍是合法的 `tools/call` result，`isError=true`；协议错误才使用 JSON-RPC error。所有工具与公开 CLI 一一映射，输入 schema 使用 `additionalProperties: false`，工具描述显式给出查询/写入、确认与幂等要求。

## 6. Demo 约束

本项目不是官方客户端，不联网也不产生真实资金结果。确认 token 是流程防护，不是强身份认证。fixture 数据可重建、可丢弃，审计不具备不可抵赖或篡改检测能力。

## 7. 待确认变更

`PRD.md` 附录 B 的 CR-001 提议用本地 HTML 交易密码验证页替代直接引导用户回复确认。该变更尚未批准，当前实现不启动本地 HTML/HTTP 验证服务，也不接受交易密码；待确认地址方案、页面托管方和凭据回传协议后，再更新 CLI/MCP 契约和确认状态机。

`PRD.md` 附录 B 的 CR-002 进一步定义 `account_key` 为需要远程 Mock 服务验证的账户访问凭据：验证成功后返回一次性本地 HTML 验密入口，客户完成 Demo 交易密码验证后才继续安装。该变更尚未批准，当前 Skill 不调用远程验证服务、不索取、不存储也不传递 `account_key`；待远程接口、页面回传和凭据生命周期确定后，再实现安装激活流程。
