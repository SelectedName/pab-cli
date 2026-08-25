from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from pab_cli.application import invoke
from pab_cli.db import Database
from pab_cli.errors import PabError, invalid
from pab_cli.protocol import error_envelope, success_envelope
from pab_cli.service import BankService
from pab_cli.util import new_id, runtime_clock


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise invalid(message)


def build_parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(prog="pab-cli", description="本地合成银行业务 Demo")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("health")
    commands.add_parser("capabilities")

    profile = commands.add_parser("profile")
    profile.add_subparsers(dest="action", required=True).add_parser("show")

    account = commands.add_parser("account")
    account.add_subparsers(dest="action", required=True).add_parser("list")

    transaction = commands.add_parser("transaction")
    transaction_sub = transaction.add_subparsers(dest="action", required=True)
    transaction_list = transaction_sub.add_parser("list")
    transaction_list.add_argument("--account-id")
    transaction_list.add_argument("--date-from")
    transaction_list.add_argument("--date-to")
    transaction_list.add_argument("--category")
    transaction_list.add_argument("--status")
    add_pagination(transaction_list)

    payee = commands.add_parser("payee")
    payee.add_subparsers(dest="action", required=True).add_parser("list")

    transfer = commands.add_parser("transfer")
    transfer_sub = transfer.add_subparsers(dest="action", required=True)
    transfer_quote = transfer_sub.add_parser("quote")
    transfer_quote.add_argument("--source-account-id", required=True)
    transfer_quote.add_argument("--amount-minor", required=True, type=int)
    destination = transfer_quote.add_mutually_exclusive_group(required=True)
    destination.add_argument("--destination-account-id")
    destination.add_argument("--payee-id")
    add_commit_parser(transfer_sub.add_parser("commit"))

    bill = commands.add_parser("bill")
    bill_sub = bill.add_subparsers(dest="action", required=True)
    bill_sub.add_parser("list")
    bill_quote = bill_sub.add_parser("pay-quote")
    bill_quote.add_argument("--bill-id", required=True)
    bill_quote.add_argument("--source-account-id", required=True)
    add_commit_parser(bill_sub.add_parser("pay-commit"))

    card = commands.add_parser("card")
    card_sub = card.add_subparsers(dest="action", required=True)
    card_sub.add_parser("statement")
    card_quote = card_sub.add_parser("repay-quote")
    card_quote.add_argument("--statement-id", required=True)
    card_quote.add_argument("--source-account-id", required=True)
    card_quote.add_argument("--payment-type", required=True, choices=("FULL", "MINIMUM", "CUSTOM"))
    card_quote.add_argument("--amount-minor", type=int)
    add_commit_parser(card_sub.add_parser("repay-commit"))

    loan = commands.add_parser("loan")
    loan_sub = loan.add_subparsers(dest="action", required=True)
    plan = loan_sub.add_parser("repayment-plan")
    plan.add_argument("--principal-minor", required=True, type=int)
    plan.add_argument("--annual-rate-bps", required=True, type=int)
    plan.add_argument("--months", required=True, type=int)
    plan.add_argument("--first-payment-date", required=True)

    audit = commands.add_parser("audit")
    audit_sub = audit.add_subparsers(dest="action", required=True)
    audit_list = audit_sub.add_parser("list")
    add_pagination(audit_list)
    audit_sub.add_parser("export")

    mcp = commands.add_parser("mcp")
    mcp.add_subparsers(dest="action", required=True).add_parser("serve")
    return parser


def add_pagination(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--cursor")


def add_commit_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--quote-id", required=True)
    parser.add_argument("--confirmation-token", required=True)
    parser.add_argument("--confirmed", action="store_true")
    parser.add_argument("--idempotency-key", required=True)


def extract_globals(argv: list[str]) -> tuple[list[str], str, str]:
    cleaned: list[str] = []
    db_path = os.environ.get("PAB_CLI_DB", "./data/pab-cli.sqlite3")
    request_id = new_id("req")
    index = 0
    while index < len(argv):
        item = argv[index]
        if item in {"--db", "--request-id"}:
            if index + 1 >= len(argv):
                raise invalid(f"{item} 缺少值")
            if item == "--db":
                db_path = argv[index + 1]
            else:
                request_id = argv[index + 1]
            index += 2
            continue
        if item.startswith("--db="):
            db_path = item.split("=", 1)[1]
        elif item.startswith("--request-id="):
            request_id = item.split("=", 1)[1]
        else:
            cleaned.append(item)
        index += 1
    return cleaned, db_path, request_id


def namespace_operation(namespace: argparse.Namespace) -> tuple[str, dict]:
    values = vars(namespace).copy()
    command = values.pop("command")
    action = values.pop("action", None)
    operation = f"{command}.{action}" if action else command
    return operation, {
        key.replace("-", "_"): value for key, value in values.items() if value is not None
    }


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    request_id = new_id("req")
    db: Database | None = None
    try:
        cleaned, db_path, request_id = extract_globals(raw)
        namespace = build_parser().parse_args(cleaned)
        operation, arguments = namespace_operation(namespace)
        if operation == "mcp.serve":
            from pab_cli.mcp.server import serve

            return serve(Path(db_path))
        clock = runtime_clock()
        db = Database(Path(db_path), clock=clock)
        service = BankService(db, actor="cli", request_id=request_id, clock=clock)
        result = invoke(service, operation, arguments)
        emit(success_envelope(result, request_id, as_of=service.now()))
        return 0
    except PabError as exc:
        emit(error_envelope(exc, request_id))
        return exc.exit_code
    except sqlite3.Error:
        error = PabError("STORAGE_ERROR", "本地数据库操作失败", retryable=True, exit_code=6)
        emit(error_envelope(error, request_id))
        return 6
    except Exception:
        error = PabError("INTERNAL_ERROR", "发生未预期错误", exit_code=7)
        emit(error_envelope(error, request_id))
        return 7
    finally:
        if db is not None:
            db.close()


if __name__ == "__main__":
    raise SystemExit(main())
