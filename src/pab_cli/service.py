from __future__ import annotations

import hashlib
import json
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext

from pab_cli.db import Database
from pab_cli.errors import PabError, invalid, not_found
from pab_cli.util import (
    decode_cursor,
    digest,
    encode_cursor,
    mask,
    new_id,
    parse_time,
    rfc3339,
    stable_json,
    utc_now,
)


@dataclass
class Result:
    data: dict | list
    audit_id: str | None = None
    replayed: bool = False
    side_effects: bool = False


PUBLIC_OPERATIONS = [
    ("health", False, False, False),
    ("capabilities", False, False, False),
    ("profile.show", False, False, False),
    ("account.list", False, False, False),
    ("transaction.list", False, False, False),
    ("payee.list", False, False, False),
    ("transfer.quote", False, True, False),
    ("transfer.commit", True, True, True),
    ("bill.list", False, False, False),
    ("bill.pay-quote", False, True, False),
    ("bill.pay-commit", True, True, True),
    ("card.statement", False, False, False),
    ("card.repay-quote", False, True, False),
    ("card.repay-commit", True, True, True),
    ("loan.repayment-plan", False, False, False),
    ("audit.list", False, False, False),
    ("audit.export", False, False, False),
]


class BankService:
    def __init__(
        self,
        db: Database,
        *,
        actor: str = "cli",
        request_id: str | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.db = db
        self.actor = actor
        self.request_id = request_id or new_id("req")
        self.clock = clock

    def now(self) -> datetime:
        return self.clock()

    def health(self) -> Result:
        check = self.db.conn.execute("PRAGMA quick_check").fetchone()[0]
        return Result(
            {
                "status": "ok" if check == "ok" else "degraded",
                "database": "ready" if check == "ok" else "invalid",
                "schema_version": "1",
                "fixture_version": self.db.fixture_version(),
                "simulation": True,
            }
        )

    def capabilities(self) -> Result:
        operations = []
        for name, changes, confirmation, idempotency in PUBLIC_OPERATIONS:
            operations.append(
                {
                    "name": name,
                    "input_version": "1",
                    "changes_ledger": changes,
                    "requires_confirmation": confirmation,
                    "requires_idempotency_key": idempotency,
                    "simulation_only": True,
                }
            )
        return Result({"operations": operations, "currency": "CNY"})

    def profile_show(self) -> Result:
        row = self.db.conn.execute("SELECT * FROM users LIMIT 1").fetchone()
        return Result(
            {
                "user_id": row["user_id"],
                "display_name": row["display_name"],
                "customer_level": row["customer_level"],
                "risk_level": row["risk_level"],
                "simulation": True,
            }
        )

    def account_list(self) -> Result:
        rows = self.db.conn.execute(
            "SELECT * FROM accounts WHERE is_hidden = 0 ORDER BY account_id"
        ).fetchall()
        statements = {
            row["account_id"]: row
            for row in self.db.conn.execute(
                "SELECT c.account_id, c.credit_limit_minor, s.amount_minor, s.paid_minor "
                "FROM credit_cards c JOIN card_statements s ON s.card_id = c.card_id"
            ).fetchall()
        }
        accounts = []
        for row in rows:
            if row["type"] == "CREDIT_CARD":
                statement = statements[row["account_id"]]
                outstanding = statement["amount_minor"] - statement["paid_minor"]
                balance = -outstanding
                available = statement["credit_limit_minor"] - outstanding
            else:
                balance = self.db.balance(row["account_id"])
                available = balance
            accounts.append(
                {
                    "account_id": row["account_id"],
                    "name": row["name"],
                    "type": row["type"],
                    "masked_account": mask(row["account_number"]),
                    "status": row["status"],
                    "balance_minor": balance,
                    "available_balance_minor": available,
                    "currency": row["currency"],
                }
            )
        total = sum(a["balance_minor"] for a in accounts)
        return Result({"accounts": accounts, "net_assets_minor": total, "currency": "CNY"})

    def transaction_list(
        self,
        *,
        account_id: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        category: str | None = None,
        status: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Result:
        limit = self._limit(limit)
        clauses = ["a.user_id IS NOT NULL", "a.is_hidden = 0", "a.type != 'CREDIT_CARD'"]
        params: list[object] = []
        if account_id:
            self._account(account_id, transfer_only=True)
            clauses.append("l.account_id = ?")
            params.append(account_id)
        if date_from:
            clauses.append("t.posted_at >= ?")
            params.append(self._date_boundary(date_from, end=False))
        if date_to:
            clauses.append("t.posted_at <= ?")
            params.append(self._date_boundary(date_to, end=True))
        if category:
            clauses.append("t.category = ?")
            params.append(category.upper())
        if status:
            clauses.append("t.status = ?")
            params.append(status.upper())
        if cursor:
            parts = decode_cursor(cursor).split("|")
            if len(parts) != 3:
                raise invalid("cursor 格式无效")
            clauses.append(
                "(t.posted_at < ? OR (t.posted_at = ? AND t.transaction_id < ?) "
                "OR (t.posted_at = ? AND t.transaction_id = ? AND l.line_id < ?))"
            )
            params.extend([parts[0], parts[0], parts[1], parts[0], parts[1], int(parts[2])])
        sql = (
            "SELECT t.*, l.line_id, l.account_id, l.amount_minor, a.name AS account_name "
            "FROM ledger_transactions t JOIN ledger_lines l USING(transaction_id) "
            "JOIN accounts a USING(account_id) WHERE "
            + " AND ".join(clauses)
            + " ORDER BY t.posted_at DESC, t.transaction_id DESC, l.line_id DESC LIMIT ?"
        )
        params.append(limit + 1)
        rows = self.db.conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [
            {
                "transaction_id": row["transaction_id"],
                "operation_id": row["operation_id"],
                "account_id": row["account_id"],
                "account_name": row["account_name"],
                "kind": "CREDIT" if row["amount_minor"] > 0 else "DEBIT",
                "category": row["category"],
                "description": row["description"],
                "amount_minor": row["amount_minor"],
                "currency": "CNY",
                "status": row["status"],
                "posted_at": row["posted_at"],
            }
            for row in rows
        ]
        next_cursor = None
        if has_more and rows:
            row = rows[-1]
            next_cursor = encode_cursor(
                f"{row['posted_at']}|{row['transaction_id']}|{row['line_id']}"
            )
        return Result({"items": items, "next_cursor": next_cursor})

    def payee_list(self) -> Result:
        rows = self.db.conn.execute("SELECT * FROM payees ORDER BY payee_id").fetchall()
        return Result(
            {
                "payees": [
                    {
                        "payee_id": row["payee_id"],
                        "name": row["name"],
                        "bank_name": row["bank_name"],
                        "masked_account": mask(row["account_number"]),
                        "route": row["route"],
                        "status": row["status"],
                    }
                    for row in rows
                ]
            }
        )

    def transfer_quote(
        self,
        *,
        source_account_id: str,
        amount_minor: int,
        destination_account_id: str | None = None,
        payee_id: str | None = None,
    ) -> Result:
        redacted = {
            "source_account_id": source_account_id,
            "destination_account_id": destination_account_id,
            "payee_id": payee_id,
            "amount_minor": amount_minor,
        }
        try:
            if amount_minor <= 0:
                raise invalid("转账金额必须大于 0", amount_minor=amount_minor)
            if bool(destination_account_id) == bool(payee_id):
                raise invalid("必须且只能指定一个目标账户或收款人")
            source = self._active_account(source_account_id, transfer_only=True)
            rules = self.db.rules()
            if amount_minor > rules["single_limit_minor"]:
                raise PabError(
                    "LIMIT_EXCEEDED",
                    "转账金额超过单笔限额",
                    details={"single_limit_minor": rules["single_limit_minor"]},
                )
            fee = 0
            if destination_account_id:
                destination = self._active_account(destination_account_id, transfer_only=True)
                if destination["account_id"] == source["account_id"]:
                    raise invalid("来源账户与目标账户不能相同")
                destination_data = {
                    "type": "OWN_ACCOUNT",
                    "account_id": destination["account_id"],
                    "name": destination["name"],
                    "masked_account": mask(destination["account_number"]),
                }
                destination_balance = self.db.balance(destination["account_id"])
            else:
                payee = self._payee(payee_id or "")
                if payee["route"] == "EXTERNAL":
                    proportional = self._round_bps(amount_minor, rules["external_fee_bps"])
                    fee = min(
                        rules["external_fee_max_minor"],
                        max(rules["external_fee_min_minor"], proportional),
                    )
                else:
                    fee = rules["internal_fee_minor"]
                destination_data = {
                    "type": "PAYEE",
                    "payee_id": payee["payee_id"],
                    "name": payee["name"],
                    "bank_name": payee["bank_name"],
                    "masked_account": mask(payee["account_number"]),
                    "route": payee["route"],
                }
                destination_balance = None
            total = amount_minor + fee
            balance = self.db.balance(source_account_id)
            if balance < total:
                raise PabError(
                    "INSUFFICIENT_FUNDS",
                    "可用余额不足，无法完成本次转账",
                    details={"available_minor": balance, "required_minor": total},
                )
            day_start = self.now().date().isoformat()
            used = self.db.conn.execute(
                "SELECT COALESCE(SUM(-l.amount_minor), 0) FROM ledger_transactions t "
                "JOIN ledger_lines l USING(transaction_id) WHERE t.kind = 'TRANSFER' "
                "AND l.account_id = ? AND l.amount_minor < 0 AND substr(t.posted_at, 1, 10) = ?",
                (source_account_id, day_start),
            ).fetchone()[0]
            if used + amount_minor > rules["daily_limit_minor"]:
                raise PabError(
                    "LIMIT_EXCEEDED",
                    "转账金额超过当日累计限额",
                    details={
                        "daily_limit_minor": rules["daily_limit_minor"],
                        "used_minor": used,
                    },
                )
            request = {
                "source_account_id": source_account_id,
                "destination_account_id": destination_account_id,
                "payee_id": payee_id,
                "amount_minor": amount_minor,
                "fee_minor": fee,
            }
            snapshot = {
                "source_status": source["status"],
                "source_balance_minor": balance,
                "destination": destination_data,
                "destination_status": "ACTIVE",
                "destination_balance_minor": destination_balance,
                "rules": rules,
            }
            summary = {
                "amount_minor": amount_minor,
                "fee_minor": fee,
                "total_debit_minor": total,
                "currency": "CNY",
                "source_account": self._account_view(source),
                "destination": destination_data,
                "balance_before_minor": balance,
                "balance_after_minor": balance - total,
                "limit_check": {
                    "single_limit_minor": rules["single_limit_minor"],
                    "daily_limit_minor": rules["daily_limit_minor"],
                    "daily_used_minor": used,
                    "passed": True,
                },
            }
            if destination_balance is not None:
                summary["destination_balance_before_minor"] = destination_balance
                summary["destination_balance_after_minor"] = destination_balance + amount_minor
            return self._create_quote("transfer", request, snapshot, summary, redacted)
        except PabError as exc:
            self._audit_failure("transfer.quote", "QUOTE", source_account_id, redacted, exc)
            raise

    def transfer_commit(
        self,
        *,
        quote_id: str,
        confirmation_token: str,
        confirmed: bool,
        idempotency_key: str,
    ) -> Result:
        operation = "transfer"
        request_hash = digest({"quote_id": quote_id})
        redacted = {
            "quote_id": quote_id,
            "confirmed": confirmed,
            "idempotency_key": idempotency_key,
        }
        try:
            with self.db.transaction() as conn:
                replay = self._idempotency(conn, operation, idempotency_key, request_hash)
                if replay is not None:
                    return Result(replay, replayed=True)
                quote, request, snapshot = self._validated_quote(
                    conn, quote_id, operation, confirmation_token, confirmed
                )
                source = self._active_account(
                    request["source_account_id"], transfer_only=True, conn=conn
                )
                balance_before = self.db.balance(source["account_id"], conn)
                if (
                    source["status"] != snapshot["source_status"]
                    or balance_before != snapshot["source_balance_minor"]
                ):
                    raise self._stale()
                total = request["amount_minor"] + request["fee_minor"]
                if balance_before < total:
                    raise self._stale()
                operation_id = new_id("op")
                transaction_id = new_id("txn")
                now = rfc3339(self.now())
                destination = snapshot["destination"]
                if destination["type"] == "OWN_ACCOUNT":
                    current_destination = self._active_account(
                        destination["account_id"], transfer_only=True, conn=conn
                    )
                    destination_before = self.db.balance(current_destination["account_id"], conn)
                    if destination_before != snapshot["destination_balance_minor"]:
                        raise self._stale()
                else:
                    current_payee = conn.execute(
                        "SELECT * FROM payees WHERE payee_id = ?", (destination["payee_id"],)
                    ).fetchone()
                    if (
                        current_payee is None
                        or current_payee["status"] != snapshot["destination_status"]
                    ):
                        raise self._stale()
                conn.execute(
                    "INSERT INTO ledger_transactions VALUES (?, ?, 'TRANSFER', 'TRANSFER', ?, "
                    "'POSTED', ?, ?, ?)",
                    (
                        transaction_id,
                        operation_id,
                        f"转账至{destination['name']}",
                        now,
                        now,
                        stable_json({"destination": destination}),
                    ),
                )
                lines = [(transaction_id, source["account_id"], -total)]
                if destination["type"] == "OWN_ACCOUNT":
                    lines.append(
                        (transaction_id, destination["account_id"], request["amount_minor"])
                    )
                else:
                    lines.append((transaction_id, "sys_external", request["amount_minor"]))
                if request["fee_minor"]:
                    lines.append((transaction_id, "sys_fees", request["fee_minor"]))
                conn.executemany(
                    "INSERT INTO ledger_lines(transaction_id, account_id, amount_minor) VALUES (?, ?, ?)",
                    lines,
                )
                data = {
                    "operation_id": operation_id,
                    "transaction_id": transaction_id,
                    "status": "COMPLETED",
                    "amount_minor": request["amount_minor"],
                    "fee_minor": request["fee_minor"],
                    "currency": "CNY",
                    "source_account": self._account_view(source),
                    "destination": destination,
                    "balance_before_minor": balance_before,
                    "balance_after_minor": balance_before - total,
                    "created_at": now,
                    "posted_at": now,
                    "next_action": "查询账户余额和流水核对入账结果",
                }
                if destination["type"] == "OWN_ACCOUNT":
                    data["destination_balance_before_minor"] = destination_before
                    data["destination_balance_after_minor"] = (
                        destination_before + request["amount_minor"]
                    )
                audit_id = self._audit(
                    conn,
                    "transfer.commit",
                    "COMMIT",
                    quote_id,
                    redacted,
                    "SUCCESS",
                    {"balance_minor": balance_before},
                    {"balance_minor": balance_before - total, "transaction_id": transaction_id},
                )
                self._finish_commit(conn, quote, operation, idempotency_key, request_hash, data)
                return Result(data, audit_id=audit_id, side_effects=True)
        except PabError as exc:
            self._audit_failure("transfer.commit", "COMMIT", quote_id, redacted, exc)
            raise

    def bill_list(self) -> Result:
        rows = self.db.conn.execute("SELECT * FROM bills ORDER BY due_at, bill_id").fetchall()
        return Result({"bills": [self._bill_view(row) for row in rows]})

    def bill_pay_quote(self, *, bill_id: str, source_account_id: str) -> Result:
        redacted = {"bill_id": bill_id, "source_account_id": source_account_id}
        try:
            bill = self._bill(bill_id)
            source = self._active_account(source_account_id, transfer_only=True)
            if source["type"] != "CHECKING":
                raise invalid("生活账单只允许从借记账户支付")
            outstanding = bill["amount_minor"] - bill["paid_minor"]
            if outstanding <= 0:
                raise PabError("ALREADY_PAID", "该账单已结清")
            balance = self.db.balance(source_account_id)
            if balance < outstanding:
                raise PabError(
                    "INSUFFICIENT_FUNDS",
                    "可用余额不足，无法支付该账单",
                    details={"available_minor": balance, "required_minor": outstanding},
                )
            request = {
                "bill_id": bill_id,
                "source_account_id": source_account_id,
                "amount_minor": outstanding,
            }
            snapshot = {
                "bill_paid_minor": bill["paid_minor"],
                "bill_status": self._bill_view(bill)["status"],
                "source_balance_minor": balance,
                "source_status": source["status"],
            }
            summary = {
                "amount_minor": outstanding,
                "fee_minor": 0,
                "total_debit_minor": outstanding,
                "currency": "CNY",
                "source_account": self._account_view(source),
                "destination": {"bill_id": bill_id, "provider": bill["provider"]},
                "balance_before_minor": balance,
                "balance_after_minor": balance - outstanding,
            }
            return self._create_quote("bill_payment", request, snapshot, summary, redacted)
        except PabError as exc:
            self._audit_failure("bill.pay-quote", "QUOTE", bill_id, redacted, exc)
            raise

    def bill_pay_commit(
        self,
        *,
        quote_id: str,
        confirmation_token: str,
        confirmed: bool,
        idempotency_key: str,
    ) -> Result:
        return self._settlement_commit(
            operation="bill_payment",
            command="bill.pay-commit",
            quote_id=quote_id,
            confirmation_token=confirmation_token,
            confirmed=confirmed,
            idempotency_key=idempotency_key,
        )

    def card_statement(self) -> Result:
        row = self.db.conn.execute(
            "SELECT s.*, c.account_id, c.card_id, c.name, c.card_number, c.status AS card_status, "
            "c.credit_limit_minor FROM card_statements s JOIN credit_cards c USING(card_id) LIMIT 1"
        ).fetchone()
        items = self.db.conn.execute(
            "SELECT item_id, merchant, category, amount_minor, transaction_at "
            "FROM card_statement_items WHERE statement_id = ? ORDER BY transaction_at DESC",
            (row["statement_id"],),
        ).fetchall()
        outstanding = row["amount_minor"] - row["paid_minor"]
        return Result(
            {
                "card_id": row["card_id"],
                "account_id": row["account_id"],
                "name": row["name"],
                "masked_card": mask(row["card_number"]),
                "card_status": row["card_status"],
                "statement_id": row["statement_id"],
                "statement_at": row["statement_at"],
                "due_at": row["due_at"],
                "status": self._statement_status(row),
                "statement_amount_minor": row["amount_minor"],
                "paid_minor": row["paid_minor"],
                "outstanding_minor": outstanding,
                "minimum_payment_minor": self._minimum_payment(outstanding),
                "credit_limit_minor": row["credit_limit_minor"],
                "available_credit_minor": row["credit_limit_minor"] - outstanding,
                "currency": "CNY",
                "minimum_payment_rule": {
                    "version": "card-minimum-1",
                    "formula": "outstanding * 10%, ROUND_HALF_UP, minimum 1 minor unit",
                },
                "items": [dict(item) | {"currency": "CNY"} for item in items],
            }
        )

    def card_repay_quote(
        self,
        *,
        statement_id: str,
        source_account_id: str,
        payment_type: str,
        amount_minor: int | None = None,
    ) -> Result:
        redacted = {
            "statement_id": statement_id,
            "source_account_id": source_account_id,
            "payment_type": payment_type,
            "amount_minor": amount_minor,
        }
        try:
            row = self._statement(statement_id)
            source = self._active_account(source_account_id, transfer_only=True)
            if source["type"] != "CHECKING":
                raise invalid("信用卡还款只允许从借记账户支付")
            if row["card_status"] != "ACTIVE":
                raise PabError("ACCOUNT_UNAVAILABLE", "信用卡当前不可用")
            outstanding = row["amount_minor"] - row["paid_minor"]
            if outstanding <= 0:
                raise PabError("ALREADY_PAID", "该信用卡账单已结清")
            minimum = self._minimum_payment(outstanding)
            payment_type = payment_type.upper()
            if payment_type == "FULL":
                payment = outstanding
            elif payment_type == "MINIMUM":
                payment = minimum
            elif payment_type == "CUSTOM":
                if amount_minor is None or amount_minor <= 0:
                    raise invalid("自定义还款金额必须大于 0")
                payment = amount_minor
            else:
                raise invalid("payment_type 必须为 FULL、MINIMUM 或 CUSTOM")
            if payment > outstanding:
                raise PabError(
                    "AMOUNT_EXCEEDS_OUTSTANDING",
                    "还款金额超过当前未还金额",
                    details={"outstanding_minor": outstanding},
                )
            balance = self.db.balance(source_account_id)
            if balance < payment:
                raise PabError(
                    "INSUFFICIENT_FUNDS",
                    "可用余额不足，无法完成信用卡还款",
                    details={"available_minor": balance, "required_minor": payment},
                )
            request = {
                "statement_id": statement_id,
                "source_account_id": source_account_id,
                "payment_type": payment_type,
                "amount_minor": payment,
            }
            snapshot = {
                "statement_paid_minor": row["paid_minor"],
                "statement_status": self._statement_status(row),
                "source_balance_minor": balance,
                "source_status": source["status"],
            }
            available_before = row["credit_limit_minor"] - outstanding
            summary = {
                "amount_minor": payment,
                "fee_minor": 0,
                "total_debit_minor": payment,
                "currency": "CNY",
                "source_account": self._account_view(source),
                "destination": {
                    "statement_id": statement_id,
                    "masked_card": mask(row["card_number"]),
                },
                "balance_before_minor": balance,
                "balance_after_minor": balance - payment,
                "outstanding_before_minor": outstanding,
                "outstanding_after_minor": outstanding - payment,
                "available_credit_before_minor": available_before,
                "available_credit_after_minor": available_before + payment,
                "minimum_payment_minor": minimum,
            }
            return self._create_quote("card_repayment", request, snapshot, summary, redacted)
        except PabError as exc:
            self._audit_failure("card.repay-quote", "QUOTE", statement_id, redacted, exc)
            raise

    def card_repay_commit(
        self,
        *,
        quote_id: str,
        confirmation_token: str,
        confirmed: bool,
        idempotency_key: str,
    ) -> Result:
        return self._settlement_commit(
            operation="card_repayment",
            command="card.repay-commit",
            quote_id=quote_id,
            confirmation_token=confirmation_token,
            confirmed=confirmed,
            idempotency_key=idempotency_key,
        )

    def loan_repayment_plan(
        self,
        *,
        principal_minor: int,
        annual_rate_bps: int,
        months: int,
        first_payment_date: str,
    ) -> Result:
        if principal_minor <= 0:
            raise invalid("贷款本金必须大于 0")
        if not 1 <= months <= 360:
            raise invalid("贷款期数必须在 1 到 360 之间", months=months)
        if not 0 <= annual_rate_bps <= 10000:
            raise invalid("年利率必须在 0 到 10000 基点之间", annual_rate_bps=annual_rate_bps)
        try:
            first_date = date.fromisoformat(first_payment_date)
        except ValueError as exc:
            raise invalid("首次还款日必须为 YYYY-MM-DD") from exc
        with localcontext() as context:
            context.prec = 40
            principal = Decimal(principal_minor)
            monthly_rate = Decimal(annual_rate_bps) / Decimal(10000 * 12)
            if monthly_rate == 0:
                exact_payment = principal / months
            else:
                factor = (Decimal(1) + monthly_rate) ** months
                exact_payment = principal * monthly_rate * factor / (factor - Decimal(1))
            regular_payment = int(exact_payment.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            remaining = principal_minor
            total_interest = 0
            schedule = []
            for period in range(1, months + 1):
                interest = int(
                    (Decimal(remaining) * monthly_rate).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )
                if period == months:
                    principal_part = remaining
                    payment = principal_part + interest
                else:
                    payment = regular_payment
                    principal_part = min(remaining, payment - interest)
                remaining -= principal_part
                total_interest += interest
                schedule.append(
                    {
                        "period": period,
                        "payment_date": self._monthly_date(first_date, period - 1).isoformat(),
                        "payment_minor": payment,
                        "principal_minor": principal_part,
                        "interest_minor": interest,
                        "remaining_principal_minor": remaining,
                        "currency": "CNY",
                    }
                )
        return Result(
            {
                "principal_minor": principal_minor,
                "annual_rate_bps": annual_rate_bps,
                "months": months,
                "currency": "CNY",
                "repayment_method": "EQUAL_PRINCIPAL_AND_INTEREST",
                "regular_payment_minor": regular_payment,
                "total_interest_minor": total_interest,
                "total_payment_minor": principal_minor + total_interest,
                "calculation": {
                    "rule_version": "loan-epi-1",
                    "rounding": "ROUND_HALF_UP",
                    "last_installment_adjustment": True,
                    "month_end_clamp": True,
                },
                "schedule": schedule,
            }
        )

    def audit_list(self, *, limit: int = 50, cursor: str | None = None) -> Result:
        limit = self._limit(limit)
        params: list[object] = []
        where = ""
        if cursor:
            parts = decode_cursor(cursor).split("|")
            if len(parts) != 2:
                raise invalid("cursor 格式无效")
            where = "WHERE simulation_time < ? OR (simulation_time = ? AND audit_id < ?)"
            params.extend([parts[0], parts[0], parts[1]])
        params.append(limit + 1)
        rows = self.db.conn.execute(
            f"SELECT * FROM audit_events {where} "
            "ORDER BY simulation_time DESC, audit_id DESC LIMIT ?",
            params,
        ).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [self._audit_view(row) for row in rows]
        next_cursor = None
        if has_more and rows:
            next_cursor = encode_cursor(f"{rows[-1]['simulation_time']}|{rows[-1]['audit_id']}")
        return Result({"items": items, "next_cursor": next_cursor})

    def audit_export(self) -> Result:
        rows = self.db.conn.execute(
            "SELECT * FROM audit_events ORDER BY simulation_time, audit_id"
        ).fetchall()
        return Result({"events": [self._audit_view(row) for row in rows]})

    def _settlement_commit(
        self,
        *,
        operation: str,
        command: str,
        quote_id: str,
        confirmation_token: str,
        confirmed: bool,
        idempotency_key: str,
    ) -> Result:
        request_hash = digest({"quote_id": quote_id})
        redacted = {
            "quote_id": quote_id,
            "confirmed": confirmed,
            "idempotency_key": idempotency_key,
        }
        try:
            with self.db.transaction() as conn:
                replay = self._idempotency(conn, operation, idempotency_key, request_hash)
                if replay is not None:
                    return Result(replay, replayed=True)
                quote, request, snapshot = self._validated_quote(
                    conn, quote_id, operation, confirmation_token, confirmed
                )
                source = self._active_account(
                    request["source_account_id"], transfer_only=True, conn=conn
                )
                balance_before = self.db.balance(source["account_id"], conn)
                if (
                    balance_before != snapshot["source_balance_minor"]
                    or source["status"] != snapshot["source_status"]
                ):
                    raise self._stale()
                amount = request["amount_minor"]
                if balance_before < amount:
                    raise self._stale()
                operation_id = new_id("op")
                transaction_id = new_id("txn")
                now = rfc3339(self.now())
                if operation == "bill_payment":
                    bill = self._bill(request["bill_id"], conn=conn)
                    if (
                        bill["paid_minor"] != snapshot["bill_paid_minor"]
                        or self._bill_view(bill)["status"] != snapshot["bill_status"]
                    ):
                        raise self._stale()
                    new_paid = bill["paid_minor"] + amount
                    status = "PAID" if new_paid == bill["amount_minor"] else "PARTIALLY_PAID"
                    conn.execute(
                        "UPDATE bills SET paid_minor = ?, status = ? WHERE bill_id = ?",
                        (new_paid, status, bill["bill_id"]),
                    )
                    payment_id = new_id("payment")
                    destination = {"bill_id": bill["bill_id"], "provider": bill["provider"]}
                    counterparty = "sys_bills"
                    category = "BILL_PAYMENT"
                    description = f"缴费-{bill['provider']}"
                    after_business = {"bill_status": status, "paid_minor": new_paid}
                else:
                    statement = self._statement(request["statement_id"], conn=conn)
                    if (
                        statement["paid_minor"] != snapshot["statement_paid_minor"]
                        or self._statement_status(statement) != snapshot["statement_status"]
                    ):
                        raise self._stale()
                    new_paid = statement["paid_minor"] + amount
                    status = "PAID" if new_paid == statement["amount_minor"] else "PARTIALLY_PAID"
                    conn.execute(
                        "UPDATE card_statements SET paid_minor = ?, status = ? WHERE statement_id = ?",
                        (new_paid, status, statement["statement_id"]),
                    )
                    destination = {
                        "statement_id": statement["statement_id"],
                        "masked_card": mask(statement["card_number"]),
                    }
                    counterparty = "sys_cards"
                    category = "CARD_REPAYMENT"
                    description = "信用卡还款"
                    outstanding = statement["amount_minor"] - new_paid
                    after_business = {
                        "statement_status": status,
                        "paid_minor": new_paid,
                        "outstanding_minor": outstanding,
                        "available_credit_minor": statement["credit_limit_minor"] - outstanding,
                    }
                conn.execute(
                    "INSERT INTO ledger_transactions VALUES (?, ?, ?, ?, ?, 'POSTED', ?, ?, '{}')",
                    (
                        transaction_id,
                        operation_id,
                        "BILL_PAYMENT" if operation == "bill_payment" else "CARD_REPAYMENT",
                        category,
                        description,
                        now,
                        now,
                    ),
                )
                conn.executemany(
                    "INSERT INTO ledger_lines(transaction_id, account_id, amount_minor) VALUES (?, ?, ?)",
                    [
                        (transaction_id, source["account_id"], -amount),
                        (transaction_id, counterparty, amount),
                    ],
                )
                if operation == "bill_payment":
                    conn.execute(
                        "INSERT INTO bill_payments VALUES (?, ?, ?, ?, ?)",
                        (payment_id, bill["bill_id"], transaction_id, amount, now),
                    )
                data = {
                    "operation_id": operation_id,
                    "transaction_id": transaction_id,
                    "status": "COMPLETED",
                    "amount_minor": amount,
                    "fee_minor": 0,
                    "currency": "CNY",
                    "source_account": self._account_view(source),
                    "destination": destination,
                    "balance_before_minor": balance_before,
                    "balance_after_minor": balance_before - amount,
                    "created_at": now,
                    "posted_at": now,
                    "next_action": "查询账单、账户余额和流水核对入账结果",
                } | after_business
                audit_id = self._audit(
                    conn,
                    command,
                    "COMMIT",
                    quote_id,
                    redacted,
                    "SUCCESS",
                    {"balance_minor": balance_before},
                    {"balance_minor": balance_before - amount} | after_business,
                )
                self._finish_commit(conn, quote, operation, idempotency_key, request_hash, data)
                return Result(data, audit_id=audit_id, side_effects=True)
        except PabError as exc:
            self._audit_failure(command, "COMMIT", quote_id, redacted, exc)
            raise

    def _create_quote(
        self,
        operation: str,
        request: dict,
        snapshot: dict,
        summary: dict,
        redacted: dict,
    ) -> Result:
        quote_id = new_id("quote")
        flow_id = new_id("flow")
        token = new_id("confirm")
        created = self.now()
        expires = created + timedelta(minutes=10)
        rules = self.db.rules()
        data = {
            "quote_id": quote_id,
            "operation": operation,
            "status": "QUOTED",
            "created_at": rfc3339(created),
            "expires_at": rfc3339(expires),
            "rule_version": rules["rule_version"],
            "requires_confirmation": True,
            "confirmation": {
                "flow_id": flow_id,
                "confirmation_token": token,
                "confirmed": False,
                "instruction": "Host 必须向最终用户展示交易摘要；确认后再提交 confirmed=true",
            },
            "summary": summary,
            "next_action": "由客户端 Host 展示摘要并取得最终用户明确确认",
        }
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO operation_quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                (
                    quote_id,
                    operation,
                    flow_id,
                    stable_json(request),
                    digest(request),
                    stable_json(snapshot),
                    stable_json(data),
                    hashlib.sha256(token.encode()).hexdigest(),
                    rules["rule_version"],
                    rfc3339(created),
                    rfc3339(expires),
                ),
            )
            audit_id = self._audit(
                conn,
                {
                    "transfer": "transfer.quote",
                    "bill_payment": "bill.pay-quote",
                    "card_repayment": "card.repay-quote",
                }[operation],
                "QUOTE",
                quote_id,
                redacted,
                "SUCCESS",
                None,
                {"quote_id": quote_id, "expires_at": rfc3339(expires)},
            )
        return Result(data, audit_id=audit_id)

    def _validated_quote(
        self,
        conn,
        quote_id: str,
        operation: str,
        token: str,
        confirmed: bool,
    ):
        if not confirmed:
            raise PabError("CONFIRMATION_REQUIRED", "需要最终用户通过客户端 Host 明确确认")
        row = conn.execute(
            "SELECT * FROM operation_quotes WHERE quote_id = ?", (quote_id,)
        ).fetchone()
        if row is None or row["operation"] != operation:
            raise not_found("报价", quote_id)
        if parse_time(row["expires_at"]) < self.now():
            raise PabError("QUOTE_EXPIRED", "报价已过期，请重新报价", retryable=True, exit_code=5)
        if row["consumed_at"] is not None:
            raise PabError("CONFIRMATION_INVALID", "确认凭据已使用", exit_code=5)
        if not token or hashlib.sha256(token.encode()).hexdigest() != row["token_hash"]:
            raise PabError("CONFIRMATION_INVALID", "确认凭据错误或与报价不匹配", exit_code=5)
        if row["rule_version"] != self.db.rules()["rule_version"]:
            raise self._stale()
        return row, json.loads(row["request_json"]), json.loads(row["snapshot_json"])

    def _finish_commit(
        self,
        conn,
        quote,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        data: dict,
    ) -> None:
        now = rfc3339(self.now())
        conn.execute(
            "UPDATE operation_quotes SET consumed_at = ? WHERE quote_id = ?",
            (now, quote["quote_id"]),
        )
        conn.execute(
            "INSERT INTO idempotency_keys VALUES (?, ?, ?, ?, ?)",
            (operation, idempotency_key, request_hash, stable_json(data), now),
        )

    @staticmethod
    def _idempotency(conn, operation: str, key: str, request_hash: str) -> dict | None:
        if not key:
            raise invalid("commit 必须提供 idempotency_key")
        row = conn.execute(
            "SELECT * FROM idempotency_keys WHERE operation = ? AND idempotency_key = ?",
            (operation, key),
        ).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise PabError(
                "IDEMPOTENCY_CONFLICT",
                "同一幂等键已用于不同请求",
                details={"operation": operation},
                exit_code=5,
            )
        return json.loads(row["response_json"])

    def _account(self, account_id: str, *, transfer_only: bool = False, conn=None):
        db = conn or self.db.conn
        row = db.execute(
            "SELECT * FROM accounts WHERE account_id = ? AND is_hidden = 0", (account_id,)
        ).fetchone()
        if row is None or (transfer_only and row["type"] not in {"CHECKING", "SAVINGS"}):
            raise not_found("账户", account_id)
        return row

    def _active_account(self, account_id: str, *, transfer_only: bool = False, conn=None):
        row = self._account(account_id, transfer_only=transfer_only, conn=conn)
        if row["status"] != "ACTIVE":
            raise PabError(
                "ACCOUNT_UNAVAILABLE",
                "账户当前不可用于该操作",
                details={"status": row["status"]},
            )
        return row

    def _payee(self, payee_id: str):
        row = self.db.conn.execute(
            "SELECT * FROM payees WHERE payee_id = ?", (payee_id,)
        ).fetchone()
        if row is None or row["status"] != "ACTIVE":
            raise not_found("收款人", payee_id)
        return row

    def _bill(self, bill_id: str, conn=None):
        db = conn or self.db.conn
        row = db.execute("SELECT * FROM bills WHERE bill_id = ?", (bill_id,)).fetchone()
        if row is None:
            raise not_found("账单", bill_id)
        return row

    def _statement(self, statement_id: str, conn=None):
        db = conn or self.db.conn
        row = db.execute(
            "SELECT s.*, c.account_id, c.card_number, c.status AS card_status, "
            "c.credit_limit_minor FROM card_statements s JOIN credit_cards c USING(card_id) "
            "WHERE statement_id = ?",
            (statement_id,),
        ).fetchone()
        if row is None:
            raise not_found("信用卡账单", statement_id)
        return row

    def _bill_view(self, row) -> dict:
        outstanding = row["amount_minor"] - row["paid_minor"]
        if outstanding == 0:
            status = "PAID"
        elif parse_time(row["due_at"]) < self.now():
            status = "OVERDUE"
        else:
            status = "OPEN"
        return {
            "bill_id": row["bill_id"],
            "category": row["category"],
            "provider": row["provider"],
            "amount_minor": row["amount_minor"],
            "paid_minor": row["paid_minor"],
            "outstanding_minor": outstanding,
            "due_at": row["due_at"],
            "status": status,
            "currency": "CNY",
        }

    def _statement_status(self, row) -> str:
        outstanding = row["amount_minor"] - row["paid_minor"]
        if outstanding == 0:
            return "PAID"
        if parse_time(row["due_at"]) < self.now():
            return "OVERDUE"
        if row["paid_minor"] > 0:
            return "PARTIALLY_PAID"
        return "OUTSTANDING"

    @staticmethod
    def _minimum_payment(outstanding: int) -> int:
        if outstanding <= 0:
            return 0
        return min(outstanding, max(1, (outstanding + 5) // 10))

    @staticmethod
    def _round_bps(amount: int, bps: int) -> int:
        return int(
            (Decimal(amount) * Decimal(bps) / Decimal(10000)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )

    @staticmethod
    def _account_view(row) -> dict:
        return {
            "account_id": row["account_id"],
            "name": row["name"],
            "masked_account": mask(row["account_number"]),
        }

    @staticmethod
    def _limit(limit: int) -> int:
        if not 1 <= limit <= 200:
            raise invalid("limit 必须在 1 到 200 之间")
        return limit

    @staticmethod
    def _date_boundary(value: str, *, end: bool) -> str:
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise invalid("日期必须为 YYYY-MM-DD") from exc
        suffix = "T23:59:59Z" if end else "T00:00:00Z"
        return parsed.isoformat() + suffix

    @staticmethod
    def _monthly_date(start: date, offset: int) -> date:
        month_index = start.month - 1 + offset
        year = start.year + month_index // 12
        month = month_index % 12 + 1
        return date(year, month, min(start.day, monthrange(year, month)[1]))

    @staticmethod
    def _stale() -> PabError:
        return PabError(
            "QUOTE_STALE", "账户、账单或规则状态已变化，请重新报价", retryable=True, exit_code=5
        )

    def _audit(
        self,
        conn,
        command: str,
        action: str,
        target: str | None,
        redacted_input: dict,
        result_code: str,
        before_state: dict | None,
        after_state: dict | None,
    ) -> str:
        audit_id = new_id("audit")
        now = rfc3339(self.now())
        conn.execute(
            "INSERT INTO audit_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                audit_id,
                self.request_id,
                self.actor,
                command,
                action,
                target,
                stable_json(redacted_input),
                result_code,
                stable_json(before_state) if before_state is not None else None,
                stable_json(after_state) if after_state is not None else None,
                self.db.rules()["rule_version"],
                now,
                rfc3339(utc_now()),
            ),
        )
        return audit_id

    def _audit_failure(
        self,
        command: str,
        action: str,
        target: str | None,
        redacted_input: dict,
        error: PabError,
    ) -> None:
        try:
            with self.db.transaction() as conn:
                self._audit(
                    conn,
                    command,
                    action,
                    target,
                    redacted_input,
                    error.code,
                    None,
                    None,
                )
        except Exception:  # Audit failure must not replace the original business error.
            pass

    @staticmethod
    def _audit_view(row) -> dict:
        return {
            "audit_id": row["audit_id"],
            "request_id": row["request_id"],
            "actor": row["actor"],
            "command": row["command"],
            "action": row["action"],
            "target": row["target"],
            "redacted_input": json.loads(row["redacted_input_json"]),
            "result_code": row["result_code"],
            "before_state": json.loads(row["before_state_json"])
            if row["before_state_json"]
            else None,
            "after_state": json.loads(row["after_state_json"]) if row["after_state_json"] else None,
            "rule_version": row["rule_version"],
            "simulation_time": row["simulation_time"],
            "wall_time": row["wall_time"],
        }
