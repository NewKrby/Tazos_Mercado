"""Almacenamiento en un archivo JSON.

Todo (usuarios, tazos, publicaciones, bloques y auditoría) vive en un solo JSON; las llaves
privadas y el secreto del servidor viven aparte (keys.json y secret.key). Cada operación lo lee
fresco del disco, así una edición a mano se detecta de inmediato, y lo escribe completo y de
forma atómica solo si la operación terminó bien (si algo falla, no se guarda nada).
"""
from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path

from .crypto import Keystore, Vault, load_secret
from .errors import DomainError

DB_VERSION = 2


def empty_db() -> dict:
    return {
        "meta": {"version": DB_VERSION, "difficulty": 4, "block_size": 3, "next_tazo": 1, "next_listing": 1,
                 "system_public_key": None},
        "users": {},
        "revoked": {},          # tokens JWT cancelados al cerrar sesión: jti -> expiración
        "login_attempts": {},   # intentos fallidos por usuario (límite de intentos)
        "audit": [],            # registro de auditoría encadenado con hashes
        "tazos": {},
        "listings": [],
        "pending": [],          # transacciones firmadas que esperan entrar a un bloque
        "chain": [],
        "demo_backup": None,
    }


class Store:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.vault = Vault(load_secret(self.path.parent / "secret.key"))
        self.keys = Keystore(self.path.parent / "keys.json", self.vault)
        # El administrador debe activar la verificación en dos pasos (TAZOS_ADMIN_2FA=0 la hace opcional).
        self.require_admin_2fa = os.environ.get("TAZOS_ADMIN_2FA", "1") != "0"

    def exists(self) -> bool:
        return self.path.exists()

    def _load(self) -> dict:
        if not self.path.exists():
            return empty_db()
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise DomainError(
                500, "json_danado",
                f"El archivo JSON está dañado (línea {exc.lineno}). Restaura una copia y vuelve a intentar.",
            )

    def _save(self, db: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(db, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def read(self) -> dict:
        with self.lock:
            return self._load()

    @contextmanager
    def transaction(self):
        """Lee, deja modificar y guarda solo si el bloque `with` termina sin errores."""
        with self.lock:
            db = self._load()
            yield db
            self._save(db)
