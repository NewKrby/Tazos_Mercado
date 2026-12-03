"""Reglas del mercado: compra, reventa, historial, análisis, sesiones, 2FA y demo de alteración.

Toda operación que cambia datos corre dentro de `store.transaction()` y antes revisa la
integridad de la cadena (bloques, firmas y pendientes). Si algo no coincide, la operación se
cancela (409), no se guarda nada y la app sigue funcionando (RN-09).

Las compras, las acuñaciones y los retiros son transacciones FIRMADAS que primero quedan
"pendientes" y se agrupan en un bloque cuando hay suficientes (meta.block_size) o cuando el
administrador pide minarlas.
"""
from __future__ import annotations

import copy
import hashlib
import secrets
from collections import defaultdict
from datetime import datetime, timezone

from . import audit, auth
from .blockchain import (GENESIS_PREV, MARKET, SYSTEM, check_integrity, iter_txs, make_tx, merkle_proof,
                         mine_block, offer_message, tx_id, verify_proof, verify_tx)
from .errors import DomainError
from .store import Store

INITIAL_BALANCE = 500.0
MAX_TX_PER_BLOCK = 10       # tope de transacciones que entran en un bloque


_image_lookup = lambda tid: None


def set_image_lookup(fn) -> None:
    """main.py indica dónde buscar la imagen de cada tazo (data/images/TZ-001.png, etc.)."""
    global _image_lookup
    _image_lookup = fn


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def hash_password(password: str, salt: str) -> str:
    return hashlib.sha256((salt + password).encode()).hexdigest()


def money(x: float) -> float:
    return round(float(x), 2)


# ---------- llaves, firmas y cadena ----------

def pubkeys(db: dict) -> dict[str, str]:
    keys = {u: d["public_key"] for u, d in db["users"].items() if d.get("public_key")}
    if db["meta"].get("system_public_key"):
        keys[SYSTEM] = db["meta"]["system_public_key"]
    return keys


def integrity(db: dict) -> dict:
    return check_integrity(db["chain"], db["tazos"], pubkeys(db), db["pending"])


def ensure_integrity(db: dict) -> None:
    res = integrity(db)
    if not res["valid"]:
        raise DomainError(
            409, "cadena_alterada",
            "Operación cancelada: los datos no coinciden con el bloque al que se había llegado. "
            f"Bloque #{res['failed_index']}: {res['reason']}",
            failed_index=res["failed_index"],
        )


def sign_tx(store: Store, db: dict, tx: dict, signer: str, message: str | None = None, signature: str | None = None) -> None:
    """Agrega la firma digital de `signer` (con su llave privada, o una firma ya hecha)."""
    entry = {"signer": signer, "public_key": pubkeys(db)[signer],
             "signature": signature or store.keys.sign(signer, message or tx["id"])}
    if message and message != tx["id"]:
        entry["message"] = message
    tx["signatures"].append(entry)


def mine_pending(db: dict, limit: int | None = None) -> dict | None:
    """Agrupa las transacciones pendientes en un bloque nuevo (varias transacciones por bloque)."""
    txs = db["pending"][: limit or MAX_TX_PER_BLOCK]
    if not txs:
        return None
    chain = db["chain"]
    prev = chain[-1]["hash"] if chain else GENESIS_PREV
    block = mine_block(len(chain), now(), db["meta"]["difficulty"], txs, prev)
    chain.append(block)
    del db["pending"][: len(txs)]
    return block


def queue_tx(db: dict, tx: dict, auto: bool = True) -> dict | None:
    """Deja la transacción en espera y, si ya hay suficientes, mina el bloque. Devuelve el bloque o None."""
    db["pending"].append(tx)
    if auto and len(db["pending"]) >= db["meta"].get("block_size", 3):
        return mine_pending(db)
    return None


def mine_all(db: dict, per_block: int | None = None) -> list[dict]:
    blocks = []
    while db["pending"]:
        blocks.append(mine_pending(db, per_block))
    return blocks


def genesis(db: dict, store: Store) -> None:
    """Primer bloque: lo firma el 'sistema'."""
    db["meta"]["system_public_key"] = store.keys.add(SYSTEM)
    tx = make_tx(now(), "[GENESIS] Mercado de tazos iniciado", {"type": "GENESIS"})
    sign_tx(store, db, tx, SYSTEM)
    queue_tx(db, tx, auto=False)
    mine_pending(db)


def mint(db: dict, store: Store, name: str, series: str, rarity: str, price: float, color: str,
         by: str = "admin", auto: bool = True) -> dict:
    n = db["meta"]["next_tazo"]
    db["meta"]["next_tazo"] = n + 1
    tid = f"TZ-{n:03d}"
    db["tazos"][tid] = {
        "id": tid, "name": name, "series": series, "rarity": rarity, "color": color,
        "base_price": money(price), "owner": MARKET, "status": "activo", "created_at": now(),
    }
    tx = make_tx(now(), f"[MINT] Tazo {tid} CREADO PARA: {MARKET}",
                 {"type": "MINT", "tazo_id": tid, "tazo_name": name, "series": series, "rarity": rarity,
                  "owner": MARKET, "by": by, "price": money(price)})
    sign_tx(store, db, tx, by)
    queue_tx(db, tx, auto)
    audit.record(db, by, "tazo_creado", f"{tid} {name} (${money(price):.2f})")
    return db["tazos"][tid]


# ---------- usuarios y sesiones ----------

def create_user(db: dict, store: Store, username: str, password: str, name: str, role: str,
                balance: float = INITIAL_BALANCE) -> dict:
    username = username.strip().lower()
    if username in db["users"] or username in (MARKET, SYSTEM):
        raise DomainError(409, "usuario_existente", "Ese nombre de usuario ya está en uso.")
    salt = secrets.token_hex(8)
    db["users"][username] = {
        "username": username, "name": name.strip() or username, "role": role,
        "salt": salt, "password": hash_password(password, salt),
        "balance": money(balance), "created_at": now(),
        "public_key": store.keys.add(username),
        "totp_enabled": False,
    }
    return db["users"][username]


def must_setup_2fa(store: Store, u: dict) -> bool:
    return bool(store.require_admin_2fa and u["role"] == "admin" and not u.get("totp_enabled"))


def public_user(store: Store, u: dict) -> dict:
    return {"username": u["username"], "name": u["name"], "role": u["role"], "balance": u["balance"],
            "totp_enabled": bool(u.get("totp_enabled")), "must_setup_2fa": must_setup_2fa(store, u),
            "public_key": u.get("public_key")}


def _session(store: Store, db: dict, u: dict, how: str) -> dict:
    token, ttl = auth.issue(store, u["username"])
    auth.clear_fails(db, auth.attempt_key(u["username"]))
    audit.record(db, u["username"], "login_ok", how)
    return {"token": token, "expires_in": ttl, "user": public_user(store, u)}


def login(store: Store, username: str, password: str) -> dict:
    """Paso 1: contraseña. Con 2FA activo responde mfa_required y hay que mandar el código."""
    key, err, result = auth.attempt_key(username), None, None
    with store.transaction() as db:
        auth.prune(db)
        try:
            auth.check_lock(db, key)
        except DomainError as e:
            audit.record(db, key, "login_bloqueado", "Intento con la cuenta bloqueada", ok=False)
            err = e
        else:
            u = db["users"].get(key)
            if not u or u["password"] != hash_password(password, u["salt"]):
                locked = auth.register_fail(db, key)
                audit.record(db, key, "login_fallido", "Usuario o contraseña incorrectos", ok=False)
                if locked:
                    audit.record(db, key, "cuenta_bloqueada", f"{auth.MAX_FAILS} intentos fallidos: bloqueo de {auth.LOCK_SECONDS // 60} min", ok=False)
                err = DomainError(401, "credenciales", "Usuario o contraseña incorrectos.")
            elif u.get("totp_enabled"):
                token, ttl = auth.issue(store, u["username"], "mfa")
                audit.record(db, u["username"], "login_contrasena_ok", "Falta el código de dos pasos")
                result = {"mfa_required": True, "mfa_token": token, "expires_in": ttl}
            else:
                result = _session(store, db, u, "contraseña")
    if err:
        raise err
    return result


def login_2fa(store: Store, mfa_token: str, code: str) -> dict:
    """Paso 2: código TOTP de la app autenticadora o uno de los códigos de respaldo."""
    try:
        claims = auth.decode(store, mfa_token, "mfa")
    except DomainError:
        raise DomainError(401, "mfa_expirado", "El paso de verificación venció. Vuelve a escribir tu contraseña.")
    key, err, result = auth.attempt_key(claims["sub"]), None, None
    with store.transaction() as db:
        auth.prune(db)
        u = db["users"].get(key)
        try:
            if not u or not u.get("totp_enabled"):
                raise DomainError(401, "mfa_expirado", "El paso de verificación venció. Vuelve a escribir tu contraseña.")
            auth.check_lock(db, key)
        except DomainError as e:
            err = e
        else:
            ok, how = False, "código TOTP"
            if "-" in (code or ""):
                ok, how = auth.use_backup_code(u, code), "código de respaldo"
            else:
                secret = store.vault.decrypt(u["totp_secret"])
                step = auth.totp_step(secret, code, u.get("totp_last", 0)) if secret else None
                if step:
                    u["totp_last"], ok = step, True
            if ok:
                result = _session(store, db, u, f"contraseña + {how}")
            else:
                locked = auth.register_fail(db, key)
                audit.record(db, key, "2fa_fallido", "Código de dos pasos incorrecto", ok=False)
                if locked:
                    audit.record(db, key, "cuenta_bloqueada", f"{auth.MAX_FAILS} intentos fallidos: bloqueo de {auth.LOCK_SECONDS // 60} min", ok=False)
                err = DomainError(401, "codigo_invalido", "El código no es válido o ya se usó. Revisa tu app autenticadora.")
    if err:
        raise err
    return result


def authenticate(store: Store, token: str | None) -> dict:
    """Usuario dueño de un token JWT vigente; si no, lanza 401 (sin sesión o sesión expirada)."""
    claims = auth.decode(store, token, "access")
    db = store.read()
    u = db["users"].get(claims["sub"])
    if not u or auth.is_revoked(db, claims):
        raise DomainError(401, "sin_sesion", "Inicia sesión para continuar.")
    return u


def refresh(store: Store, token: str) -> dict:
    """Cambia un token vigente por uno nuevo (renueva el tiempo) y cancela el anterior."""
    claims = auth.decode(store, token, "access")
    with store.transaction() as db:
        u = db["users"].get(claims["sub"])
        if not u or auth.is_revoked(db, claims):
            raise DomainError(401, "sin_sesion", "Inicia sesión para continuar.")
        auth.revoke(db, claims)
        new, ttl = auth.issue(store, u["username"])
        return {"token": new, "expires_in": ttl, "user": public_user(store, u)}


def logout(store: Store, token: str | None) -> None:
    try:
        claims = auth.decode(store, token, "access")
    except DomainError:
        return
    with store.transaction() as db:
        auth.revoke(db, claims)
        audit.record(db, claims["sub"], "logout")


def register(store: Store, username: str, password: str, name: str) -> dict:
    with store.transaction() as db:
        u = create_user(db, store, username, password, name, "comprador")
        audit.record(db, u["username"], "cuenta_creada", "Registro de comprador")
    return login(store, username, password)


# ----- verificación en dos pasos -----

def setup_2fa(store: Store, username: str) -> dict:
    with store.transaction() as db:
        u = db["users"][username]
        if u.get("totp_enabled"):
            raise DomainError(409, "2fa_activo", "La verificación en dos pasos ya está activa.")
        secret = auth.new_secret()
        u["totp_pending"] = store.vault.encrypt(secret)
        uri = auth.otpauth_uri(secret, username)
        return {"secret": secret, "uri": uri, "qr_svg": auth.qr_svg(uri)}


def enable_2fa(store: Store, username: str, code: str) -> dict:
    with store.transaction() as db:
        u = db["users"][username]
        pending = store.vault.decrypt(u["totp_pending"]) if u.get("totp_pending") else None
        if not pending:
            raise DomainError(409, "sin_configuracion", "Primero genera el código QR para configurar tu app autenticadora.")
        step = auth.totp_step(pending, code)
        if not step:
            raise DomainError(422, "codigo_invalido", "El código no es válido. Revisa que la hora de tu teléfono sea correcta.")
        codes = auth.new_backup_codes()
        u.update(totp_enabled=True, totp_secret=store.vault.encrypt(pending), totp_last=step,
                 backup_codes=[auth.hash_code(c) for c in codes])
        u.pop("totp_pending", None)
        audit.record(db, username, "2fa_activado", "Verificación en dos pasos activada")
        return {"backup_codes": codes, "user": public_user(store, u)}


def disable_2fa(store: Store, username: str, password: str, code: str) -> dict:
    with store.transaction() as db:
        u = db["users"][username]
        if not u.get("totp_enabled"):
            raise DomainError(409, "2fa_inactivo", "La verificación en dos pasos no está activa.")
        if u["role"] == "admin" and store.require_admin_2fa:
            raise DomainError(403, "2fa_obligatorio", "La cuenta de administrador debe tener la verificación en dos pasos activa.")
        if u["password"] != hash_password(password, u["salt"]):
            raise DomainError(401, "credenciales", "La contraseña no es correcta.")
        secret = store.vault.decrypt(u["totp_secret"])
        ok = auth.use_backup_code(u, code) if "-" in (code or "") else bool(secret and auth.totp_step(secret, code, u.get("totp_last", 0)))
        if not ok:
            raise DomainError(401, "codigo_invalido", "El código no es válido.")
        for k in ("totp_secret", "totp_last", "backup_codes", "totp_pending"):
            u.pop(k, None)
        u["totp_enabled"] = False
        audit.record(db, username, "2fa_desactivado", "Verificación en dos pasos desactivada")
        return {"user": public_user(store, u)}


# ---------- mercado ----------

def display(db: dict, username: str) -> str:
    u = db["users"].get(username)
    return u["name"] if u else ("Mercado" if username == MARKET else username)


def active_listing(db: dict, tid: str) -> dict | None:
    return next((l for l in db["listings"] if l["tazo_id"] == tid and l["status"] == "activa"), None)


def transfers(db: dict, tid: str) -> list[tuple[int | None, dict]]:
    return [(b, t) for b, t in iter_txs(db["chain"], db["pending"])
            if t["payload"].get("type") == "TRANSFER" and t["payload"]["tazo_id"] == tid]


def tazo_view(db: dict, t: dict, viewer: str | None = None) -> dict:
    lst = active_listing(db, t["id"])
    for_sale = t["status"] == "activo" and (t["owner"] == MARKET or lst is not None)
    price = t["base_price"] if t["owner"] == MARKET else (lst["price"] if lst else None)
    prev = last_previous_owner(db, t["id"])
    moves = transfers(db, t["id"])
    return {
        **{k: t[k] for k in ("id", "name", "series", "rarity", "color", "base_price", "status")},
        "owner": t["owner"], "owner_name": display(db, t["owner"]),
        "image": _image_lookup(t["id"]),
        "for_sale": for_sale, "price": price,
        "sale_kind": None if not for_sale else ("primaria" if t["owner"] == MARKET else "reventa"),
        "previous_owner": prev["username"] if prev else None,
        "previous_owner_name": prev["name"] if prev else None,
        "listing_id": lst["id"] if lst else None,
        "mine": viewer is not None and t["owner"] == viewer,
        "transfers": len(moves),
        "pending": any(b is None for b, _ in moves) or any(p["payload"].get("tazo_id") == t["id"] for p in db["pending"]),
    }


def last_previous_owner(db: dict, tid: str) -> dict | None:
    moves = transfers(db, tid)
    if not moves:
        return None
    p = moves[-1][1]["payload"]
    return {"username": p["from"], "name": display(db, p["from"])}


def list_market(db: dict, viewer: str | None, q: str = "", rarity: str = "", kind: str = "", sort: str = "reciente") -> list[dict]:
    items = [tazo_view(db, t, viewer) for t in db["tazos"].values() if t["status"] == "activo"]
    items = [i for i in items if i["for_sale"]]
    if q:
        ql = q.lower()
        items = [i for i in items if ql in i["name"].lower() or ql in i["id"].lower() or ql in i["series"].lower()]
    if rarity:
        items = [i for i in items if i["rarity"] == rarity]
    if kind:
        items = [i for i in items if i["sale_kind"] == kind]
    keys = {
        "precio_asc": lambda i: i["price"], "precio_desc": lambda i: -i["price"],
        "nombre": lambda i: i["name"].lower(), "reciente": lambda i: -int(i["id"][3:]),
    }
    return sorted(items, key=keys.get(sort, keys["reciente"]))


def _where(db: dict, tx: dict) -> int | None:
    """Número del bloque donde quedó una transacción (None si sigue pendiente)."""
    for b in db["chain"]:
        if any(t["id"] == tx["id"] for t in b["transactions"]):
            return b["index"]
    return None


def buy(store: Store, buyer: str, tid: str) -> dict:
    with store.transaction() as db:
        ensure_integrity(db)
        t = db["tazos"].get(tid)
        if not t or t["status"] != "activo":
            raise DomainError(404, "tazo_no_disponible", "Ese tazo no existe o ya fue retirado.")
        lst = active_listing(db, tid)
        if t["owner"] == buyer:
            raise DomainError(409, "es_tuyo", "Ese tazo ya es tuyo.")
        if t["owner"] != MARKET and not lst:
            raise DomainError(409, "no_en_venta", "Ese tazo no está a la venta.")
        price = t["base_price"] if t["owner"] == MARKET else lst["price"]
        seller = t["owner"]
        b = db["users"][buyer]
        if b["balance"] < price:
            raise DomainError(402, "saldo_insuficiente",
                              f"Saldo insuficiente: tienes ${b['balance']:.2f} y el tazo cuesta ${price:.2f}.")
        b["balance"] = money(b["balance"] - price)
        if seller in db["users"]:
            db["users"][seller]["balance"] = money(db["users"][seller]["balance"] + price)
        kind = "primaria" if seller == MARKET else "reventa"
        tx = make_tx(now(), f"[TRANSFER] Tazo {tid} TRANSFERIDO DE: {display(db, seller)} A: {b['name']}",
                     {"type": "TRANSFER", "tazo_id": tid, "tazo_name": t["name"], "from": seller, "from_name": display(db, seller),
                      "to": buyer, "to_name": b["name"], "price": price, "kind": kind})
        sign_tx(store, db, tx, buyer)                                   # autoriza quien compra
        if kind == "reventa":                                           # y quien vende, con su oferta firmada
            o = lst["offer"]
            sign_tx(store, db, tx, seller, message=o["message"], signature=o["signature"])
        t["owner"] = buyer
        if lst:
            lst["status"] = "vendida"
            lst["sold_at"] = now()
            lst["buyer"] = buyer
        block = queue_tx(db, tx)
        audit.record(db, buyer, "compra", f"{tid} a {display(db, seller)} por ${price:.2f}")
        if block:
            audit.record(db, "sistema", "bloque_minado", f"Bloque #{block['index']} con {len(block['transactions'])} transacciones")
        return {"tazo": tazo_view(db, t, buyer), "tx": tx, "block": block, "pending": len(db["pending"]),
                "block_size": db["meta"]["block_size"], "balance": b["balance"]}


def create_listing(store: Store, seller: str, tid: str, price: float) -> dict:
    if price <= 0 or price > 100000:
        raise DomainError(422, "precio_invalido", "El precio debe ser mayor que 0.")
    with store.transaction() as db:
        ensure_integrity(db)
        t = db["tazos"].get(tid)
        if not t or t["status"] != "activo":
            raise DomainError(404, "tazo_no_disponible", "Ese tazo no existe o está retirado.")
        if t["owner"] != seller:
            raise DomainError(403, "no_eres_dueno", "Solo el dueño puede poner a la venta este tazo.")
        if active_listing(db, tid):
            raise DomainError(409, "ya_publicado", "Ese tazo ya está publicado. Cancela la publicación para cambiar el precio.")
        lid = db["meta"]["next_listing"]
        db["meta"]["next_listing"] = lid + 1
        message = offer_message(lid, tid, money(price), seller)
        db["listings"].append({"id": lid, "tazo_id": tid, "seller": seller, "price": money(price),
                               "status": "activa", "created_at": now(),
                               "offer": {"message": message, "signature": store.keys.sign(seller, message)}})
        audit.record(db, seller, "venta_publicada", f"{tid} a ${money(price):.2f}")
        return {"listing_id": lid, "tazo": tazo_view(db, t, seller)}


def cancel_listing(store: Store, user: str, tid: str) -> dict:
    with store.transaction() as db:
        lst = active_listing(db, tid)
        if not lst:
            raise DomainError(404, "sin_publicacion", "Ese tazo no tiene una publicación activa.")
        if lst["seller"] != user and db["users"][user]["role"] != "admin":
            raise DomainError(403, "no_eres_dueno", "Solo quien lo publicó puede cancelar la venta.")
        lst["status"] = "cancelada"
        lst["closed_at"] = now()
        audit.record(db, user, "venta_cancelada", tid)
        return {"tazo": tazo_view(db, db["tazos"][tid], user)}


def my_collection(db: dict, username: str) -> list[dict]:
    return [tazo_view(db, t, username) for t in db["tazos"].values() if t["owner"] == username and t["status"] == "activo"]


def my_activity(db: dict, username: str) -> list[dict]:
    out = []
    for bidx, tx in iter_txs(db["chain"], db["pending"]):
        p = tx["payload"]
        if p.get("type") == "TRANSFER" and username in (p["from"], p["to"]):
            t = db["tazos"][p["tazo_id"]]
            out.append({"block": bidx, "when": tx["timestamp"], "tazo_id": t["id"], "tazo_name": t["name"],
                        "action": "compra" if p["to"] == username else "venta",
                        "price": p["price"], "counterparty": display(db, p["from"] if p["to"] == username else p["to"])})
    return list(reversed(out))


# ---------- historial / trazabilidad ----------

def history(db: dict, tid: str) -> dict:
    t = db["tazos"].get(tid)
    if not t:
        raise DomainError(404, "no_existe", "Ese tazo no existe.")
    events = []
    blocks = {b["index"]: b for b in db["chain"]}
    where = {t["id"]: i for b in db["chain"] for i, t in enumerate(b["transactions"])}
    for bidx, tx in iter_txs(db["chain"], db["pending"]):
        p = tx["payload"]
        if p.get("tazo_id") != tid:
            continue
        b = blocks.get(bidx)
        ev = {"block": bidx, "when": tx["timestamp"], "type": p["type"], "text": tx["data"], "tx_id": tx["id"],
              "signers": [s["signer"] for s in tx.get("signatures", [])], "pending": b is None,
              "hash": b["hash"] if b else None, "prev_hash": b["prev_hash"] if b else None,
              "nonce": b["nonce"] if b else None, "merkle_root": b["merkle_root"] if b else None,
              "block_txs": len(b["transactions"]) if b else None, "position": where.get(tx["id"])}
        if p["type"] == "TRANSFER":
            ev.update({"from": p["from"], "from_name": display(db, p["from"]), "to": p["to"],
                       "to_name": display(db, p["to"]), "price": p["price"], "kind": p["kind"]})
        elif p["type"] == "MINT":
            ev.update({"to": p["owner"], "to_name": display(db, p["owner"]), "price": p.get("price")})
        events.append(ev)
    return {"tazo": tazo_view(db, t), "events": events, "integrity": integrity(db)}


def proof_for(db: dict, block_index: int, position: int) -> dict:
    """Prueba de Merkle: demuestra que una transacción está en un bloque sin mostrar todas las demás."""
    if not 0 <= block_index < len(db["chain"]):
        raise DomainError(404, "bloque_no_existe", "Ese bloque no existe.")
    b = db["chain"][block_index]
    if not 0 <= position < len(b["transactions"]):
        raise DomainError(404, "tx_no_existe", "Ese bloque no tiene esa transacción.")
    ids = [tx_id(t) for t in b["transactions"]]          # se recalculan: si alguien editó una, no coincidirá
    proof = merkle_proof(ids, position)
    tx = b["transactions"][position]
    return {"block": block_index, "position": position, "transactions": len(ids), "tx": tx,
            "leaf": ids[position], "proof": proof, "merkle_root": b["merkle_root"],
            "valid": verify_proof(ids[position], proof, b["merkle_root"]),
            "signatures": [{"signer": s["signer"], "valid": verify_tx(tx, pubkeys(db)) is None} for s in tx.get("signatures", [])],
            "signature_error": verify_tx(tx, pubkeys(db))}


# ---------- administrador ----------

def analytics(db: dict) -> dict:
    sales = [(bidx, tx) for bidx, tx in iter_txs(db["chain"], db["pending"]) if tx["payload"].get("type") == "TRANSFER"]
    bought, spent = defaultdict(int), defaultdict(float)
    sold_n, earned = defaultdict(int), defaultdict(float)
    cost_basis: dict[tuple[str, str], float] = {}    # (usuario, tazo) -> lo que pagó
    resales, flips = defaultdict(lambda: {"ventas": 0, "ganancia": 0.0, "ingresos": 0.0}), []
    by_day = defaultdict(lambda: {"ventas": 0, "monto": 0.0, "primarias": 0, "reventas": 0})
    for bidx, tx in sales:
        p = tx["payload"]
        buyer, seller, price, tid = p["to"], p["from"], p["price"], p["tazo_id"]
        bought[buyer] += 1
        spent[buyer] += price
        if seller != MARKET:
            sold_n[seller] += 1
            earned[seller] += price
            paid = cost_basis.get((seller, tid), 0.0)
            r = resales[seller]
            r["ventas"] += 1
            r["ingresos"] += price
            r["ganancia"] += price - paid
            flips.append({"tazo_id": tid, "tazo_name": db["tazos"][tid]["name"], "seller": seller,
                          "seller_name": display(db, seller), "bought_for": paid, "sold_for": price,
                          "profit": money(price - paid), "block": bidx})
        cost_basis[(buyer, tid)] = price
        d = by_day[tx["timestamp"][:10]]
        d["ventas"] += 1
        d["monto"] += price
        d["primarias" if p["kind"] == "primaria" else "reventas"] += 1

    def row(u):
        usr = db["users"].get(u, {})
        return {"username": u, "name": display(db, u), "role": usr.get("role", "")}

    buyers = [{**row(u), "compras": bought[u], "gastado": money(spent[u]),
               "ventas": sold_n[u], "reventa": sold_n[u] > 0} for u in bought]
    buyers.sort(key=lambda r: (-r["gastado"], r["username"]))
    resellers = [{**row(u), **{"ventas": v["ventas"], "ingresos": money(v["ingresos"]), "ganancia": money(v["ganancia"])}}
                 for u, v in resales.items()]
    resellers.sort(key=lambda r: (-r["ganancia"], r["username"]))
    total = sum(tx["payload"]["price"] for _, tx in sales)
    resale_n = sum(1 for _, tx in sales if tx["payload"]["kind"] == "reventa")
    tz = [t for t in db["tazos"].values() if t["status"] == "activo"]
    hot: dict[str, int] = defaultdict(int)
    for _, tx in sales:
        hot[tx["payload"]["tazo_id"]] += 1
    most_traded = sorted(({"tazo_id": k, "name": db["tazos"][k]["name"], "transferencias": v} for k, v in hot.items()),
                         key=lambda r: (-r["transferencias"], r["tazo_id"]))[:5]
    return {
        "kpis": {
            "ventas": len(sales), "volumen": money(total), "reventas": resale_n,
            "pct_reventa": round(100 * resale_n / len(sales), 1) if sales else 0.0,
            "tazos": len(tz), "en_venta": sum(1 for t in tz if tazo_view(db, t)["for_sale"]),
            "usuarios": sum(1 for u in db["users"].values() if u["role"] == "comprador"),
            "bloques": len(db["chain"]), "pendientes": len(db["pending"]),
        },
        "buyers": buyers, "resellers": resellers,
        "flips": sorted(flips, key=lambda f: -f["profit"])[:10],
        "by_day": [{"day": d, **{k: (money(v) if k == "monto" else v) for k, v in vals.items()}} for d, vals in sorted(by_day.items())],
        "most_traded": most_traded,
        "recent": [{"block": bidx, "when": tx["timestamp"], "text": tx["data"], "price": tx["payload"]["price"],
                    "kind": tx["payload"]["kind"], "tazo_id": tx["payload"]["tazo_id"]} for bidx, tx in reversed(sales[-12:])],
    }


def admin_inventory(db: dict) -> list[dict]:
    return [tazo_view(db, t) for t in db["tazos"].values()]


def burn(store: Store, tid: str, admin: str) -> dict:
    with store.transaction() as db:
        ensure_integrity(db)
        t = db["tazos"].get(tid)
        if not t or t["status"] != "activo":
            raise DomainError(404, "tazo_no_disponible", "Ese tazo no existe o ya está retirado.")
        lst = active_listing(db, tid)
        if lst:
            lst["status"] = "cancelada"
        tx = make_tx(now(), f"[BURN] Tazo {tid} RETIRADO POR: Admin",
                     {"type": "BURN", "tazo_id": tid, "tazo_name": t["name"], "by": admin})
        sign_tx(store, db, tx, admin)
        t["status"] = "retirado"
        queue_tx(db, tx)
        audit.record(db, admin, "tazo_retirado", tid)
        return {"tazo": tazo_view(db, t)}


def mine_now(store: Store, admin: str) -> dict:
    """El administrador pide minar ya las transacciones pendientes (aunque no lleguen al mínimo)."""
    with store.transaction() as db:
        ensure_integrity(db)
        if not db["pending"]:
            raise DomainError(409, "sin_pendientes", "No hay transacciones pendientes por minar.")
        block = mine_pending(db)
        audit.record(db, admin, "bloque_minado", f"Bloque #{block['index']} con {len(block['transactions'])} transacciones (manual)")
        return {"block": block, "pending": len(db["pending"])}


def audit_log(db: dict, limit: int = 200, action: str = "") -> dict:
    entries = [e for e in db["audit"] if not action or e["action"] == action]
    return {"entries": list(reversed(entries))[:limit], "total": len(db["audit"]), "integrity": audit.verify(db)}


# ---------- demo de alteración ----------

def tamper(store: Store, index: int, new_text: str) -> dict:
    """Edita el texto de una transacción a propósito para enseñar qué pasa (como si alguien tocara el JSON)."""
    with store.transaction() as db:
        if db["demo_backup"] is None:
            db["demo_backup"] = copy.deepcopy(db["chain"])
        if not 0 <= index < len(db["chain"]):
            raise DomainError(404, "bloque_no_existe", "Ese bloque no existe.")
        db["chain"][index]["transactions"][0]["data"] = new_text
        audit.record(db, "admin", "demo_alteracion", f"Se alteró el bloque #{index}", ok=False)
        return {"tampered": index}


def restore(store: Store) -> dict:
    with store.transaction() as db:
        if db["demo_backup"] is None:
            raise DomainError(409, "sin_copia", "No hay alteraciones que deshacer.")
        db["chain"] = db["demo_backup"]
        db["demo_backup"] = None
        audit.record(db, "admin", "demo_restauracion", "Se deshizo la alteración")
        return {"restored": True}
