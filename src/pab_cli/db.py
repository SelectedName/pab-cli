from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pab_cli.util import SCHEMA_VERSION, rfc3339, utc_now

SOURCE_FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures"
PACKAGED_FIXTURE_ROOT = Path(__file__).resolve().parent / "seed_data"


SCHEMA_SQL = """
CREATE TABLE app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    customer_level TEXT NOT NULL,
    risk_level TEXT NOT NULL
);
CREATE TABLE accounts (
    account_id TEXT PRIMARY KEY,
    user_id TEXT,
    type TEXT NOT NULL,
    name TEXT NOT NULL,
    account_number TEXT NOT NULL,
    status TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'CNY',
    is_hidden INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);
CREATE TABLE ledger_transactions (
    transaction_id TEXT PRIMARY KEY,
    operation_id TEXT,
    kind TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    posted_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE ledger_lines (
    line_id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'CNY',
    FOREIGN KEY (transaction_id) REFERENCES ledger_transactions(transaction_id),
    FOREIGN KEY (account_id) REFERENCES accounts(account_id)
);
CREATE INDEX idx_lines_account ON ledger_lines(account_id, line_id);
CREATE INDEX idx_transactions_order ON ledger_transactions(posted_at DESC, transaction_id DESC);
CREATE TABLE payees (
    payee_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    bank_name TEXT NOT NULL,
    account_number TEXT NOT NULL,
    route TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ACTIVE'
);
CREATE TABLE operation_quotes (
    quote_id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    flow_id TEXT NOT NULL,
    request_json TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    response_json TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT
);
CREATE TABLE bills (
    bill_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    provider TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    paid_minor INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'CNY'
);
CREATE TABLE bill_payments (
    payment_id TEXT PRIMARY KEY,
    bill_id TEXT NOT NULL,
    transaction_id TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (bill_id) REFERENCES bills(bill_id),
    FOREIGN KEY (transaction_id) REFERENCES ledger_transactions(transaction_id)
);
CREATE TABLE credit_cards (
    card_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    card_number TEXT NOT NULL,
    status TEXT NOT NULL,
    credit_limit_minor INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'CNY',
    FOREIGN KEY (account_id) REFERENCES accounts(account_id)
);
CREATE TABLE card_statements (
    statement_id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL,
    statement_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    paid_minor INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    FOREIGN KEY (card_id) REFERENCES credit_cards(card_id)
);
CREATE TABLE card_statement_items (
    item_id TEXT PRIMARY KEY,
    statement_id TEXT NOT NULL,
    merchant TEXT NOT NULL,
    category TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    transaction_at TEXT NOT NULL,
    FOREIGN KEY (statement_id) REFERENCES card_statements(statement_id)
);
CREATE TABLE idempotency_keys (
    operation TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (operation, idempotency_key)
);
CREATE TABLE audit_events (
    audit_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    command TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT,
    redacted_input_json TEXT NOT NULL,
    result_code TEXT NOT NULL,
    before_state_json TEXT,
    after_state_json TEXT,
    rule_version TEXT NOT NULL,
    simulation_time TEXT NOT NULL,
    wall_time TEXT NOT NULL
);
CREATE INDEX idx_audit_order ON audit_events(simulation_time DESC, audit_id DESC);
"""


class Database:
    def __init__(
        self,
        path: str | Path,
        *,
        clock=utc_now,
        fixture: str = "baseline",
        seed: int = 42,
    ) -> None:
        self.path = Path(path)
        self.clock = clock
        self.fixture = fixture
        self.seed = seed
        self.conn = self._open_or_rebuild()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _open_or_rebuild(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists()
        if existed:
            conn: sqlite3.Connection | None = None
            try:
                conn = self._connect()
                check = conn.execute("PRAGMA quick_check").fetchone()[0]
                version = conn.execute(
                    "SELECT value FROM app_meta WHERE key = 'schema_version'"
                ).fetchone()
                if check != "ok" or version is None or version[0] != SCHEMA_VERSION:
                    raise sqlite3.DatabaseError("incompatible database")
                return conn
            except sqlite3.DatabaseError:
                if conn is not None:
                    conn.close()
                print(
                    f"warning: rebuilding incompatible demo database: {self.path}",
                    file=sys.stderr,
                )
                self.path.unlink(missing_ok=True)
        conn = self._connect()
        try:
            conn.executescript(SCHEMA_SQL)
            self._seed(conn, self.fixture, self.seed)
        except Exception:
            conn.close()
            self.path.unlink(missing_ok=True)
            raise
        return conn

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    def balance(self, account_id: str, conn: sqlite3.Connection | None = None) -> int:
        db = conn or self.conn
        row = db.execute(
            "SELECT COALESCE(SUM(amount_minor), 0) FROM ledger_lines WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        return int(row[0])

    def rules(self) -> dict:
        row = self.conn.execute("SELECT value FROM app_meta WHERE key = 'rules_json'").fetchone()
        return json.loads(row[0])

    def fixture_version(self) -> str:
        return self.conn.execute(
            "SELECT value FROM app_meta WHERE key = 'fixture_version'"
        ).fetchone()[0]

    @staticmethod
    def _fixture_data(name: str) -> dict:
        normalized = name.replace("-", "_")
        path = SOURCE_FIXTURE_ROOT / f"{normalized}.json"
        if not path.exists():
            path = PACKAGED_FIXTURE_ROOT / f"{normalized}.json"
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        if data.get("inherits"):
            base = Database._fixture_data(data["inherits"])
            base.update({key: value for key, value in data.items() if key != "inherits"})
            for account_id, override in data.get("account_overrides", {}).items():
                for account in base["accounts"]:
                    if account["account_id"] == account_id:
                        account.update(override)
            return base
        return data

    def _seed(self, conn: sqlite3.Connection, fixture_name: str, seed: int) -> None:
        data = self._fixture_data(fixture_name)
        now = self.clock().astimezone(UTC).replace(microsecond=0)
        due_shift = timedelta(days=int(data.get("clock_offset_days", 0)))
        conn.executemany(
            "INSERT INTO app_meta(key, value) VALUES (?, ?)",
            [
                ("schema_version", SCHEMA_VERSION),
                ("fixture_version", data["fixture_version"]),
                ("scenario", data["scenario"]),
                ("rules_json", json.dumps(data["rules"], ensure_ascii=False)),
                ("bootstrapped_at", rfc3339(now)),
            ],
        )
        user = data["user"]
        conn.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?)",
            (
                user["user_id"],
                user["display_name"],
                user["customer_level"],
                user["risk_level"],
            ),
        )
        for account in data["accounts"]:
            conn.execute(
                "INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?, 'CNY', 0)",
                (
                    account["account_id"],
                    user["user_id"],
                    account["type"],
                    account["name"],
                    account["number"],
                    account["status"],
                ),
            )
        card = data["credit_card"]
        conn.execute(
            "INSERT INTO accounts VALUES (?, ?, 'CREDIT_CARD', ?, ?, ?, 'CNY', 0)",
            (
                card["account_id"],
                user["user_id"],
                card["name"],
                card["number"],
                card["status"],
            ),
        )
        for account_id, name in (
            ("sys_opening", "期初资金"),
            ("sys_merchants", "商户清算"),
            ("sys_external", "外部清算"),
            ("sys_fees", "费用清算"),
            ("sys_bills", "账单清算"),
            ("sys_cards", "信用卡清算"),
        ):
            conn.execute(
                "INSERT INTO accounts VALUES (?, NULL, 'SYSTEM', ?, ?, 'ACTIVE', 'CNY', 1)",
                (account_id, name, account_id),
            )
        for payee in data["payees"]:
            conn.execute(
                "INSERT INTO payees(payee_id, name, bank_name, account_number, route) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    payee["payee_id"],
                    payee["name"],
                    payee["bank_name"],
                    payee["account_number"],
                    payee["route"],
                ),
            )
        for bill in data["bills"]:
            due_at = now + timedelta(days=bill["due_offset_days"]) - due_shift
            conn.execute(
                "INSERT INTO bills VALUES (?, ?, ?, ?, 0, ?, 'OPEN', 'CNY')",
                (
                    bill["bill_id"],
                    bill["category"],
                    bill["provider"],
                    bill["amount_minor"],
                    rfc3339(due_at),
                ),
            )
        conn.execute(
            "INSERT INTO credit_cards VALUES (?, ?, ?, ?, ?, ?, 'CNY')",
            (
                card["card_id"],
                card["account_id"],
                card["name"],
                card["number"],
                card["status"],
                card["credit_limit_minor"],
            ),
        )
        statement_at = now - timedelta(days=30)
        due_at = now + timedelta(days=card["due_offset_days"]) - due_shift
        conn.execute(
            "INSERT INTO card_statements VALUES (?, ?, ?, ?, ?, 0, 'OUTSTANDING')",
            (
                card["statement_id"],
                card["card_id"],
                rfc3339(statement_at),
                rfc3339(due_at),
                card["statement_amount_minor"],
            ),
        )
        for index, item in enumerate(card["items"], start=1):
            conn.execute(
                "INSERT INTO card_statement_items VALUES (?, ?, ?, ?, ?, ?)",
                (
                    f"item_{index:03d}",
                    card["statement_id"],
                    item["merchant"],
                    item["category"],
                    item["amount_minor"],
                    rfc3339(now - timedelta(days=item["days_ago"])),
                ),
            )
        self._seed_history(conn, data, now, seed)

    def _seed_history(self, conn: sqlite3.Connection, data: dict, now: datetime, seed: int) -> None:
        history = data["history"]
        rng = random.Random(seed)
        checking_id = "acct_checking_001"
        oldest = now - timedelta(days=history["days"] + 1)
        net = 0
        for day in range(history["days"], 0, -1):
            when = now - timedelta(days=day, hours=day % 7)
            if day % history["salary_day_interval"] == 0:
                amount = history["salary_minor"] + (day % 3) * 1137
                self._insert_seed_txn(
                    conn,
                    checking_id,
                    amount,
                    "INCOME",
                    "SALARY",
                    "薪资入账",
                    when,
                    "sys_merchants",
                )
                net += amount
            merchant = history["merchants"][day % len(history["merchants"])]
            amount = merchant["base_minor"] + rng.randrange(0, max(2, merchant["base_minor"] // 3))
            self._insert_seed_txn(
                conn,
                checking_id,
                -amount,
                "EXPENSE",
                merchant["category"],
                merchant["name"],
                when + timedelta(hours=3),
                "sys_merchants",
            )
            net -= amount
        targets = {a["account_id"]: a["opening_balance_minor"] for a in data["accounts"]}
        for account_id, target in targets.items():
            current = net if account_id == checking_id else 0
            opening = target - current
            self._insert_seed_txn(
                conn,
                account_id,
                opening,
                "OPENING",
                "OPENING_BALANCE",
                "演示账户期初余额",
                oldest,
                "sys_opening",
            )

    @staticmethod
    def _insert_seed_txn(
        conn: sqlite3.Connection,
        account_id: str,
        amount: int,
        kind: str,
        category: str,
        description: str,
        when: datetime,
        counterparty: str,
    ) -> None:
        timestamp = rfc3339(when)
        identity = f"{account_id}|{amount}|{category}|{description}|{timestamp}"
        transaction_id = "txn_seed_" + hashlib.sha256(identity.encode()).hexdigest()[:16]
        conn.execute(
            "INSERT INTO ledger_transactions(transaction_id, kind, category, description, "
            "status, created_at, posted_at) VALUES (?, ?, ?, ?, 'POSTED', ?, ?)",
            (transaction_id, kind, category, description, timestamp, timestamp),
        )
        conn.executemany(
            "INSERT INTO ledger_lines(transaction_id, account_id, amount_minor) VALUES (?, ?, ?)",
            [
                (transaction_id, account_id, amount),
                (transaction_id, counterparty, -amount),
            ],
        )


def reset_database(
    path: str | Path, *, scenario: str = "baseline", seed: int = 42, clock=utc_now
) -> Database:
    """Internal fixture/test harness; intentionally not exposed by CLI or MCP."""
    target = Path(path)
    target.unlink(missing_ok=True)
    Path(f"{target}-wal").unlink(missing_ok=True)
    Path(f"{target}-shm").unlink(missing_ok=True)
    return Database(target, clock=clock, fixture=scenario, seed=seed)
