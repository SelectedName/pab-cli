from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from conftest import MutableClock

from pab_cli.db import reset_database
from pab_cli.mcp.server import TOOLS, MCPServer
from pab_cli.service import PUBLIC_OPERATIONS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CLI = PROJECT_ROOT / "bin" / "pab-cli"


def run_cli(db_path: Path, *args: str):
    result = subprocess.run(
        [str(CLI), "--db", str(db_path), *args],
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        check=False,
        env=os.environ.copy(),
    )
    return result, json.loads(result.stdout)


def test_cli_is_json_only_and_does_not_expose_control_commands(tmp_path):
    db_path = tmp_path / "cli.sqlite3"
    result, payload = run_cli(db_path, "health")
    assert result.returncode == 0
    assert result.stderr == ""
    assert payload["ok"] is True
    result, payload = run_cli(db_path, "scenario", "reset")
    assert result.returncode == 2
    assert payload["error"]["code"] == "INVALID_ARGUMENT"


def test_cli_storage_persists_across_processes(tmp_path):
    db_path = tmp_path / "persist.sqlite3"
    _, before = run_cli(db_path, "account", "list")
    _, after = run_cli(db_path, "account", "list")
    assert before["data"] == after["data"]


def test_mcp_handshake_and_tool_parity(tmp_path):
    db_path = tmp_path / "mcp.sqlite3"
    server = MCPServer(db_path)
    try:
        initialized = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "clientInfo": {"name": "pytest-host", "version": "1"},
                },
            }
        )
        assert initialized["result"]["protocolVersion"] == "2025-03-26"
        listed = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert len(listed["result"]["tools"]) == 17
        assert all(item["name"].startswith("pabank_") for item in TOOLS)
        assert all(item["inputSchema"]["additionalProperties"] is False for item in TOOLS)
        assert {item["_meta"]["operation"] for item in TOOLS} == {
            item[0] for item in PUBLIC_OPERATIONS
        }
    finally:
        server.close()


def test_mcp_core_quote_confirm_commit_flow(tmp_path):
    db_path = tmp_path / "mcp-flow.sqlite3"
    clock = MutableClock()
    prepared = reset_database(db_path, clock=clock)
    prepared.close()
    server = MCPServer(db_path)
    try:
        quote_response = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "pabank_transfer_quote",
                    "arguments": {
                        "source_account_id": "acct_checking_001",
                        "payee_id": "payee_chen_001",
                        "amount_minor": 1234,
                    },
                },
            }
        )
        quote = quote_response["result"]["structuredContent"]["data"]
        commit_response = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "pabank_transfer_commit",
                    "arguments": {
                        "quote_id": quote["quote_id"],
                        "confirmation_token": quote["confirmation"]["confirmation_token"],
                        "confirmed": True,
                        "idempotency_key": "mcp-transfer-1",
                    },
                },
            }
        )
        result = commit_response["result"]
        assert result["isError"] is False
        assert result["structuredContent"]["data"]["status"] == "COMPLETED"
        assert result["structuredContent"]["meta"]["side_effects"] is True
    finally:
        server.close()


def test_mcp_stdio_stdout_contains_only_json_rpc(tmp_path):
    db_path = tmp_path / "stdio.sqlite3"
    messages = "\n".join(
        [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "clientInfo": {"name": "harness", "version": "1"},
                    },
                }
            ),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            "",
        ]
    )
    result = subprocess.run(
        [str(CLI), "--db", str(db_path), "mcp", "serve"],
        input=messages,
        text=True,
        capture_output=True,
        check=False,
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["jsonrpc"] == "2.0" for line in lines)
    assert result.stderr == ""
