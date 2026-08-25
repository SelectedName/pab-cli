from __future__ import annotations


class PabError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: dict | None = None,
        exit_code: int = 4,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}
        self.exit_code = exit_code


def invalid(message: str, **details: object) -> PabError:
    return PabError("INVALID_ARGUMENT", message, details=details, exit_code=2)


def not_found(resource: str, identifier: str) -> PabError:
    return PabError(
        "NOT_FOUND",
        f"未找到指定的{resource}",
        details={"resource": resource, "id": identifier},
        exit_code=3,
    )
