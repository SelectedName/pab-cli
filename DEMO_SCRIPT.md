# executive 演示脚本

## 目的

展示 Agent 可以仅依据结构化能力描述完成查询、报价、Host 确认、提交和核对。所有操作发生在本地合成数据中；不连接真实银行，也不会产生真实资金结果。

## 运行

```bash
bash scripts/demo_executive.sh
```

可选第一个参数指定 Demo 数据库：

```bash
bash scripts/demo_executive.sh /tmp/my-pab-demo.sqlite3
```

脚本通过内部 harness 将数据库重置为 `executive` fixture，固定时钟为 `2026-08-25T09:00:00Z`、seed 为 `42`，因此不依赖网络或真实当前时间。该 reset 不是 CLI/MCP 公共能力。

## 讲解顺序

1. `capabilities` 展示全部操作的副作用、确认和幂等要求。
2. `profile show` 与 `account list` 展示合成客户、借记/储蓄/信用卡总览。
3. `transaction list` 展示 75 天内的合理消费、薪资和余额分录。
4. `payee list` 展示两个预置收款人。
5. `transfer quote` 返回费用、限额、来源/目标掩码、before/after 和十分钟有效期。
6. 脚本明确标出由 Host 向最终用户展示摘要并取得确认的边界。
7. `transfer commit` 回传一次性 token、`confirmed=true` 与幂等键并即时模拟入账。
8. 再查账户与流水，核对扣款及交易号。
9. `card statement` 展示账单、最低还款公式和可用额度。
10. 完成一次最低额 quote/commit，还款后额度同步恢复。
11. 发起一笔超过可用余额的报价，得到 `INSUFFICIENT_FUNDS`，不产生业务分录。
12. 计算等额本息贷款计划并查询审计，核对报价、提交和失败尝试。

脚本故意不自动替最终用户做真实授权判断；`[演示中由 Host ... 确认]` 是演示断点，commit 使用的凭据来自前一步 quote。确认 token 仅是 Demo 流程防护，不是银行级身份认证。
