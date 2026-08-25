from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import MutableClock

from pab_cli.db import Database, reset_database
from pab_cli.errors import PabError
from pab_cli.service import BankService


@pytest.fixture
def bank(tmp_path):
    clock = MutableClock()
    db = reset_database(tmp_path / "bank.sqlite3", clock=clock)
    service = BankService(db, clock=clock, request_id="req_test")
    yield service, db, clock
    db.close()


def credential(quote):
    return {
        "quote_id": quote.data["quote_id"],
        "confirmation_token": quote.data["confirmation"]["confirmation_token"],
        "confirmed": True,
    }


def assert_ledger_balanced(db):
    rows = db.conn.execute(
        "SELECT transaction_id, SUM(amount_minor) AS total FROM ledger_lines "
        "GROUP BY transaction_id HAVING total != 0"
    ).fetchall()
    assert rows == []


def test_bootstrap_has_realistic_history_and_reconstructable_balances(bank):
    service, db, _ = bank
    accounts = service.account_list().data["accounts"]
    checking = next(item for item in accounts if item["account_id"] == "acct_checking_001")
    assert checking["balance_minor"] == 2_867_534
    assert db.balance("acct_savings_001") == 8_000_000
    count = db.conn.execute(
        "SELECT COUNT(DISTINCT substr(posted_at, 1, 10)) FROM ledger_transactions"
    ).fetchone()[0]
    assert count >= 60
    assert_ledger_balanced(db)


def test_successful_transfer_is_atomic_and_idempotent(bank):
    service, db, _ = bank
    before = db.balance("acct_checking_001")
    quote = service.transfer_quote(
        source_account_id="acct_checking_001",
        payee_id="payee_zhou_001",
        amount_minor=12_345,
    )
    first = service.transfer_commit(**credential(quote), idempotency_key="transfer-1")
    replay = service.transfer_commit(**credential(quote), idempotency_key="transfer-1")
    assert first.data == replay.data
    assert replay.replayed is True
    assert db.balance("acct_checking_001") == before - 12_445
    count = db.conn.execute(
        "SELECT COUNT(*) FROM ledger_transactions WHERE operation_id = ?",
        (first.data["operation_id"],),
    ).fetchone()[0]
    assert count == 1
    assert_ledger_balanced(db)


def test_own_account_transfer_updates_both_balances(bank):
    service, db, _ = bank
    checking_before = db.balance("acct_checking_001")
    savings_before = db.balance("acct_savings_001")
    quote = service.transfer_quote(
        source_account_id="acct_checking_001",
        destination_account_id="acct_savings_001",
        amount_minor=54_321,
    )
    assert quote.data["summary"]["fee_minor"] == 0
    result = service.transfer_commit(**credential(quote), idempotency_key="own-transfer")
    assert db.balance("acct_checking_001") == checking_before - 54_321
    assert db.balance("acct_savings_001") == savings_before + 54_321
    assert result.data["destination_balance_after_minor"] == savings_before + 54_321
    assert_ledger_balanced(db)


def test_idempotency_key_cannot_be_reused_for_another_quote(bank):
    service, _, _ = bank
    first_quote = service.transfer_quote(
        source_account_id="acct_checking_001", payee_id="payee_chen_001", amount_minor=1000
    )
    service.transfer_commit(**credential(first_quote), idempotency_key="same-key")
    second_quote = service.transfer_quote(
        source_account_id="acct_checking_001", payee_id="payee_chen_001", amount_minor=1100
    )
    with pytest.raises(PabError, match="幂等键") as caught:
        service.transfer_commit(**credential(second_quote), idempotency_key="same-key")
    assert caught.value.code == "IDEMPOTENCY_CONFLICT"


def test_expired_and_invalid_confirmation_have_no_business_lines(bank):
    service, db, clock = bank
    quote = service.transfer_quote(
        source_account_id="acct_checking_001", payee_id="payee_chen_001", amount_minor=1000
    )
    before = db.conn.execute("SELECT COUNT(*) FROM ledger_lines").fetchone()[0]
    with pytest.raises(PabError) as caught:
        service.transfer_commit(
            quote_id=quote.data["quote_id"],
            confirmation_token="wrong",
            confirmed=True,
            idempotency_key="bad-token",
        )
    assert caught.value.code == "CONFIRMATION_INVALID"
    clock.value += timedelta(minutes=11)
    with pytest.raises(PabError) as caught:
        service.transfer_commit(**credential(quote), idempotency_key="expired")
    assert caught.value.code == "QUOTE_EXPIRED"
    assert db.conn.execute("SELECT COUNT(*) FROM ledger_lines").fetchone()[0] == before


def test_insufficient_funds_is_audited_without_side_effect(bank):
    service, db, _ = bank
    before = db.conn.execute("SELECT COUNT(*) FROM ledger_lines").fetchone()[0]
    with pytest.raises(PabError) as caught:
        service.transfer_quote(
            source_account_id="acct_checking_001",
            payee_id="payee_chen_001",
            amount_minor=4_900_000,
        )
    assert caught.value.code == "INSUFFICIENT_FUNDS"
    assert db.conn.execute("SELECT COUNT(*) FROM ledger_lines").fetchone()[0] == before
    assert (
        db.conn.execute(
            "SELECT result_code FROM audit_events ORDER BY rowid DESC LIMIT 1"
        ).fetchone()[0]
        == "INSUFFICIENT_FUNDS"
    )


def test_bill_and_card_settlements_update_business_state(bank):
    service, db, _ = bank
    bill_quote = service.bill_pay_quote(
        bill_id="bill_water_001", source_account_id="acct_checking_001"
    )
    bill_result = service.bill_pay_commit(**credential(bill_quote), idempotency_key="bill-1")
    assert bill_result.data["bill_status"] == "PAID"
    assert (
        next(
            item
            for item in service.bill_list().data["bills"]
            if item["bill_id"] == "bill_water_001"
        )["status"]
        == "PAID"
    )

    statement_before = service.card_statement().data
    card_quote = service.card_repay_quote(
        statement_id=statement_before["statement_id"],
        source_account_id="acct_checking_001",
        payment_type="MINIMUM",
    )
    card_result = service.card_repay_commit(**credential(card_quote), idempotency_key="card-1")
    statement_after = service.card_statement().data
    assert statement_after["paid_minor"] == statement_before["minimum_payment_minor"]
    assert statement_after["available_credit_minor"] > statement_before["available_credit_minor"]
    assert card_result.data["statement_status"] == "PARTIALLY_PAID"
    assert_ledger_balanced(db)


def test_quote_becomes_stale_after_balance_change(bank):
    service, db, _ = bank
    quote = service.transfer_quote(
        source_account_id="acct_checking_001", payee_id="payee_chen_001", amount_minor=1000
    )
    with db.transaction() as conn:
        db._insert_seed_txn(
            conn,
            "acct_checking_001",
            -1,
            "EXPENSE",
            "TEST",
            "测试状态变化",
            service.now(),
            "sys_merchants",
        )
    with pytest.raises(PabError) as caught:
        service.transfer_commit(**credential(quote), idempotency_key="stale")
    assert caught.value.code == "QUOTE_STALE"


def test_loan_zero_rate_and_month_end(bank):
    service, _, _ = bank
    result = service.loan_repayment_plan(
        principal_minor=100_00,
        annual_rate_bps=0,
        months=3,
        first_payment_date="2027-01-31",
    ).data
    assert result["total_interest_minor"] == 0
    assert sum(item["principal_minor"] for item in result["schedule"]) == 100_00
    assert result["schedule"][1]["payment_date"] == "2027-02-28"
    assert result["schedule"][-1]["remaining_principal_minor"] == 0


def test_non_sqlite_file_is_rebuilt(tmp_path):
    target = tmp_path / "not-a-db.sqlite3"
    target.write_text("not sqlite", encoding="utf-8")
    db = Database(target, clock=MutableClock())
    try:
        assert db.fixture_version() == "2026.08.25.1"
        assert db.conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        db.close()


def test_internal_low_balance_and_overdue_fixtures(tmp_path):
    clock = MutableClock()
    low = reset_database(tmp_path / "low.sqlite3", scenario="low-balance", clock=clock)
    try:
        assert low.balance("acct_checking_001") == 18_000
    finally:
        low.close()
    overdue = reset_database(tmp_path / "overdue.sqlite3", scenario="overdue", clock=clock)
    service = BankService(overdue, clock=clock)
    try:
        assert any(item["status"] == "OVERDUE" for item in service.bill_list().data["bills"])
        assert service.card_statement().data["status"] == "OVERDUE"
    finally:
        overdue.close()


def test_same_seed_and_clock_reproduce_fixture(tmp_path):
    clock = MutableClock()
    first = reset_database(tmp_path / "first.sqlite3", seed=17, clock=clock)
    second = reset_database(tmp_path / "second.sqlite3", seed=17, clock=clock)
    try:
        first_rows = [
            tuple(row)
            for row in first.conn.execute(
                "SELECT transaction_id, category, description, posted_at FROM ledger_transactions "
                "ORDER BY posted_at, transaction_id"
            )
        ]
        second_rows = [
            tuple(row)
            for row in second.conn.execute(
                "SELECT transaction_id, category, description, posted_at FROM ledger_transactions "
                "ORDER BY posted_at, transaction_id"
            )
        ]
        assert first_rows == second_rows
    finally:
        first.close()
        second.close()


def test_review_fixtures_match_packaged_resources():
    project_root = Path(__file__).resolve().parents[1]
    for name in ("baseline", "low_balance", "overdue", "executive"):
        reviewed = json.loads((project_root / "fixtures" / f"{name}.json").read_text())
        packaged = json.loads(
            (project_root / "src" / "pab_cli" / "seed_data" / f"{name}.json").read_text()
        )
        assert reviewed == packaged


def test_committed_state_survives_database_restart(tmp_path):
    clock = MutableClock()
    path = tmp_path / "restart.sqlite3"
    db = reset_database(path, clock=clock)
    service = BankService(db, clock=clock)
    quote = service.transfer_quote(
        source_account_id="acct_checking_001", payee_id="payee_chen_001", amount_minor=1234
    )
    result = service.transfer_commit(**credential(quote), idempotency_key="restart-transfer")
    expected = result.data["balance_after_minor"]
    db.close()
    reopened = Database(path, clock=clock)
    try:
        assert reopened.balance("acct_checking_001") == expected
        assert (
            reopened.conn.execute(
                "SELECT COUNT(*) FROM ledger_transactions WHERE transaction_id = ?",
                (result.data["transaction_id"],),
            ).fetchone()[0]
            == 1
        )
    finally:
        reopened.close()


def test_audit_contains_no_confirmation_token(bank):
    service, _, _ = bank
    quote = service.transfer_quote(
        source_account_id="acct_checking_001", payee_id="payee_chen_001", amount_minor=1000
    )
    service.transfer_commit(**credential(quote), idempotency_key="redaction")
    serialized = json.dumps(service.audit_export().data, ensure_ascii=False)
    assert quote.data["confirmation"]["confirmation_token"] not in serialized
