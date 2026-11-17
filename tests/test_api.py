import json

import pytest
from fastapi.testclient import TestClient

from app.blockchain import validate_chain
from app.main import create_app


@pytest.fixture()
def ctx(tmp_path):
    path = tmp_path / "db.json"
    app = create_app(str(path))
    return TestClient(app), path


def auth(c, user, pw="demo123"):
    r = c.post("/api/login", json={"username": user, "password": pw})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_chain_valid_after_seed(ctx):
    c, _ = ctx
    assert c.get("/api/chain/validate").json()["valid"] is True


def test_visitor_sees_market_but_cannot_buy(ctx):
    c, _ = ctx
    assert len(c.get("/api/market").json()["items"]) > 5
    assert c.post("/api/tazos/TZ-010/buy").status_code == 401


def test_buy_primary_updates_balance_and_history(ctx):
    c, _ = ctx
    h = auth(c, "marta")
    before = c.get("/api/my/collection", headers=h).json()["balance"]
    r = c.post("/api/tazos/TZ-010/buy", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["balance"] == before - 12
    hist = c.get("/api/tazos/TZ-010/history").json()
    assert [e["type"] for e in hist["events"]] == ["MINT", "TRANSFER"]
    assert hist["tazo"]["previous_owner"] == "mercado"


def test_resale_shows_previous_owner(ctx):
    c, _ = ctx
    items = {i["id"]: i for i in c.get("/api/market").json()["items"]}
    assert items["TZ-009"]["sale_kind"] == "reventa"
    assert items["TZ-009"]["owner"] == "ana"
    h = auth(c, "pablo")
    assert c.post("/api/tazos/TZ-009/buy", headers=h).status_code == 200
    t = c.get("/api/tazos/TZ-009/history").json()["tazo"]
    assert t["previous_owner"] == "ana" and t["owner"] == "pablo"


def test_insufficient_balance_and_own_tazo(ctx):
    c, _ = ctx
    h = auth(c, "marta")
    c.post("/api/tazos/TZ-004/buy", headers=h)           # 150
    for t in ("TZ-006", "TZ-007", "TZ-017"):             # 75 + 90 + 85
        assert c.post(f"/api/tazos/{t}/buy", headers=h).status_code == 200
    r = c.post("/api/tazos/TZ-014/buy", headers=h)       # 70, ya no alcanza
    assert r.status_code == 402 and r.json()["code"] == "saldo_insuficiente"
    assert c.post("/api/tazos/TZ-004/buy", headers=h).json()["code"] == "es_tuyo"


def test_double_spend_second_buyer_rejected(ctx):
    c, _ = ctx
    assert c.post("/api/tazos/TZ-010/buy", headers=auth(c, "ana")).status_code == 200
    r = c.post("/api/tazos/TZ-010/buy", headers=auth(c, "luis"))
    assert r.status_code == 409


def test_only_owner_can_list_and_roles_enforced(ctx):
    c, _ = ctx
    assert c.post("/api/tazos/TZ-001/listing", json={"price": 5}, headers=auth(c, "pablo")).json()["code"] == "no_eres_dueno"
    assert c.get("/api/admin/analytics", headers=auth(c, "ana")).status_code == 403
    assert c.get("/api/admin/analytics").status_code == 401
    adm = auth(c, "admin", "admin123")
    assert c.post("/api/tazos/TZ-010/buy", headers=adm).status_code == 403


def test_analytics_detects_resellers(ctx):
    c, _ = ctx
    a = c.get("/api/admin/analytics", headers=auth(c, "admin", "admin123")).json()
    names = {r["username"]: r for r in a["resellers"]}
    assert {"ana", "luis", "marta"} <= set(names)
    assert names["ana"]["ganancia"] == 175 - 120
    assert names["luis"]["ganancia"] == 62 - 45
    assert names["marta"]["ganancia"] == 70 - 62
    assert a["kpis"]["reventas"] == 3


def test_tamper_cancels_operation_but_app_keeps_running(ctx):
    c, path = ctx
    adm = auth(c, "admin", "admin123")
    before = path.read_text()
    assert c.post("/api/admin/demo/tamper", json={"index": 5, "text": "hackeado"}, headers=adm).status_code == 200
    v = c.get("/api/chain/validate").json()
    assert v["valid"] is False and v["failed_index"] == 5
    snapshot = json.loads(path.read_text())
    r = c.post("/api/tazos/TZ-010/buy", headers=auth(c, "ana"))
    assert r.status_code == 409 and r.json()["code"] == "cadena_alterada"
    assert json.loads(path.read_text())["chain"] == snapshot["chain"]
    assert c.get("/api/market").status_code == 200          # la app no se detuvo
    assert c.post("/api/admin/demo/restore", headers=adm).status_code == 200
    assert c.get("/api/chain/validate").json()["valid"] is True
    assert c.post("/api/tazos/TZ-010/buy", headers=auth(c, "ana")).status_code == 200


def test_manual_json_edit_of_owner_is_detected(ctx):
    c, path = ctx
    db = json.loads(path.read_text())
    db["tazos"]["TZ-010"]["owner"] = "pablo"
    path.write_text(json.dumps(db))
    assert c.get("/api/chain/validate").json()["valid"] is False
    assert c.post("/api/tazos/TZ-011/buy", headers=auth(c, "ana")).status_code == 409


def test_admin_mint_and_burn(ctx):
    c, _ = ctx
    adm = auth(c, "admin", "admin123")
    r = c.post("/api/admin/tazos", json={"name": "Nuevo", "series": "Prueba", "rarity": "raro", "price": 30}, headers=adm)
    assert r.status_code == 201
    tid = r.json()["id"]
    assert c.delete(f"/api/admin/tazos/{tid}", headers=adm).status_code == 200
    assert tid not in {i["id"] for i in c.get("/api/market").json()["items"]}
    assert c.get("/api/chain/validate").json()["valid"] is True


def test_register_and_cancel_listing(ctx):
    c, _ = ctx
    r = c.post("/api/register", json={"username": "nuevo", "password": "secreto1", "name": "Nuevo"})
    assert r.status_code == 201
    assert c.post("/api/register", json={"username": "nuevo", "password": "secreto1", "name": "X"}).status_code == 409
    h = auth(c, "ana")
    assert c.delete("/api/tazos/TZ-009/listing", headers=h).status_code == 200
    assert "TZ-009" not in {i["id"] for i in c.get("/api/market").json()["items"]}


PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_admin_can_set_and_remove_image(ctx):
    c, path = ctx
    adm = auth(c, "admin", "admin123")
    r = c.post("/api/admin/tazos/TZ-001/image", json={"data": PNG}, headers=adm)
    assert r.status_code == 200 and r.json()["image"].startswith("/images/TZ-001.png")
    assert (path.parent / "images" / "TZ-001.png").exists()
    assert c.get(r.json()["image"]).status_code == 200
    assert c.get("/api/tazos/TZ-001/history").json()["tazo"]["image"]
    assert c.get("/api/chain/validate").json()["valid"] is True      # la imagen no toca la cadena
    assert c.delete("/api/admin/tazos/TZ-001/image", headers=adm).json()["image"] is None


def test_image_upload_rules(ctx):
    c, _ = ctx
    assert c.post("/api/admin/tazos/TZ-001/image", json={"data": PNG}, headers=auth(c, "ana")).status_code == 403
    adm = auth(c, "admin", "admin123")
    assert c.post("/api/admin/tazos/TZ-001/image", json={"data": "data:image/svg+xml;base64,AAAA"}, headers=adm).status_code == 422
    assert c.post("/api/admin/tazos/TZ-001/image", json={"data": "data:image/png;base64,AAAA"}, headers=adm).status_code == 422
    assert c.post("/api/admin/tazos/TZ-999/image", json={"data": PNG}, headers=adm).status_code == 404


def test_mining_lab_is_a_sandbox(ctx):
    c, path = ctx
    before = path.read_text()
    r = c.post("/api/mine", json={"difficulty": 2, "data": "mi prueba"})
    assert r.status_code == 200
    d = r.json()
    assert d["block"]["hash"].startswith("00") and d["verified"] and d["saved"] is False
    assert d["block"]["nonce"] + 1 == d["attempts"] and d["seconds"] >= 0
    assert d["block"]["payload"] == {"type": "PRACTICA", "nota": "mi prueba"}
    assert path.read_text() == before                       # no toca la cadena real
    assert c.post("/api/mine", json={"difficulty": 7}).status_code == 422
    assert c.post("/api/mine", json={"difficulty": 0}).status_code == 422


def test_remine_existing_block_without_saving(ctx):
    c, path = ctx
    before = path.read_text()
    chain = c.get("/api/chain").json()["blocks"]
    b = chain[3]
    same = c.post("/api/mine", json={"difficulty": b["difficulty"], "block_index": 3}).json()
    assert same["block"]["hash"] == b["hash"] and same["block"]["nonce"] == b["nonce"]   # mismo resultado
    assert same["changed"] is False and same["original"]["hash"] == b["hash"]
    other = c.post("/api/mine", json={"difficulty": 2, "block_index": 3}).json()
    assert other["changed"] is True and other["block"]["hash"] != b["hash"]
    assert other["next_block"]["prev_hash"] == b["hash"]                                   # el siguiente se rompería
    edited = c.post("/api/mine", json={"difficulty": 2, "block_index": 3, "data": "otro texto"}).json()
    assert edited["block"]["data"] == "otro texto" and edited["block"]["payload"] == b["payload"]
    assert c.post("/api/mine", json={"difficulty": 2, "block_index": 999}).status_code == 404
    assert path.read_text() == before and c.get("/api/chain/validate").json()["valid"] is True
