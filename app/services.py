"""Reglas del mercado: compra, reventa, historial, análisis y demo de alteración.

Toda operación que cambia datos corre dentro de `store.transaction()` y antes revisa la
integridad de la cadena. Si algo no coincide, la operación se cancela (409), no se guarda
nada y la app sigue funcionando (RN-09).
"""
from __future__ import annotations

import copy
import hashlib
import secrets
from collections import defaultdict
from datetime import datetime, timezone

from .blockchain import GENESIS_PREV, check_integrity, mine_block
from .errors import DomainError
from .store import Store

MARKET = "mercado"          # dueño de los tazos que aún no se han vendido
INITIAL_BALANCE = 500.0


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


# ---------- cadena ----------

def append_block(db: dict, data: str, payload: dict) -> dict:
    chain = db["chain"]
    prev = chain[-1]["hash"] if chain else GENESIS_PREV
    block = mine_block(len(chain), now(), db["meta"]["difficulty"], data, payload, prev)
    chain.append(block)
    return block


def ensure_integrity(db: dict) -> None:
    res = check_integrity(db["chain"], db["tazos"])
    if not res["valid"]:
        raise DomainError(
            409, "cadena_alterada",
            "Operación cancelada: los datos no coinciden con el bloque al que se había llegado. "
            f"Bloque #{res['failed_index']}: {res['reason']}",
            failed_index=res["failed_index"],
        )


def mint(db: dict, name: str, series: str, rarity: str, price: float, color: str, by: str = "Admin") -> dict:
    n = db["meta"]["next_tazo"]
    db["meta"]["next_tazo"] = n + 1
    tid = f"TZ-{n:03d}"
    db["tazos"][tid] = {
        "id": tid, "name": name, "series": series, "rarity": rarity, "color": color,
        "base_price": money(price), "owner": MARKET, "status": "activo", "created_at": now(),
    }
    append_block(db, f"[MINT] Tazo {tid} CREADO PARA: {MARKET}",
                 {"type": "MINT", "tazo_id": tid, "tazo_name": name, "series": series, "rarity": rarity,
                  "owner": MARKET, "by": by, "price": money(price)})
    return db["tazos"][tid]


# ---------- usuarios y sesiones ----------

def create_user(db: dict, username: str, password: str, name: str, role: str, balance: float = INITIAL_BALANCE) -> dict:
    username = username.strip().lower()
    if username in db["users"] or username == MARKET:
        raise DomainError(409, "usuario_existente", "Ese nombre de usuario ya está en uso.")
    salt = secrets.token_hex(8)
    db["users"][username] = {
        "username": username, "name": name.strip() or username, "role": role,
        "salt": salt, "password": hash_password(password, salt),
        "balance": money(balance), "created_at": now(),
    }
    return db["users"][username]


def login(store: Store, username: str, password: str) -> dict:
    with store.transaction() as db:
        u = db["users"].get(username.strip().lower())
        if not u or u["password"] != hash_password(password, u["salt"]):
            raise DomainError(401, "credenciales", "Usuario o contraseña incorrectos.")
        token = secrets.token_urlsafe(24)
        db["sessions"][token] = u["username"]
        return {"token": token, "user": public_user(u)}


def public_user(u: dict) -> dict:
    return {"username": u["username"], "name": u["name"], "role": u["role"], "balance": u["balance"]}


def user_from_token(store: Store, token: str | None) -> dict | None:
    if not token:
        return None
    db = store.read()
    name = db["sessions"].get(token)
    return db["users"].get(name) if name else None


# ---------- mercado ----------

def display(db: dict, username: str) -> str:
    u = db["users"].get(username)
    return u["name"] if u else ("Mercado" if username == MARKET else username)


def active_listing(db: dict, tid: str) -> dict | None:
    return next((l for l in db["listings"] if l["tazo_id"] == tid and l["status"] == "activa"), None)


def tazo_view(db: dict, t: dict, viewer: str | None = None) -> dict:
    lst = active_listing(db, t["id"])
    for_sale = t["status"] == "activo" and (t["owner"] == MARKET or lst is not None)
    price = t["base_price"] if t["owner"] == MARKET else (lst["price"] if lst else None)
    prev = last_previous_owner(db, t["id"])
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
        "transfers": sum(1 for b in db["chain"] if b["payload"].get("type") == "TRANSFER" and b["payload"]["tazo_id"] == t["id"]),
    }


def last_previous_owner(db: dict, tid: str) -> dict | None:
    for b in reversed(db["chain"]):
        p = b["payload"]
        if p.get("type") == "TRANSFER" and p["tazo_id"] == tid:
            return {"username": p["from"], "name": display(db, p["from"])}
    return None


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
        block = append_block(
            db, f"[TRANSFER] Tazo {tid} TRANSFERIDO DE: {display(db, seller)} A: {b['name']}",
            {"type": "TRANSFER", "tazo_id": tid, "tazo_name": t["name"], "from": seller, "from_name": display(db, seller),
             "to": buyer, "to_name": b["name"], "price": price, "kind": kind},
        )
        t["owner"] = buyer
        if lst:
            lst["status"] = "vendida"
            lst["sold_at"] = now()
            lst["buyer"] = buyer
        return {"tazo": tazo_view(db, t, buyer), "block": block, "balance": b["balance"]}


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
        db["listings"].append({"id": lid, "tazo_id": tid, "seller": seller, "price": money(price),
                               "status": "activa", "created_at": now()})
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
        return {"tazo": tazo_view(db, db["tazos"][tid], user)}


def my_collection(db: dict, username: str) -> list[dict]:
    return [tazo_view(db, t, username) for t in db["tazos"].values() if t["owner"] == username and t["status"] == "activo"]


def my_activity(db: dict, username: str) -> list[dict]:
    out = []
    for b in db["chain"]:
        p = b["payload"]
        if p.get("type") == "TRANSFER" and username in (p["from"], p["to"]):
            t = db["tazos"][p["tazo_id"]]
            out.append({"block": b["index"], "when": b["timestamp"], "tazo_id": t["id"], "tazo_name": t["name"],
                        "action": "compra" if p["to"] == username else "venta",
                        "price": p["price"], "counterparty": display(db, p["from"] if p["to"] == username else p["to"])})
    return list(reversed(out))


# ---------- historial / trazabilidad ----------

def history(db: dict, tid: str) -> dict:
    t = db["tazos"].get(tid)
    if not t:
        raise DomainError(404, "no_existe", "Ese tazo no existe.")
    events = []
    for b in db["chain"]:
        p = b["payload"]
        if p.get("tazo_id") != tid:
            continue
        ev = {"block": b["index"], "when": b["timestamp"], "type": p["type"], "text": b["data"],
              "hash": b["hash"], "prev_hash": b["prev_hash"], "nonce": b["nonce"]}
        if p["type"] == "TRANSFER":
            ev.update({"from": p["from"], "from_name": display(db, p["from"]), "to": p["to"],
                       "to_name": display(db, p["to"]), "price": p["price"], "kind": p["kind"]})
        elif p["type"] == "MINT":
            ev.update({"to": p["owner"], "to_name": display(db, p["owner"]), "price": p.get("price")})
        events.append(ev)
    return {"tazo": tazo_view(db, t), "events": events,
            "integrity": check_integrity(db["chain"], db["tazos"])}


# ---------- administrador ----------

def analytics(db: dict) -> dict:
    sales = [b for b in db["chain"] if b["payload"].get("type") == "TRANSFER"]
    bought, spent = defaultdict(int), defaultdict(float)
    sold_n, earned = defaultdict(int), defaultdict(float)
    cost_basis: dict[tuple[str, str], float] = {}    # (usuario, tazo) -> lo que pagó
    resales, flips = defaultdict(lambda: {"ventas": 0, "ganancia": 0.0, "ingresos": 0.0}), []
    by_day = defaultdict(lambda: {"ventas": 0, "monto": 0.0, "primarias": 0, "reventas": 0})
    for b in sales:
        p = b["payload"]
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
                          "profit": money(price - paid), "block": b["index"]})
        cost_basis[(buyer, tid)] = price
        d = by_day[b["timestamp"][:10]]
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
    total = sum(b["payload"]["price"] for b in sales)
    resale_n = sum(1 for b in sales if b["payload"]["kind"] == "reventa")
    tz = [t for t in db["tazos"].values() if t["status"] == "activo"]
    hot: dict[str, int] = defaultdict(int)
    for b in sales:
        hot[b["payload"]["tazo_id"]] += 1
    most_traded = sorted(({"tazo_id": k, "name": db["tazos"][k]["name"], "transferencias": v} for k, v in hot.items()),
                         key=lambda r: (-r["transferencias"], r["tazo_id"]))[:5]
    return {
        "kpis": {
            "ventas": len(sales), "volumen": money(total), "reventas": resale_n,
            "pct_reventa": round(100 * resale_n / len(sales), 1) if sales else 0.0,
            "tazos": len(tz), "en_venta": sum(1 for t in tz if tazo_view(db, t)["for_sale"]),
            "usuarios": sum(1 for u in db["users"].values() if u["role"] == "comprador"),
            "bloques": len(db["chain"]),
        },
        "buyers": buyers, "resellers": resellers,
        "flips": sorted(flips, key=lambda f: -f["profit"])[:10],
        "by_day": [{"day": d, **{k: (money(v) if k == "monto" else v) for k, v in vals.items()}} for d, vals in sorted(by_day.items())],
        "most_traded": most_traded,
        "recent": [{"block": b["index"], "when": b["timestamp"], "text": b["data"], "price": b["payload"]["price"],
                    "kind": b["payload"]["kind"], "tazo_id": b["payload"]["tazo_id"]} for b in reversed(sales[-12:])],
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
        append_block(db, f"[BURN] Tazo {tid} RETIRADO POR: Admin", {"type": "BURN", "tazo_id": tid, "tazo_name": t["name"], "by": admin})
        t["status"] = "retirado"
        return {"tazo": tazo_view(db, t)}


# ---------- demo de alteración ----------

def tamper(store: Store, index: int, new_text: str) -> dict:
    """Edita el texto de un bloque a propósito para enseñar qué pasa (como si alguien tocara el JSON)."""
    with store.transaction() as db:
        if db["demo_backup"] is None:
            db["demo_backup"] = copy.deepcopy(db["chain"])
        if not 0 <= index < len(db["chain"]):
            raise DomainError(404, "bloque_no_existe", "Ese bloque no existe.")
        db["chain"][index]["data"] = new_text
        return {"tampered": index}


def restore(store: Store) -> dict:
    with store.transaction() as db:
        if db["demo_backup"] is None:
            raise DomainError(409, "sin_copia", "No hay alteraciones que deshacer.")
        db["chain"] = db["demo_backup"]
        db["demo_backup"] = None
        return {"restored": True}
