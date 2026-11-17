from app.blockchain import GENESIS_PREV, mine_block, validate_chain


def make_chain(n=3):
    chain, prev = [], GENESIS_PREV
    for i in range(n):
        b = mine_block(i, "2026-10-27T10:00:00", 3, f"[MINT] Tazo TZ-{i}", {"type": "MINT", "tazo_id": f"TZ-{i}", "owner": "x"}, prev)
        chain.append(b)
        prev = b["hash"]
    return chain


def test_valid_chain():
    assert validate_chain(make_chain())["valid"]


def test_difficulty_met():
    assert all(b["hash"].startswith("000") for b in make_chain())


def test_modified_block_detected_at_that_block():
    chain = make_chain()
    chain[1]["data"] = "otra cosa"
    r = validate_chain(chain)
    assert not r["valid"] and r["failed_index"] == 1


def test_recomputed_hash_breaks_next_link():
    chain = make_chain()
    chain[1] = mine_block(1, "2026-10-27T10:00:00", 3, "cambiado", chain[1]["payload"], chain[1]["prev_hash"])
    r = validate_chain(chain)
    assert not r["valid"] and r["failed_index"] == 2


def test_empty_chain_invalid():
    assert not validate_chain([])["valid"]
