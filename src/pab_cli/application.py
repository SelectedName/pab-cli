from __future__ import annotations

from pab_cli.errors import invalid
from pab_cli.service import BankService, Result


def invoke(service: BankService, operation: str, arguments: dict | None = None) -> Result:
    args = arguments or {}
    handlers = {
        "health": service.health,
        "capabilities": service.capabilities,
        "profile.show": service.profile_show,
        "account.list": service.account_list,
        "transaction.list": service.transaction_list,
        "payee.list": service.payee_list,
        "transfer.quote": service.transfer_quote,
        "transfer.commit": service.transfer_commit,
        "bill.list": service.bill_list,
        "bill.pay-quote": service.bill_pay_quote,
        "bill.pay-commit": service.bill_pay_commit,
        "card.statement": service.card_statement,
        "card.repay-quote": service.card_repay_quote,
        "card.repay-commit": service.card_repay_commit,
        "loan.repayment-plan": service.loan_repayment_plan,
        "audit.list": service.audit_list,
        "audit.export": service.audit_export,
    }
    handler = handlers.get(operation)
    if handler is None:
        raise invalid("未知操作", operation=operation)
    try:
        return handler(**args)
    except TypeError as exc:
        raise invalid("参数与操作契约不匹配", operation=operation) from exc
