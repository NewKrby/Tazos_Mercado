from app.blockchain import (GENESIS_PREV, make_tx, merkle_proof, merkle_root, mine_block, tx_id, validate_chain,
                            verify_proof, verify_tx)
from app.crypto import generate_keypair, sign_message


def txs_for(i, n=2):
    return [make_tx("2026-10-27T10:00:00", f"[PRACTICA] bloque {i} tx {k}", {"type": "PRACTICA", "n": k}) for k in range(n)]


def make_chain(n=3):
    chain, prev = [], GENESIS_PREV
    for i in range(n):
        b = mine_block(i, "2026-10-27T10:00:00", 3, txs_for(i), prev)
        chain.append(b)
        prev = b["hash"]
    return chain


def test_valid_chain():
    assert validate_chain(make_chain())["valid"]


def test_difficulty_met():
    assert all(b["hash"].startswith("000") for b in make_chain())


def test_block_holds_several_transactions():
    assert all(len(b["transactions"]) == 2 for b in make_chain())


def test_modified_transaction_detected_by_merkle_root():
    chain = make_chain()
    chain[1]["transactions"][0]["data"] = "otra cosa"
    r = validate_chain(chain)
    assert not r["valid"] and r["failed_index"] == 1 and "Merkle" in r["reason"]


def test_recomputed_block_breaks_next_link():
    chain = make_chain()
    chain[1] = mine_block(1, "2026-10-27T10:00:00", 3, txs_for(9), chain[1]["prev_hash"])
    r = validate_chain(chain)
    assert not r["valid"] and r["failed_index"] == 2


def test_empty_chain_invalid():
    assert not validate_chain([])["valid"]


def test_merkle_proofs_for_every_leaf_size():
    for n in (1, 2, 3, 4, 5, 7, 8):
        ids = [f"{k:064x}" for k in range(n)]
        root = merkle_root(ids)
        assert all(verify_proof(ids[i], merkle_proof(ids, i), root) for i in range(n))
        assert not verify_proof(ids[0], merkle_proof(ids, 0), "f" * 64)


def test_signature_is_checked_and_forgery_detected():
    priv, pub = generate_keypair()
    other_priv, _ = generate_keypair()
    tx = make_tx("2026-10-27T10:00:00", "[BURN] Tazo TZ-001 RETIRADO POR: Admin",
                 {"type": "BURN", "tazo_id": "TZ-001", "tazo_name": "X", "by": "admin"})
    keys = {"admin": pub}
    assert verify_tx(tx, keys) is not None                                   # sin firma
    tx["signatures"] = [{"signer": "admin", "public_key": pub, "signature": sign_message(other_priv, tx["id"])}]
    assert "no es válida" in verify_tx(tx, keys)                              # firmada con otra llave
    tx["signatures"] = [{"signer": "admin", "public_key": pub, "signature": sign_message(priv, tx["id"])}]
    assert verify_tx(tx, keys) is None
    tx["payload"]["tazo_id"] = "TZ-002"                                       # cambiar el contenido invalida todo
    assert verify_tx(tx, keys) is not None and tx_id(tx) != tx["id"]
