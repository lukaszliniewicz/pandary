from __future__ import annotations

from typing import Any


class RequestError(Exception):
    """A client error rendered in the OpenAI error envelope."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        param: str | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.param = param
        self.code = code

    def payload(self) -> dict[str, Any]:
        return {
            "error": {
                "message": self.message,
                "type": "invalid_request_error",
                "param": self.param,
                "code": self.code,
            }
        }


class ModelFileError(RuntimeError):
    """A pinned model file is missing, unverifiable or does not match its pin."""
