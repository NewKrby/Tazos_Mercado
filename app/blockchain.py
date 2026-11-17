"""Núcleo de la cadena de bloques: hash SHA-256, minado (prueba de trabajo) y validación.

Cada bloque guarda: index, timestamp, nonce, prev_hash, hash, data (texto legible),
payload (el mismo evento en forma estructurada) y difficulty.

    hash = SHA-256( index, timestamp, difficulty, data, payload, prev_hash | nonce )
"""
from __future__ import annotations

import hashlib
import json
import time

GENESIS_PREV = "0" * 64
HASH_FIELDS = ("index", "timestamp", "difficulty", "data", "payload", "prev_hash")


def _base(block: dict) -> str:
    body = {k: block[k] for k in HASH_FIELDS}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_hash(block: dict) -> str:
    """Recalcula el hash de un bloque a partir de su contenido y su nonce."""
    return hashlib.sha256(f"{_base(block)}|{block['nonce']}".encode("utf-8")).hexdigest()


def mine_block(index: int, timestamp: str, difficulty: int, data: str, payload: dict, prev_hash: str) -> dict:
    """Prueba valores de nonce hasta que el hash empiece con `difficulty` ceros."""
    draft = {
        "index": index, "timestamp": timestamp, "difficulty": difficulty,
        "data": data, "payload": payload, "prev_hash": prev_hash,
    }
    base = (_base(draft) + "|").encode("utf-8")
    prefix = "0" * difficulty
    nonce = 0
    while True:
        digest = hashlib.sha256(base + str(nonce).encode()).hexdigest()
        if digest.startswith(prefix):
            break
        nonce += 1
    return {
        "index": index, "timestamp": timestamp, "nonce": nonce, "prev_hash": prev_hash,
        "hash": digest, "data": data, "payload": payload, "difficulty": difficulty,
    }


def mine_with_stats(index: int, timestamp: str, difficulty: int, data: str, payload: dict,
                    prev_hash: str, max_seconds: float = 60.0) -> tuple[dict, dict]:
    """Igual que mine_block, pero mide cuánto tardó y cuántos intentos hizo (para la práctica)."""
    draft = {"index": index, "timestamp": timestamp, "difficulty": difficulty,
             "data": data, "payload": payload, "prev_hash": prev_hash}
    base = (_base(draft) + "|").encode("utf-8")
    prefix = "0" * difficulty
    nonce, start = 0, time.perf_counter()
    while True:
        digest = hashlib.sha256(base + str(nonce).encode()).hexdigest()
        if digest.startswith(prefix):
            break
        nonce += 1
        if nonce % 20000 == 0 and time.perf_counter() - start > max_seconds:
            raise TimeoutError
    seconds = time.perf_counter() - start
    block = {"index": index, "timestamp": timestamp, "nonce": nonce, "prev_hash": prev_hash,
             "hash": digest, "data": data, "payload": payload, "difficulty": difficulty}
    return block, {"attempts": nonce + 1, "seconds": seconds}


def _result(valid: bool, blocks: int, failed_index: int | None = None, reason: str | None = None) -> dict:
    return {"valid": valid, "blocks": blocks, "failed_index": failed_index, "reason": reason}


def validate_chain(chain: list[dict]) -> dict:
    """Recorre la cadena y devuelve el primer bloque que no coincide (si lo hay)."""
    total = len(chain)
    if total == 0:
        return _result(False, 0, 0, "La cadena está vacía: falta el bloque génesis.")
    prev_hash = GENESIS_PREV
    for pos, block in enumerate(chain):
        try:
            if block["index"] != pos:
                return _result(False, total, pos, "El número del bloque no coincide con su posición en la cadena.")
            if compute_hash(block) != block["hash"]:
                return _result(False, total, pos, "El contenido del bloque fue modificado: su hash ya no coincide con el que se había registrado.")
            if block["prev_hash"] != prev_hash:
                return _result(False, total, pos, "El hash previo no coincide con el hash del bloque anterior.")
            if not block["hash"].startswith("0" * int(block["difficulty"])):
                return _result(False, total, pos, "El hash no cumple la dificultad de minado.")
        except (KeyError, TypeError, ValueError):
            return _result(False, total, pos, "El bloque está incompleto o tiene un formato inválido.")
        prev_hash = block["hash"]
    return _result(True, total)


def replay_state(chain: list[dict]) -> tuple[dict, tuple[int, str] | None]:
    """Reconstruye dueño y estado de cada tazo solo con los eventos de la cadena."""
    state: dict[str, dict] = {}
    for block in chain:
        p = block.get("payload") or {}
        kind, tid, idx = p.get("type"), p.get("tazo_id"), block["index"]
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


def check_integrity(chain: list[dict], tazos: dict) -> dict:
    """Valida la cadena y además que el inventario del JSON coincida con lo que dice la cadena."""
    res = validate_chain(chain)
    if not res["valid"]:
        return res
    state, err = replay_state(chain)
    total = len(chain)
    if err:
        return _result(False, total, err[0], err[1])
    for tid, tazo in tazos.items():
        s = state.get(tid)
        if s is None:
            return _result(False, total, total - 1, f"El tazo {tid} está en el JSON pero nunca se registró en la cadena.")
        if s["owner"] != tazo.get("owner") or s["status"] != tazo.get("status"):
            return _result(False, total, s["last_index"],
                           f"El dueño o el estado de {tid} en el JSON no coincide con lo registrado en la cadena.")
    for tid, s in state.items():
        if tid not in tazos:
            return _result(False, total, s["last_index"], f"El tazo {tid} está en la cadena pero falta en el JSON.")
    return res
