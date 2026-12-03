"""Llaves y secretos: firmas Ed25519, bóveda cifrada (Fernet) y almacén de llaves privadas.

- Cada usuario tiene un par de llaves Ed25519. La llave PÚBLICA va en data/db.json (cualquiera
  puede verificar firmas); la PRIVADA se guarda cifrada en data/keys.json, aparte del JSON
  principal. En este proyecto la custodia es del servidor: firma en nombre del usuario que
  inició sesión. En un sistema real la llave privada se quedaría en el dispositivo del usuario.
- data/secret.key es el secreto del servidor: cifra las llaves y los secretos TOTP y firma los
  tokens JWT. Puede darse por la variable de entorno TAZOS_SECRET. No se sube a Git.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature


def verify_signature(public_key_hex: str, message: str, signature_hex: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex)).verify(
            bytes.fromhex(signature_hex), message.encode("utf-8"))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def generate_keypair() -> tuple[str, str]:
    priv = Ed25519PrivateKey.generate()
    priv_hex = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                  serialization.NoEncryption()).hex()
    pub_hex = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    return priv_hex, pub_hex


def sign_message(private_key_hex: str, message: str) -> str:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key_hex)).sign(message.encode("utf-8")).hex()


def load_secret(path: Path) -> str:
    env = os.environ.get("TAZOS_SECRET")
    if env:
        return env
    if path.exists():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(secret)
    return secret


class Vault:
    """Cifra y descifra textos con una llave derivada del secreto del servidor."""

    def __init__(self, secret: str):
        self.jwt_key = hashlib.sha256(b"jwt|" + secret.encode()).hexdigest()
        self._fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"fernet|" + secret.encode()).digest()))

    def encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str | None:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except (InvalidToken, ValueError):
            return None


class Keystore:
    """Llaves privadas cifradas, una por usuario (más la del sistema)."""

    def __init__(self, path: Path, vault: Vault):
        self.path, self.vault, self.lock = Path(path), vault, threading.RLock()

    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def exists(self) -> bool:
        return self.path.exists()

    def has(self, name: str) -> bool:
        with self.lock:
            return name in self._load()

    def add(self, name: str) -> str:
        """Crea un par de llaves para `name`; guarda la privada cifrada y devuelve la pública."""
        priv, pub = generate_keypair()
        with self.lock:
            data = self._load()
            data[name] = self.vault.encrypt(priv)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.path)
        return pub

    def sign(self, name: str, message: str) -> str:
        with self.lock:
            token = self._load().get(name)
        priv = self.vault.decrypt(token) if token else None
        if priv is None:
            raise KeyError(name)
        return sign_message(priv, message)

    def reset(self) -> None:
        with self.lock:
            self.path.unlink(missing_ok=True)
