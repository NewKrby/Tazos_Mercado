"""Registro de auditoría: quién hizo qué y cuándo, encadenado con hashes.

Cada entrada guarda el hash de la anterior (como una mini cadena), así que borrar o editar una
entrada vieja del JSON se detecta. Es independiente de la blockchain del mercado: ahí viven las
transacciones de los tazos; aquí, las acciones de las personas (accesos, compras, cambios del
administrador, intentos fallidos).
"""
from __future__ import annotations

import hashlib
import json
from contextvars import ContextVar
from datetime import datetime, timezone

ip_var: ContextVar = ContextVar("ip", default=None)      # la IP de la petición en curso (la llena main.py)

ZERO = "0" * 64


def _hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def record(db: dict, actor: str | None, action: str, detail: str = "", ok: bool = True, ip: str | None = None) -> dict:
    log = db.setdefault("audit", [])
    entry = {"id": (log[-1]["id"] + 1) if log else 1,
             "when": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
             "actor": actor or "anónimo", "action": action, "detail": detail, "ok": ok, "ip": ip or ip_var.get(),
             "prev": log[-1]["hash"] if log else ZERO}
    entry["hash"] = _hash(entry)
    log.append(entry)
    return entry


def verify(db: dict) -> dict:
    prev = ZERO
    for pos, e in enumerate(db.get("audit", [])):
        try:
            if e["prev"] != prev or _hash(e) != e["hash"]:
                return {"valid": False, "entries": len(db["audit"]), "failed_id": e.get("id", pos + 1)}
            prev = e["hash"]
        except (KeyError, TypeError):
            return {"valid": False, "entries": len(db["audit"]), "failed_id": pos + 1}
    return {"valid": True, "entries": len(db.get("audit", [])), "failed_id": None}
