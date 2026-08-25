# pab-cli

`pab-cli` 是面向 Agent 的本地银行业务仿真 Demo。它不是平安银行官方客户端，不连接平安银行或任何第三方金融服务，不产生真实资金、授信、投资或支付结果。所有身份、账户、卡片、流水与账单均为合成数据；数据库可随时重建，不应保存真实或重要信息。

## 环境与启动

运行环境固定为 Python 3.12，核心无第三方运行时依赖。仓库内可直接运行：

```bash
./bin/pab-cli health
./bin/pab-cli capabilities
./bin/pab-cli account list
```

首次运行会自动创建 `./data/pab-cli.sqlite3` 并装载 baseline fixture。路径优先级为 `--db`、`PAB_CLI_DB`、默认路径。文件损坏、不是 SQLite 或 schema 不兼容时会在 stderr 告警并直接重建，原 Demo 数据不会备份。

也可以安装开发环境：

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
```

CLI 仅向 stdout 输出单个 JSON envelope；诊断写 stderr。金额均为人民币分，例如 `128840` 表示 `1288.40 CNY`。

## 公开命令

```text
pab-cli health
pab-cli capabilities
pab-cli profile show
pab-cli account list
pab-cli transaction list [filters] [--limit N] [--cursor CURSOR]
pab-cli payee list
pab-cli transfer quote|commit
pab-cli bill list|pay-quote|pay-commit
pab-cli card statement|repay-quote|repay-commit
pab-cli loan repayment-plan
pab-cli audit list|export
pab-cli mcp serve
```

所有资金写入必须遵循 `quote -> Host 向最终用户展示摘要并取得明确确认 -> commit`。quote 返回十分钟有效的一次性确认 token；commit 还必须传 `--confirmed` 和在对应操作内唯一的 `--idempotency-key`。相同请求重试回放原结果，不重复记账；同一幂等键用于不同报价会被拒绝。

示例：

```bash
./bin/pab-cli transfer quote \
  --source-account-id acct_checking_001 \
  --payee-id payee_zhou_001 \
  --amount-minor 128840

./bin/pab-cli transfer commit \
  --quote-id quote_xxx \
  --confirmation-token confirm_xxx \
  --confirmed \
  --idempotency-key agent-request-001
```

## MCP stdio

MCP Host 使用本地子进程启动：

```json
{
  "command": "/absolute/path/to/bin/pab-cli",
  "args": ["--db", "/absolute/path/to/data/pab-cli.sqlite3", "mcp", "serve"]
}
```

server 提供 `initialize`、`tools/list`、`tools/call`，工具使用稳定的 `pabank_` 前缀。全部 CLI 业务能力都有对应 tool，并共用数据库、领域服务、确认、幂等和错误契约。传输仅支持本地 stdio，不提供 HTTP、SSE、resources 或 prompts。

## Agent 一键安装 Skill

项目内的 [pab-cli-install Skill](skills/pab-cli-install/SKILL.md) 用于让 Agent 自动安装 CLI 并生成 MCP 配置。发布时先构建 wheel，再上传 wheel 获取“直接下载 URL”，然后生成带版本和 SHA-256 的 Skill bundle：

```bash
uv build
python3 scripts/package_pab_cli_skill.py \
  --wheel dist/pab_cli-0.1.0-py3-none-any.whl \
  --package-url 'https://your-cloud.example/download/pab_cli-0.1.0-py3-none-any.whl' \
  --output-dir dist
```

将 `dist/pab_cli-0.1.0-py3-none-any.whl` 上传到安装包网盘，将 `dist/pab-cli-install-skill-0.1.0.zip` 上传到 Skill 网盘。两个地址都必须是直接下载地址，不要使用网盘预览页。把 Skill bundle 地址提供给 Agent 后，Agent 会读取其中的 `release.json`，校验 wheel SHA-256，创建隔离环境，运行 `health`，并生成 MCP Host 配置。

Skill 安装脚本也支持离线验证：

```bash
python3 skills/pab-cli-install/scripts/install_pab_cli.py \
  --package-path /absolute/path/to/pab_cli-0.1.0-py3-none-any.whl \
  --sha256 '<wheel-sha256>' \
  --install-dir "$HOME/.local/share/pab-cli"
```

Skill 不会替用户把配置写入某个特定 MCP Host；它会生成 `mcp-config.json`，由 Agent 根据实际 Host 合并 `command` 和 `args`。安装过程会明确展示下载地址、版本、目标目录和校验结果，并要求用户授权下载及执行。

## 演示与测试

一键执行固定时钟、固定 seed 的完整演示：

```bash
bash scripts/demo_executive.sh
```

内部 fixture harness 可用于测试，但不是公开客户端能力：

```bash
python3 scripts/reset_fixture.py --db /tmp/pab.sqlite3 --scenario baseline --seed 42
```

验证：

```bash
python -m pytest
python -m ruff check .
bash -n bin/pab-cli scripts/demo_executive.sh
```

## 首版边界

- 单合成用户、CNY、单本地 SQLite、默认单进程低并发。
- 转账确认后即时模拟入账，无预约、异步清算、撤销或真实支付。
- 生活账单仅支持预置水电、话费和平台账单全额支付。
- 信用卡不计算循环利息、违约金或分期。
- 贷款只进行等额本息试算，不创建贷款账户或申请。
- 不提供现金流、财富、HTTP API、人类交互 UI 或公开场景/时钟控制命令。
- 审计是 Demo 级 append-only 日志，不提供哈希链、篡改检测或不可抵赖保证。

完整产品范围见 [PRD.md](PRD.md)，实现取舍见 [TECH_DESIGN.md](TECH_DESIGN.md)。
