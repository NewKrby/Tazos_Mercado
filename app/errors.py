"""Errores de dominio: se convierten en respuestas JSON claras (nunca detienen la app)."""
from __future__ import annotations


class DomainError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def body(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}
