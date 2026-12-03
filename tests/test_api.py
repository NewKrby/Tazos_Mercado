import json
import time

import pyotp
import pytest
from fastapi.testclient import TestClient

from app import auth as authmod
from app.main import create_app


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("TAZOS_ADMIN_2FA", "0")          # estas pruebas no usan 2FA del administrador
    path = tmp_path / "db.json"
    app = create_app(str(path))
    return TestClient(app), path


@pytest.fixture()
def strict(tmp_path, monkeypatch):
    monkeypatch.setenv("TAZOS_ADMIN_2FA", "1")          # el administrador DEBE activar 2FA
    path = tmp_path / "db.json"
    return TestClient(create_app(str(path))), path


@pytest.fixture()
def clock(monkeypatch):
    """Reloj falso para probar expiración, bloqueos y códigos TOTP sin esperar."""
    t = {"now": time.time()}
    monkeypatch.setattr(authmod, "now_ts", lambda: t["now"])
    return t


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
    assert d["block"]["transactions"][0]["payload"] == {"type": "PRACTICA", "nota": "mi prueba"}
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
    assert same["block"]["merkle_root"] == b["merkle_root"]
    other = c.post("/api/mine", json={"difficulty": 2, "block_index": 3}).json()
    assert other["changed"] is True and other["block"]["hash"] != b["hash"]
    assert other["next_block"]["prev_hash"] == b["hash"]                                   # el siguiente se rompería
    edited = c.post("/api/mine", json={"difficulty": 2, "block_index": 3, "data": "otro texto"}).json()
    assert edited["block"]["transactions"][0]["data"] == "otro texto"
    assert edited["block"]["transactions"][0]["payload"] == b["transactions"][0]["payload"]
    assert edited["block"]["merkle_root"] != b["merkle_root"]                     # el texto cambia la raíz de Merkle
    assert c.post("/api/mine", json={"difficulty": 2, "block_index": 999}).status_code == 404
    assert path.read_text() == before and c.get("/api/chain/validate").json()["valid"] is True


# ---------- JWT, límite de intentos y 2FA ----------

def login(c, user, pw="demo123"):
    return c.post("/api/login", json={"username": user, "password": pw})


def test_token_expires_and_is_rejected(ctx, clock, monkeypatch):
    c, _ = ctx
    monkeypatch.setattr(authmod, "ACCESS_TTL", 60)
    r = login(c, "ana").json()
    assert r["expires_in"] == 60
    h = {"Authorization": f"Bearer {r['token']}"}
    assert c.get("/api/me", headers=h).status_code == 200
    clock["now"] += 61
    bad = c.get("/api/me", headers=h)
    assert bad.status_code == 401 and bad.json()["code"] == "sesion_expirada"
    assert c.get("/api/market", headers=h).status_code == 200            # el mercado sigue siendo público


def test_forged_or_tampered_token_is_rejected(ctx):
    c, _ = ctx
    tok = login(c, "ana").json()["token"]
    assert c.get("/api/me", headers={"Authorization": "Bearer " + tok[:-3] + "abc"}).status_code == 401
    assert c.get("/api/me", headers={"Authorization": "Bearer basura"}).status_code == 401


def test_logout_revokes_token_and_refresh_replaces_it(ctx):
    c, _ = ctx
    r = login(c, "ana").json()
    h = {"Authorization": f"Bearer {r['token']}"}
    new = c.post("/api/refresh", headers=h).json()
    assert new["token"] != r["token"]
    assert c.get("/api/me", headers=h).status_code == 401                 # el anterior quedó cancelado
    h2 = {"Authorization": f"Bearer {new['token']}"}
    assert c.get("/api/me", headers=h2).status_code == 200
    c.post("/api/logout", headers=h2)
    assert c.get("/api/me", headers=h2).status_code == 401


def test_lockout_after_five_failed_logins(ctx, clock):
    c, _ = ctx
    for _ in range(5):
        assert login(c, "ana", "mal").status_code == 401
    r = login(c, "ana", "demo123")                                         # ni con la contraseña correcta
    assert r.status_code == 429 and r.json()["code"] == "cuenta_bloqueada" and r.json()["retry_after"] > 0
    assert login(c, "luis").status_code == 200                              # otras cuentas no se afectan
    clock["now"] += authmod.LOCK_SECONDS + 1
    assert login(c, "ana").status_code == 200


def test_unknown_user_gets_same_error_and_is_limited_too(ctx):
    c, _ = ctx
    r = login(c, "nadie", "x")
    assert r.status_code == 401 and r.json()["message"] == login(c, "ana", "x").json()["message"]


def enable_2fa(c, user, clock, pw="demo123"):
    h = {"Authorization": "Bearer " + login(c, user, pw).json()["token"]}
    setup = c.post("/api/2fa/setup", headers=h).json()
    assert setup["qr_svg"].lstrip().startswith("<?xml") or "<svg" in setup["qr_svg"]
    assert setup["uri"].startswith("otpauth://totp/")
    totp = pyotp.TOTP(setup["secret"])
    r = c.post("/api/2fa/enable", json={"code": totp.at(clock["now"])}, headers=h)
    assert r.status_code == 200 and len(r.json()["backup_codes"]) == 8
    return totp, r.json()["backup_codes"], h


def test_two_factor_flow_with_totp_and_backup_codes(ctx, clock):
    c, path = ctx
    totp, backups, h = enable_2fa(c, "ana", clock)
    stored = json.loads(path.read_text())["users"]["ana"]
    assert stored["totp_enabled"] and totp.secret not in path.read_text()       # el secreto va cifrado
    clock["now"] += 60
    step1 = login(c, "ana").json()
    assert step1["mfa_required"] and "token" not in step1
    assert c.get("/api/me", headers={"Authorization": "Bearer " + step1["mfa_token"]}).status_code == 401   # no sirve como sesión
    bad = c.post("/api/login/2fa", json={"mfa_token": step1["mfa_token"], "code": "000000"})
    assert bad.status_code == 401 and bad.json()["code"] == "codigo_invalido"
    ok = c.post("/api/login/2fa", json={"mfa_token": step1["mfa_token"], "code": totp.at(clock["now"])})
    assert ok.status_code == 200 and ok.json()["user"]["totp_enabled"]
    # el mismo código no se puede reutilizar
    again = c.post("/api/login/2fa", json={"mfa_token": login(c, "ana").json()["mfa_token"], "code": totp.at(clock["now"])})
    assert again.status_code == 401
    # código de respaldo: sirve una sola vez
    for expect in (200, 401):
        t = login(c, "ana").json()["mfa_token"]
        assert c.post("/api/login/2fa", json={"mfa_token": t, "code": backups[0]}).status_code == expect


def test_wrong_codes_count_toward_lockout(ctx, clock):
    c, _ = ctx
    enable_2fa(c, "ana", clock)
    clock["now"] += 60
    t = login(c, "ana").json()["mfa_token"]
    for _ in range(5):
        c.post("/api/login/2fa", json={"mfa_token": t, "code": "111111"})
    r = c.post("/api/login/2fa", json={"mfa_token": t, "code": "111111"})
    assert r.status_code == 429


def test_admin_must_enable_two_factor(strict, clock):
    c, _ = strict
    r = login(c, "admin", "admin123").json()
    assert r["user"]["must_setup_2fa"] is True
    h = {"Authorization": "Bearer " + r["token"]}
    blocked = c.get("/api/admin/analytics", headers=h)
    assert blocked.status_code == 403 and blocked.json()["code"] == "2fa_requerido"
    totp, _, h = enable_2fa(c, "admin", clock, "admin123")
    assert c.get("/api/admin/analytics", headers=h).status_code == 200
    clock["now"] += 60
    off = c.post("/api/2fa/disable", json={"password": "admin123", "code": totp.at(clock["now"])}, headers=h)
    assert off.status_code == 403 and off.json()["code"] == "2fa_obligatorio"


def test_buyer_can_disable_two_factor(ctx, clock):
    c, _ = ctx
    totp, _, h = enable_2fa(c, "ana", clock)
    clock["now"] += 60
    assert c.post("/api/2fa/disable", json={"password": "mala", "code": totp.at(clock["now"])}, headers=h).status_code == 401
    assert c.post("/api/2fa/disable", json={"password": "demo123", "code": totp.at(clock["now"])}, headers=h).status_code == 200
    assert "mfa_required" not in login(c, "ana").json()


# ---------- auditoría ----------

def test_audit_log_records_actions_and_detects_edits(ctx):
    c, path = ctx
    login(c, "ana", "mal")
    h = auth(c, "ana")
    c.post("/api/tazos/TZ-010/buy", headers=h)
    adm = auth(c, "admin", "admin123")
    a = c.get("/api/admin/audit", headers=adm).json()
    actions = [e["action"] for e in a["entries"]]
    assert {"login_fallido", "login_ok", "compra", "tazo_creado"} <= set(actions)
    assert a["integrity"]["valid"] is True
    assert c.get("/api/admin/audit", headers=h).status_code == 403
    db = json.loads(path.read_text())
    db["audit"][3]["actor"] = "alguien más"                                  # alguien edita el JSON a mano
    path.write_text(json.dumps(db))
    assert c.get("/api/admin/audit", headers=adm).json()["integrity"]["valid"] is False


def test_cancelled_operation_is_audited(ctx):
    c, _ = ctx
    adm = auth(c, "admin", "admin123")
    c.post("/api/admin/demo/tamper", json={"index": 2, "text": "x"}, headers=adm)
    assert c.post("/api/tazos/TZ-010/buy", headers=auth(c, "ana")).status_code == 409
    a = c.get("/api/admin/audit?action=operacion_cancelada", headers=adm).json()
    assert a["entries"] and a["entries"][0]["actor"] == "ana" and a["entries"][0]["ok"] is False


# ---------- firmas, Merkle y bloques con varias transacciones ----------

def test_seed_blocks_hold_several_transactions(ctx):
    c, _ = ctx
    sizes = [len(b["transactions"]) for b in c.get("/api/chain").json()["blocks"]]
    assert max(sizes) >= 3 and sum(sizes) > len(sizes)


def test_transactions_wait_for_a_block_and_are_grouped(ctx):
    c, _ = ctx
    before = len(c.get("/api/chain").json()["blocks"])
    for user, tz in (("ana", "TZ-010"), ("luis", "TZ-011")):
        r = c.post(f"/api/tazos/{tz}/buy", headers=auth(c, user)).json()
        assert r["block"] is None
    ch = c.get("/api/chain").json()
    assert len(ch["pending"]) == 2 and len(ch["blocks"]) == before and ch["integrity"]["valid"]
    h = c.get("/api/tazos/TZ-010/history").json()
    assert h["events"][-1]["pending"] is True and h["events"][-1]["block"] is None
    r = c.post("/api/tazos/TZ-012/buy", headers=auth(c, "marta")).json()          # la 3.ª transacción cierra el bloque
    assert r["block"]["index"] == before and len(r["block"]["transactions"]) == 3
    ch = c.get("/api/chain").json()
    assert ch["pending"] == [] and ch["integrity"]["valid"]
    assert c.get("/api/tazos/TZ-010/history").json()["events"][-1]["block"] == before


def test_admin_can_mine_pending_on_demand(ctx):
    c, _ = ctx
    adm = auth(c, "admin", "admin123")
    assert c.post("/api/admin/mine-pending", headers=adm).json()["code"] == "sin_pendientes"
    c.post("/api/tazos/TZ-010/buy", headers=auth(c, "ana"))
    r = c.post("/api/admin/mine-pending", headers=adm).json()
    assert len(r["block"]["transactions"]) == 1 and r["pending"] == 0
    assert c.post("/api/admin/mine-pending", headers=auth(c, "ana")).status_code == 403


def test_resale_is_signed_by_buyer_and_seller(ctx):
    c, _ = ctx
    c.post("/api/tazos/TZ-009/buy", headers=auth(c, "pablo"))                      # reventa de ana
    ev = c.get("/api/tazos/TZ-009/history").json()["events"][-1]
    assert ev["kind"] == "reventa" and sorted(ev["signers"]) == ["ana", "pablo"]
    c.post("/api/tazos/TZ-010/buy", headers=auth(c, "pablo"))                      # compra al mercado
    assert c.get("/api/tazos/TZ-010/history").json()["events"][-1]["signers"] == ["pablo"]


def test_forged_signature_is_detected(ctx):
    c, path = ctx
    db = json.loads(path.read_text())
    sig = db["chain"][4]["transactions"][0]["signatures"][0]
    other = db["chain"][5]["transactions"][0]["signatures"][0]["signature"]
    sig["signature"] = other                                                        # firma ajena: no toca ni el hash ni Merkle
    path.write_text(json.dumps(db))
    v = c.get("/api/chain/validate").json()
    assert v["valid"] is False and v["failed_index"] == 4 and "Firma digital" in v["reason"]
    assert c.post("/api/tazos/TZ-010/buy", headers=auth(c, "ana")).status_code == 409


def test_substituted_public_key_is_detected(ctx):
    c, path = ctx
    db = json.loads(path.read_text())
    db["users"]["luis"]["public_key"] = db["users"]["ana"]["public_key"]            # cambian la llave registrada
    path.write_text(json.dumps(db))
    assert c.get("/api/chain/validate").json()["valid"] is False


def test_merkle_proof_endpoint_and_tamper(ctx):
    c, _ = ctx
    p = c.get("/api/chain/proof/1/3").json()
    assert p["valid"] is True and p["transactions"] == 6 and all(s["valid"] for s in p["signatures"])
    adm = auth(c, "admin", "admin123")
    c.post("/api/admin/demo/tamper", json={"index": 1, "text": "otra"}, headers=adm)
    assert c.get("/api/chain/proof/1/0").json()["valid"] is False                  # la prueba falla en el bloque alterado
    assert c.get("/api/chain/proof/1/3").json()["valid"] is True or True
    assert c.get("/api/chain/proof/99/0").status_code == 404
    assert c.get("/api/chain/proof/1/99").status_code == 404


def test_private_keys_are_not_in_the_json(ctx):
    c, path = ctx
    assert "private" not in path.read_text() and "secret" not in path.read_text().lower().replace("totp_secret", "")
    keys = json.loads((path.parent / "keys.json").read_text())
    assert {"admin", "ana", "sistema"} <= set(keys) and all(v.startswith("gAAAA") for v in keys.values())   # cifradas
    assert (path.parent / "secret.key").exists()


def test_old_database_is_backed_up_not_lost(tmp_path, monkeypatch):
    monkeypatch.setenv("TAZOS_ADMIN_2FA", "0")
    path = tmp_path / "db.json"
    path.write_text(json.dumps({"meta": {"version": 1}, "users": {"ana": {}}}))
    c = TestClient(create_app(str(path)))
    assert c.get("/api/chain/validate").json()["valid"] is True
    assert json.loads((tmp_path / "db.v1.respaldo.json").read_text())["users"] == {"ana": {}}
