from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from pab_cli.application import invoke
from pab_cli.db import Database
from pab_cli.errors import PabError, invalid
from pab_cli.protocol import error_envelope, success_envelope
from pab_cli.service import BankService
from pab_cli.util import new_id, runtime_clock

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def object_schema(properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties or {},
        "required": required or [],
        "additionalProperties": False,
    }


STRING = {"type": "string", "minLength": 1}
POSITIVE_INT = {"type": "integer", "minimum": 1}
PAGINATION = {
    "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
    "cursor": STRING,
}
COMMIT_PROPERTIES = {
    "quote_id": STRING,
    "confirmation_token": STRING,
    "confirmed": {"type": "boolean", "const": True},
    "idempotency_key": STRING,
}
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "data": {},
        "error": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "message": {"type": "string"},
                "retryable": {"type": "boolean"},
                "details": {"type": "object"},
            },
            "required": ["code", "message", "retryable", "details"],
        },
        "meta": {
            "type": "object",
            "properties": {
                "request_id": {"type": "string"},
                "schema_version": {"type": "string"},
                "simulation": {"type": "boolean"},
                "side_effects": {"type": "boolean"},
                "as_of": {"type": "string"},
                "audit_id": {"type": "string"},
                "replayed": {"type": "boolean"},
                "warnings": {"type": "array"},
            },
            "required": ["request_id", "schema_version", "simulation"],
        },
    },
    "required": ["ok", "meta"],
}
TRANSFER_QUOTE_SCHEMA = object_schema(
    {
        "source_account_id": STRING,
        "amount_minor": POSITIVE_INT,
        "destination_account_id": STRING,
        "payee_id": STRING,
    },
    ["source_account_id", "amount_minor"],
)
TRANSFER_QUOTE_SCHEMA["oneOf"] = [
    {"required": ["destination_account_id"], "not": {"required": ["payee_id"]}},
    {"required": ["payee_id"], "not": {"required": ["destination_account_id"]}},
]
CARD_REPAY_QUOTE_SCHEMA = object_schema(
    {
        "statement_id": STRING,
        "source_account_id": STRING,
        "payment_type": {"type": "string", "enum": ["FULL", "MINIMUM", "CUSTOM"]},
        "amount_minor": POSITIVE_INT,
    },
    ["statement_id", "source_account_id", "payment_type"],
)
CARD_REPAY_QUOTE_SCHEMA["allOf"] = [
    {
        "if": {"properties": {"payment_type": {"const": "CUSTOM"}}},
        "then": {"required": ["amount_minor"]},
    }
]


def tool(
    name: str,
    operation: str,
    description: str,
    schema: dict,
    *,
    writes: bool = False,
    confirmation: bool = False,
) -> dict:
    mode = "变更操作" if writes else "查询/报价操作"
    confirmation_text = "必须先报价并取得最终用户确认。" if confirmation else "不需要用户确认。"
    return {
        "name": name,
        "description": (
            f"{description} {mode}；{confirmation_text}仅操作本地合成数据，不连接真实银行。"
        ),
        "inputSchema": schema,
        "outputSchema": OUTPUT_SCHEMA,
        "annotations": {
            "title": name,
            "readOnlyHint": not writes,
            "destructiveHint": writes,
            "idempotentHint": writes,
            "openWorldHint": False,
        },
        "_meta": {
            "operation": operation,
            "simulationOnly": True,
            "changesLedger": writes,
            "requiresConfirmation": confirmation,
            "requiresIdempotencyKey": writes,
            "quoteExpiresInSeconds": 600 if confirmation else None,
        },
    }


TOOLS = [
    tool("pabank_health", "health", "检查进程、数据库和 fixture 版本。", object_schema()),
    tool("pabank_capabilities", "capabilities", "列出全部公开业务能力及副作用。", object_schema()),
    tool("pabank_profile_get", "profile.show", "读取最小化的合成客户资料。", object_schema()),
    tool("pabank_accounts_list", "account.list", "查询账户、余额和资产总览。", object_schema()),
    tool(
        "pabank_transactions_list",
        "transaction.list",
        "按账户、日期、类别和状态分页查询流水。",
        object_schema(
            {
                "account_id": STRING,
                "date_from": {"type": "string", "format": "date"},
                "date_to": {"type": "string", "format": "date"},
                "category": STRING,
                "status": STRING,
            }
            | PAGINATION
        ),
    ),
    tool("pabank_payees_list", "payee.list", "查询预置合成收款人及掩码账户。", object_schema()),
    tool(
        "pabank_transfer_quote",
        "transfer.quote",
        "生成自有账户或预置收款人转账报价，返回费用、限额、余额变化、十分钟有效期和确认凭据。不得直接入账。",
        TRANSFER_QUOTE_SCHEMA,
        confirmation=True,
    ),
    tool(
        "pabank_transfer_commit",
        "transfer.commit",
        "提交已确认的转账报价。Host 必须回传报价绑定的一次性 token、confirmed=true 和幂等键；过期或状态变化时重新报价。",
        object_schema(COMMIT_PROPERTIES, list(COMMIT_PROPERTIES)),
        writes=True,
        confirmation=True,
    ),
    tool("pabank_bills_list", "bill.list", "查询预置生活账单、到期日和未付金额。", object_schema()),
    tool(
        "pabank_bill_pay_quote",
        "bill.pay-quote",
        "生成生活账单全额缴费报价；仅借记账户可支付，不得直接入账。",
        object_schema(
            {"bill_id": STRING, "source_account_id": STRING},
            ["bill_id", "source_account_id"],
        ),
        confirmation=True,
    ),
    tool(
        "pabank_bill_pay_commit",
        "bill.pay-commit",
        "提交已确认的生活账单缴费报价；需一次性 token、confirmed=true 和幂等键。",
        object_schema(COMMIT_PROPERTIES, list(COMMIT_PROPERTIES)),
        writes=True,
        confirmation=True,
    ),
    tool(
        "pabank_card_statement",
        "card.statement",
        "查询信用卡当前账单、最低还款和可用额度。",
        object_schema(),
    ),
    tool(
        "pabank_card_repay_quote",
        "card.repay-quote",
        "生成信用卡全额、最低额或自定义还款报价；仅借记账户可还款。",
        CARD_REPAY_QUOTE_SCHEMA,
        confirmation=True,
    ),
    tool(
        "pabank_card_repay_commit",
        "card.repay-commit",
        "提交已确认的信用卡还款报价；需一次性 token、confirmed=true 和幂等键。",
        object_schema(COMMIT_PROPERTIES, list(COMMIT_PROPERTIES)),
        writes=True,
        confirmation=True,
    ),
    tool(
        "pabank_loan_repayment_plan",
        "loan.repayment-plan",
        "计算 1-360 期等额本息还款计划，无业务写入副作用。",
        object_schema(
            {
                "principal_minor": POSITIVE_INT,
                "annual_rate_bps": {"type": "integer", "minimum": 0, "maximum": 10000},
                "months": {"type": "integer", "minimum": 1, "maximum": 360},
                "first_payment_date": {"type": "string", "format": "date"},
            },
            ["principal_minor", "annual_rate_bps", "months", "first_payment_date"],
        ),
    ),
    tool(
        "pabank_audit_list",
        "audit.list",
        "分页查询报价、提交和失败变更尝试的审计记录。",
        object_schema(PAGINATION),
    ),
    tool(
        "pabank_audit_export",
        "audit.export",
        "在统一 JSON envelope 中导出全部 Demo 审计记录。",
        object_schema(),
    ),
]

TOOL_BY_NAME = {item["name"]: item for item in TOOLS}


class MCPServer:
    def __init__(self, db_path: Path) -> None:
        self.clock = runtime_clock()
        self.db = Database(db_path, clock=self.clock)
        self.client_name = "mcp-host"

    def close(self) -> None:
        self.db.close()

    def handle(self, request: dict) -> dict | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return self._error(
                request.get("id") if isinstance(request, dict) else None, -32600, "Invalid Request"
            )
        method = request.get("method")
        request_id = request.get("id")
        if method and method.startswith("notifications/"):
            return None
        if method == "initialize":
            params = request.get("params") or {}
            client = params.get("clientInfo") or {}
            self.client_name = str(client.get("name") or "mcp-host")[:80]
            requested = params.get("protocolVersion")
            protocol = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": protocol,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "pab-cli", "version": "0.1.0"},
                    "instructions": "本地银行业务仿真。所有资金变更必须 quote 后由 Host 取得最终用户确认，再使用确认凭据 commit。",
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            return self._call(request_id, request.get("params") or {})
        return self._error(request_id, -32601, "Method not found")

    def _call(self, rpc_id, params: dict) -> dict:
        name = params.get("name")
        arguments = params.get("arguments") or {}
        spec = TOOL_BY_NAME.get(name)
        if spec is None:
            return self._error(rpc_id, -32602, "Unknown tool")
        tool_request_id = new_id("req")
        try:
            self._validate(spec["inputSchema"], arguments)
            service = BankService(
                self.db,
                actor=f"mcp:{self.client_name}",
                request_id=tool_request_id,
                clock=self.clock,
            )
            result = invoke(service, spec["_meta"]["operation"], arguments)
            envelope = success_envelope(result, tool_request_id, as_of=service.now())
            is_error = False
        except PabError as exc:
            envelope = error_envelope(exc, tool_request_id)
            is_error = True
        except sqlite3.Error:
            exc = PabError("STORAGE_ERROR", "本地数据库操作失败", retryable=True, exit_code=6)
            envelope = error_envelope(exc, tool_request_id)
            is_error = True
        except Exception:
            exc = PabError("INTERNAL_ERROR", "发生未预期错误", exit_code=7)
            envelope = error_envelope(exc, tool_request_id)
            is_error = True
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(envelope, ensure_ascii=False, separators=(",", ":")),
                    }
                ],
                "structuredContent": envelope,
                "isError": is_error,
            },
        }

    @staticmethod
    def _validate(schema: dict, value: object) -> None:
        if not isinstance(value, dict):
            raise invalid("MCP tools/call arguments 必须是对象")
        properties = schema.get("properties", {})
        unknown = set(value) - set(properties)
        if unknown:
            raise invalid("包含未定义参数", parameters=sorted(unknown))
        missing = set(schema.get("required", [])) - set(value)
        if missing:
            raise invalid("缺少必填参数", parameters=sorted(missing))
        for key, item in value.items():
            expected = properties[key].get("type")
            if expected == "string" and not isinstance(item, str):
                raise invalid("参数类型错误", parameter=key, expected="string")
            if expected == "integer" and (not isinstance(item, int) or isinstance(item, bool)):
                raise invalid("参数类型错误", parameter=key, expected="integer")
            if expected == "boolean" and not isinstance(item, bool):
                raise invalid("参数类型错误", parameter=key, expected="boolean")
            if "const" in properties[key] and item != properties[key]["const"]:
                raise invalid("参数值不符合约束", parameter=key)
            if "enum" in properties[key] and item not in properties[key]["enum"]:
                raise invalid("参数值不在允许范围", parameter=key)

    @staticmethod
    def _error(request_id, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def serve(db_path: Path) -> int:
    server: MCPServer | None = None
    try:
        server = MCPServer(db_path)
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                request = json.loads(line)
                response = server.handle(request)
            except json.JSONDecodeError:
                response = MCPServer._error(None, -32700, "Parse error")
            if response is not None:
                sys.stdout.write(
                    json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
                sys.stdout.flush()
        return 0
    except sqlite3.Error:
        print("pab-cli MCP: database initialization failed", file=sys.stderr)
        return 6
    finally:
        if server is not None:
            server.close()
