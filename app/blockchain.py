"""Núcleo de la cadena de bloques: transacciones firmadas, árbol de Merkle, SHA-256 y minado.

Un bloque agrupa VARIAS transacciones. Cada transacción es un evento (MINT, TRANSFER, BURN...)
firmado digitalmente por quien lo autoriza:

    tx_id       = SHA-256( timestamp, data, payload )
    merkle_root = raíz del árbol de Merkle de los tx_id del bloque
    hash        = SHA-256( index, timestamp, difficulty, merkle_root, prev_hash | nonce )

Cambiar una sola transacción cambia su tx_id, luego la raíz de Merkle y luego el hash del
bloque, así que se detecta. Con la raíz basta una "prueba de Merkle" (unos pocos hashes) para
demostrar que una transacción está dentro de un bloque sin revisar todas las demás.
"""
from __future__ import annotations

import hashlib
import json
import time

from .crypto import verify_signature

GENESIS_PREV = "0" * 64
HEADER_FIELDS = ("index", "timestamp", "difficulty", "merkle_root", "prev_hash")
SYSTEM = "sistema"          # firma el bloque génesis
MARKET = "mercado"          # dueño de los tazos que aún no se han vendido


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------- transacciones ----------

def tx_id(tx: dict) -> str:
    """Identificador de una transacción: hash de lo que se firma (sin las firmas)."""
    return sha(canon({"timestamp": tx["timestamp"], "data": tx["data"], "payload": tx["payload"]}))


def make_tx(timestamp: str, data: str, payload: dict) -> dict:
    tx = {"timestamp": timestamp, "data": data, "payload": payload, "signatures": []}
    tx["id"] = tx_id(tx)
    return tx


def offer_message(listing_id: int, tazo_id: str, price: float, seller: str) -> str:
    """Texto que firma el vendedor al publicar su tazo; después viaja dentro de la compra."""
    return f"OFERTA|{listing_id}|{tazo_id}|{float(price):.2f}|{seller}"


def required_signers(tx: dict) -> list[str]:
    p = tx.get("payload") or {}
    kind = p.get("type")
    if kind == "GENESIS":
        return [SYSTEM]
    if kind in ("MINT", "BURN"):
        return [p.get("by", "")]
    if kind == "TRANSFER":
        return [p.get("to", "")] + ([p["from"]] if p.get("from") != MARKET else [])
    return []            # PRACTICA y otros: no requieren firma


def verify_tx(tx: dict, pubkeys: dict[str, str]) -> str | None:
    """Devuelve None si la transacción es válida o el motivo si no lo es."""
    try:
        if tx_id(tx) != tx["id"]:
            return "El contenido de la transacción no coincide con su identificador."
        sigs = {s["signer"]: s for s in tx.get("signatures", [])}
        for who in required_signers(tx):
            s = sigs.get(who)
            if not s:
                return f"Falta la firma digital de {who}."
            if pubkeys.get(who) != s.get("public_key"):
                return f"La llave pública de {who} no coincide con la registrada."
            p = tx["payload"]
            if p.get("type") == "TRANSFER" and who == p["from"]:
                message = s.get("message", "")
                parts = message.split("|")
                if (len(parts) != 5 or parts[0] != "OFERTA" or parts[2] != p["tazo_id"]
                        or parts[3] != f"{float(p['price']):.2f}" or parts[4] != who):
                    return f"La oferta firmada por {who} no corresponde a esta venta."
            else:
                message = tx["id"]
            if not verify_signature(s["public_key"], message, s["signature"]):
                return f"La firma digital de {who} no es válida."
    except (KeyError, TypeError, ValueError, AttributeError):
        return "La transacción está incompleta o tiene un formato inválido."
    return None


# ---------- árbol de Merkle ----------

def _pair(a: str, b: str) -> str:
    return sha(a + b)


def merkle_root(ids: list[str]) -> str:
    if not ids:
        return sha("")
    level = list(ids)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [_pair(level[i], level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def merkle_proof(ids: list[str], position: int) -> list[dict]:
    """Hashes hermanos desde la hoja hasta la raíz (lo único necesario para comprobarla)."""
    proof, level, i = [], list(ids), position
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        sib = i ^ 1
        proof.append({"hash": level[sib], "side": "right" if sib > i else "left"})
        level = [_pair(level[k], level[k + 1]) for k in range(0, len(level), 2)]
        i //= 2
    return proof


def verify_proof(leaf: str, proof: list[dict], root: str) -> bool:
    h = leaf
    for step in proof:
        h = _pair(h, step["hash"]) if step["side"] == "right" else _pair(step["hash"], h)
    return h == root


# ---------- bloques ----------

def _header(block: dict) -> str:
    return canon({k: block[k] for k in HEADER_FIELDS})


def compute_hash(block: dict) -> str:
    """Recalcula el hash de un bloque a partir de su encabezado y su nonce."""
    return sha(f"{_header(block)}|{block['nonce']}")


def _draft(index: int, timestamp: str, difficulty: int, transactions: list[dict], prev_hash: str) -> dict:
    return {"index": index, "timestamp": timestamp, "difficulty": difficulty, "prev_hash": prev_hash,
            "merkle_root": merkle_root([tx_id(t) for t in transactions])}


def _finish(draft: dict, transactions: list[dict], nonce: int, digest: str) -> dict:
    return {"index": draft["index"], "timestamp": draft["timestamp"], "nonce": nonce,
            "prev_hash": draft["prev_hash"], "hash": digest, "merkle_root": draft["merkle_root"],
            "difficulty": draft["difficulty"], "transactions": transactions}


def mine_block(index: int, timestamp: str, difficulty: int, transactions: list[dict], prev_hash: str) -> dict:
    """Prueba valores de nonce hasta que el hash empiece con `difficulty` ceros."""
    draft = _draft(index, timestamp, difficulty, transactions, prev_hash)
    base = (_header(draft) + "|").encode("utf-8")
    prefix, nonce = "0" * difficulty, 0
    while True:
        digest = hashlib.sha256(base + str(nonce).encode()).hexdigest()
        if digest.startswith(prefix):
            return _finish(draft, transactions, nonce, digest)
        nonce += 1


def mine_with_stats(index: int, timestamp: str, difficulty: int, transactions: list[dict],
                    prev_hash: str, max_seconds: float = 60.0) -> tuple[dict, dict]:
    """Igual que mine_block, pero mide cuánto tardó y cuántos intentos hizo (para la práctica)."""
    draft = _draft(index, timestamp, difficulty, transactions, prev_hash)
    base = (_header(draft) + "|").encode("utf-8")
    prefix, nonce, start = "0" * difficulty, 0, time.perf_counter()
    while True:
        digest = hashlib.sha256(base + str(nonce).encode()).hexdigest()
        if digest.startswith(prefix):
            break
        nonce += 1
        if nonce % 20000 == 0 and time.perf_counter() - start > max_seconds:
            raise TimeoutError
    return _finish(draft, transactions, nonce, digest), {"attempts": nonce + 1, "seconds": time.perf_counter() - start}


# ---------- validación ----------

def _result(valid: bool, blocks: int, failed_index: int | None = None, reason: str | None = None) -> dict:
    return {"valid": valid, "blocks": blocks, "failed_index": failed_index, "reason": reason}


def validate_chain(chain: list[dict], pubkeys: dict[str, str] | None = None) -> dict:
    """Recorre la cadena y devuelve el primer bloque que no coincide (si lo hay).

    Si se pasan `pubkeys` (usuario -> llave pública) también se verifican las firmas.
    """
    total = len(chain)
    if total == 0:
        return _result(False, 0, 0, "La cadena está vacía: falta el bloque génesis.")
    prev_hash = GENESIS_PREV
    for pos, block in enumerate(chain):
        try:
            if block["index"] != pos:
                return _result(False, total, pos, "El número del bloque no coincide con su posición en la cadena.")
            txs = block["transactions"]
            if not txs:
                return _result(False, total, pos, "El bloque no contiene transacciones.")
            if merkle_root([tx_id(t) for t in txs]) != block["merkle_root"]:
                return _result(False, total, pos, "Las transacciones del bloque fueron modificadas: su raíz de Merkle ya no coincide con la que se había registrado.")
            if compute_hash(block) != block["hash"]:
                return _result(False, total, pos, "El contenido del bloque fue modificado: su hash ya no coincide con el que se había registrado.")
            if block["prev_hash"] != prev_hash:
                return _result(False, total, pos, "El hash previo no coincide con el hash del bloque anterior.")
            if not block["hash"].startswith("0" * int(block["difficulty"])):
                return _result(False, total, pos, "El hash no cumple la dificultad de minado.")
            if pubkeys is not None:
                for t in txs:
                    why = verify_tx(t, pubkeys)
                    if why:
                        return _result(False, total, pos, f"Firma digital inválida: {why}")
        except (KeyError, TypeError, ValueError):
            return _result(False, total, pos, "El bloque está incompleto o tiene un formato inválido.")
        prev_hash = block["hash"]
    return _result(True, total)


def iter_txs(chain: list[dict], pending: list[dict] | tuple = ()):
    """Recorre las transacciones en orden: primero las de los bloques y luego las pendientes."""
    for block in chain:
        for tx in block.get("transactions", []):
            yield block["index"], tx
    for tx in pending:
        yield None, tx


def replay_state(chain: list[dict], pending: list[dict] | tuple = ()) -> tuple[dict, tuple[int, str] | None]:
    """Reconstruye dueño y estado de cada tazo solo con los eventos de la cadena (y los pendientes)."""
    state: dict[str, dict] = {}
    for bidx, tx in iter_txs(chain, pending):
        idx = len(chain) if bidx is None else bidx
        p = tx.get("payload") or {}
        kind, tid = p.get("type"), p.get("tazo_id")
        if kind == "MINT":
            if tid in state:
                return state, (idx, f"El tazo {tid} aparece acuñado dos veces.")
            state[tid] = {"owner": p["owner"], "status": "activo", "last_index": idx}
        elif kind == "TRANSFER":
            s = state.get(tid)
            if s is None or s["status"] != "activo":
                return state, (idx, f"Se transfiere el tazo {tid}, que no existe o está retirado.")
            if s["owner"] != p["from"]:
                return state, (idx, f"{p['from']} no era el dueño de {tid} en ese momento.")
            s["owner"], s["last_index"] = p["to"], idx
        elif kind == "BURN":
            s = state.get(tid)
            if s is None or s["status"] != "activo":
                return state, (idx, f"Se retira el tazo {tid}, que no existe o ya estaba retirado.")
            s["status"], s["last_index"] = "retirado", idx
    return state, None


def check_integrity(chain: list[dict], tazos: dict, pubkeys: dict[str, str] | None = None,
                    pending: list[dict] | tuple = ()) -> dict:
    """Valida la cadena, las firmas y que el inventario del JSON coincida con lo que dice la cadena."""
    res = validate_chain(chain, pubkeys)
    if not res["valid"]:
        return res
    total = len(chain)
    if pubkeys is not None:
        for t in pending:
            why = verify_tx(t, pubkeys)
            if why:
                return _result(False, total, total, f"Transacción pendiente con firma inválida: {why}")
    state, err = replay_state(chain, pending)
    if err:
        return _result(False, total, err[0], err[1])
    for tid, tazo in tazos.items():
        s = state.get(tid)
        if s is None:
            return _result(False, total, total - 1, f"El tazo {tid} está en el JSON pero nunca se registró en la cadena.")
        if s["owner"] != tazo.get("owner") or s["status"] != tazo.get("status"):
            return _result(False, total, min(s["last_index"], total - 1),
                           f"El dueño o el estado de {tid} en el JSON no coincide con lo registrado en la cadena.")
    for tid, s in state.items():
        if tid not in tazos:
            return _result(False, total, min(s["last_index"], total - 1), f"El tazo {tid} está en la cadena pero falta en el JSON.")
    return res
