"""Domain errors that map cleanly onto HTTP responses."""

from __future__ import annotations


class ServiceError(Exception):
    """A business-rule failure with an explicit HTTP status and machine code."""

    def __init__(self, status_code: int, message: str, code: str = "service_error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code
