"""Autenticación: tokens JWT que expiran, límite de intentos y verificación en dos pasos (TOTP).

- Al entrar se entrega un token JWT firmado (HS256) que dura ACCESS_TTL segundos. Se puede
  renovar mientras siga vigente y se cancela al cerrar sesión (lista de tokens revocados).
- Tras 5 intentos fallidos (contraseña o código) la cuenta se bloquea 5 minutos.
- La verificación en dos pasos usa códigos TOTP de 6 dígitos (Google Authenticator, Authy...)
  y 8 códigos de respaldo de un solo uso. Un código TOTP no se puede reutilizar.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import os
import secrets
import time

import jwt
import pyotp

from .errors import DomainError

ACCESS_TTL = int(os.environ.get("TAZOS_ACCESS_TTL", 30 * 60))   # vida del token de sesión
MFA_TTL = 5 * 60                                                 # tiempo para escribir el código
MAX_FAILS = 5
FAIL_WINDOW = 15 * 60
LOCK_SECONDS = 5 * 60
ISSUER = "Mercado de tazos"


def now_ts() -> float:
    return time.time()


# ---------- tokens JWT ----------

def issue(store, username: str, typ: str = "access", ttl: int | None = None) -> tuple[str, int]:
    ttl = ttl or (ACCESS_TTL if typ == "access" else MFA_TTL)
    iat = int(now_ts())
    claims = {"sub": username, "typ": typ, "jti": secrets.token_hex(8), "iat": iat, "exp": iat + ttl}
    return jwt.encode(claims, store.vault.jwt_key, algorithm="HS256"), ttl


def decode(store, token: str | None, typ: str = "access") -> dict:
    if not token:
        raise DomainError(401, "sin_sesion", "Inicia sesión para continuar.")
    try:
        claims = jwt.decode(token, store.vault.jwt_key, algorithms=["HS256"], options={"verify_exp": False, "verify_iat": False})
    except jwt.PyJWTError:
        raise DomainError(401, "sin_sesion", "Inicia sesión para continuar.")
    if claims.get("typ") != typ:
        raise DomainError(401, "sin_sesion", "Inicia sesión para continuar.")
    if claims["exp"] <= now_ts():
        raise DomainError(401, "sesion_expirada", "Tu sesión expiró. Vuelve a entrar.")
    return claims


def prune(db: dict) -> None:
    """Quita de las listas lo que ya venció, para que el JSON no crezca sin fin."""
    t = now_ts()
    db["revoked"] = {j: e for j, e in db.get("revoked", {}).items() if e > t}
    db["login_attempts"] = {k: v for k, v in db.get("login_attempts", {}).items()
                            if v.get("locked_until", 0) > t or v.get("first", 0) + FAIL_WINDOW > t}


def revoke(db: dict, claims: dict) -> None:
    db.setdefault("revoked", {})[claims["jti"]] = claims["exp"]


def is_revoked(db: dict, claims: dict) -> bool:
    return claims["jti"] in db.get("revoked", {})


# ---------- límite de intentos ----------

def attempt_key(username: str) -> str:
    return (username or "").strip().lower()[:40]


def check_lock(db: dict, key: str) -> None:
    rec = db.setdefault("login_attempts", {}).get(key)
    if rec and rec.get("locked_until", 0) > now_ts():
        wait = int(rec["locked_until"] - now_ts()) + 1
        raise DomainError(429, "cuenta_bloqueada",
                          f"Demasiados intentos fallidos. Espera {wait // 60} min {wait % 60} s para volver a intentar.",
                          retry_after=wait)


def register_fail(db: dict, key: str) -> bool:
    """Cuenta un intento fallido. Devuelve True si con este la cuenta quedó bloqueada."""
    attempts = db.setdefault("login_attempts", {})
    t = now_ts()
    rec = attempts.get(key)
    if not rec or rec.get("first", 0) + FAIL_WINDOW < t or rec.get("locked_until", 0) and rec["locked_until"] <= t:
        rec = {"fails": 0, "first": t, "locked_until": 0}
    rec["fails"] += 1
    locked = rec["fails"] >= MAX_FAILS
    if locked:
        rec["locked_until"] = t + LOCK_SECONDS
    attempts[key] = rec
    return locked


def clear_fails(db: dict, key: str) -> None:
    db.get("login_attempts", {}).pop(key, None)


# ---------- verificación en dos pasos (TOTP) ----------

def new_secret() -> str:
    return pyotp.random_base32()


def otpauth_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)


def qr_svg(uri: str) -> str:
    import qrcode
    from qrcode.image.svg import SvgPathImage
    buf = io.BytesIO()
    qrcode.make(uri, image_factory=SvgPathImage, box_size=8, border=2).save(buf)
    return buf.getvalue().decode()


def totp_step(secret: str, code: str, last_step: int = 0) -> int | None:
    """Paso de 30 s en el que `code` es válido (con 30 s de tolerancia), o None. Rechaza reusos."""
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    totp, step = pyotp.TOTP(secret), int(now_ts() // 30)
    for s in (step, step - 1, step + 1):
        if s > last_step and hmac.compare_digest(totp.at(s * 30), code):
            return s
    return None


def new_backup_codes(n: int = 8) -> list[str]:
    return [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(n)]


def hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().lower().encode()).hexdigest()


def use_backup_code(user: dict, code: str) -> bool:
    h = hash_code(code)
    if h in user.get("backup_codes", []):
        user["backup_codes"].remove(h)
        return True
    return False
