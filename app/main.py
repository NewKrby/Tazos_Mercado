"""API del mercado de tazos (FastAPI). La interfaz web vive en /web/."""
from __future__ import annotations

import base64
import binascii
import copy
import os
import re
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import audit
from . import services as S
from .blockchain import GENESIS_PREV, compute_hash, make_tx, mine_with_stats, tx_id
from .errors import DomainError
from .seed import seed
from .store import DB_VERSION, Store

ROOT = Path(__file__).resolve().parent.parent


# ----- modelos -----
class Login(BaseModel):
    username: str
    password: str

class Register(BaseModel):
    username: str = Field(min_length=3, max_length=20, pattern=r"^[a-zA-Z0-9_]+$")
    password: str = Field(min_length=6, max_length=64)
    name: str = Field(min_length=1, max_length=40)

class Price(BaseModel):
    price: float

class NewTazo(BaseModel):
    name: str = Field(min_length=2, max_length=40)
    series: str = Field(min_length=2, max_length=30)
    rarity: str = Field(pattern="^(común|raro|épico|legendario)$")
    price: float = Field(gt=0, le=100000)
    color: str = Field(default="#6d5bd0", pattern=r"^#[0-9a-fA-F]{6}$")

class ImageUpload(BaseModel):
    data: str


class MineRequest(BaseModel):
    difficulty: int = Field(ge=1, le=6)
    data: str | None = Field(default=None, min_length=1, max_length=200)
    block_index: int | None = Field(default=None, ge=0)     # si viene, se vuelve a minar ese bloque


class Code(BaseModel):
    code: str = Field(min_length=1, max_length=20)


class Mfa(BaseModel):
    mfa_token: str
    code: str = Field(min_length=1, max_length=20)


class Disable2FA(BaseModel):
    password: str
    code: str = Field(min_length=1, max_length=20)


class Tamper(BaseModel):
    index: int
    text: str = "[TRANSFER] Tazo TZ-001 TRANSFERIDO DE: Ana A: Alguien más"



def compatible(store: Store) -> bool:
    try:
        db = store.read()
        return db["meta"].get("version") == DB_VERSION and store.keys.exists()
    except (KeyError, DomainError):
        return False


def create_app(db_path: str | None = None) -> FastAPI:
    store = Store(db_path or os.environ.get("TAZOS_DB", ROOT / "data" / "db.json"))
    if store.exists() and not compatible(store):
        # Un db.json de una versión anterior (sin firmas ni transacciones) no se puede usar: se respalda.
        backup = store.path.with_name("db.v1.respaldo.json")
        n = 1
        while backup.exists():
            n += 1
            backup = store.path.with_name(f"db.v1.respaldo{n}.json")
        store.path.rename(backup)
    if not store.exists():
        seed(store)

    app = FastAPI(title="Mercado de tazos", version="2.0")
    app.state.store = store

    # Imágenes: data/images/TZ-001.png (o .jpg/.webp/.gif). Puedes copiar archivos ahí a mano
    # o subirlas desde el panel del administrador. No forman parte de la cadena de bloques.
    images_dir = store.path.parent / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    exts = ("png", "jpg", "jpeg", "webp", "gif")

    def image_url(tid: str) -> str | None:
        for ext in exts:
            p = images_dir / f"{tid}.{ext}"
            if p.exists():
                return f"/images/{tid}.{ext}?v={int(p.stat().st_mtime)}"
        return None

    def clear_images(tid: str) -> None:
        for ext in exts:
            (images_dir / f"{tid}.{ext}").unlink(missing_ok=True)

    S.set_image_lookup(image_url)

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError):
        return JSONResponse(status_code=exc.status, content=exc.body())

    # ----- sesión y permisos -----
    @app.middleware("http")
    async def remember_ip(request: Request, call_next):
        audit.ip_var.set(request.client.host if request.client else None)
        return await call_next(request)

    def bearer(authorization: str | None) -> str | None:
        return authorization.removeprefix("Bearer ").strip() if authorization else None

    def current(authorization: str | None = Header(default=None)) -> dict | None:
        """Usuario de la sesión (o None para visitantes y tokens vencidos: el mercado es público)."""
        try:
            return S.authenticate(store, bearer(authorization))
        except DomainError:
            return None

    def need_user(authorization: str | None = Header(default=None)) -> dict:
        return S.authenticate(store, bearer(authorization))       # 401 sin_sesion o sesion_expirada

    def need_buyer(u=Depends(need_user)) -> dict:
        if u["role"] != "comprador":
            raise DomainError(403, "solo_compradores", "Esta acción es solo para cuentas de comprador.")
        return u

    def need_admin(u=Depends(need_user)) -> dict:
        if u["role"] != "admin":
            raise DomainError(403, "solo_admin", "Esta sección es solo para el administrador.")
        if S.must_setup_2fa(store, u):
            raise DomainError(403, "2fa_requerido", "Activa la verificación en dos pasos para usar el panel del administrador.")
        return u

    def cancelled(actor: str, action: str, fn):
        """Ejecuta `fn`; si la cadena está alterada deja constancia de la operación cancelada en la auditoría."""
        try:
            return fn()
        except DomainError as exc:
            if exc.code == "cadena_alterada":
                with store.transaction() as db:
                    audit.record(db, actor, "operacion_cancelada", f"{action}: bloque #{exc.extra.get('failed_index')}", ok=False)
            raise

    # ----- cuentas -----
    @app.post("/api/login")
    def login(body: Login):
        return S.login(store, body.username, body.password)

    @app.post("/api/login/2fa")
    def login_2fa(body: Mfa):
        return S.login_2fa(store, body.mfa_token, body.code)

    @app.post("/api/register", status_code=201)
    def register(body: Register):
        return S.register(store, body.username, body.password, body.name)

    @app.get("/api/me")
    def me(u=Depends(need_user)):
        return S.public_user(store, u)

    @app.post("/api/refresh")
    def refresh(authorization: str | None = Header(default=None)):
        return S.refresh(store, bearer(authorization))

    @app.post("/api/logout")
    def logout(authorization: str | None = Header(default=None)):
        S.logout(store, bearer(authorization))
        return {"ok": True}

    # ----- verificación en dos pasos -----
    @app.post("/api/2fa/setup")
    def setup_2fa(u=Depends(need_user)):
        return S.setup_2fa(store, u["username"])

    @app.post("/api/2fa/enable")
    def enable_2fa(body: Code, u=Depends(need_user)):
        return S.enable_2fa(store, u["username"], body.code)

    @app.post("/api/2fa/disable")
    def disable_2fa(body: Disable2FA, u=Depends(need_user)):
        return S.disable_2fa(store, u["username"], body.password, body.code)

    # ----- mercado (visitantes pueden ver) -----
    @app.get("/api/market")
    def market(q: str = "", rarity: str = "", kind: str = "", sort: str = "reciente", u=Depends(current)):
        db = store.read()
        return {"items": S.list_market(db, u["username"] if u else None, q, rarity, kind, sort)}

    @app.get("/api/tazos/{tid}/history")
    def tazo_history(tid: str):
        return S.history(store.read(), tid)

    @app.post("/api/tazos/{tid}/buy")
    def buy(tid: str, u=Depends(need_buyer)):
        return cancelled(u["username"], f"comprar {tid}", lambda: S.buy(store, u["username"], tid))

    @app.post("/api/tazos/{tid}/listing")
    def list_for_sale(tid: str, body: Price, u=Depends(need_buyer)):
        return cancelled(u["username"], f"publicar {tid}", lambda: S.create_listing(store, u["username"], tid, body.price))

    @app.delete("/api/tazos/{tid}/listing")
    def cancel(tid: str, u=Depends(need_user)):
        return S.cancel_listing(store, u["username"], tid)

    @app.get("/api/my/collection")
    def my_collection(u=Depends(need_buyer)):
        db = store.read()
        return {"items": S.my_collection(db, u["username"]), "balance": db["users"][u["username"]]["balance"],
                "activity": S.my_activity(db, u["username"])}

    # ----- administrador -----
    @app.get("/api/admin/analytics")
    def analytics(_=Depends(need_admin)):
        return S.analytics(store.read())

    @app.get("/api/admin/inventory")
    def inventory(_=Depends(need_admin)):
        return {"items": S.admin_inventory(store.read())}

    @app.get("/api/admin/audit")
    def audit_log(limit: int = 200, action: str = "", _=Depends(need_admin)):
        return S.audit_log(store.read(), min(max(limit, 1), 1000), action)

    @app.post("/api/admin/mine-pending")
    def mine_pending(u=Depends(need_admin)):
        return cancelled(u["username"], "minar pendientes", lambda: S.mine_now(store, u["username"]))

    @app.post("/api/admin/tazos", status_code=201)
    def new_tazo(body: NewTazo, u=Depends(need_admin)):
        def run():
            with store.transaction() as db:
                S.ensure_integrity(db)
                return S.mint(db, store, body.name, body.series, body.rarity, body.price, body.color, by=u["username"])
        return cancelled(u["username"], "crear tazo", run)

    @app.delete("/api/admin/tazos/{tid}")
    def retire(tid: str, u=Depends(need_admin)):
        return cancelled(u["username"], f"retirar {tid}", lambda: S.burn(store, tid, u["username"]))

    @app.post("/api/admin/tazos/{tid}/image")
    def set_image(tid: str, body: ImageUpload, u=Depends(need_admin)):
        if tid not in store.read()["tazos"]:
            raise DomainError(404, "no_existe", "Ese tazo no existe.")
        m = re.match(r"^data:image/(png|jpeg|webp|gif);base64,(.+)$", body.data, re.S)
        if not m:
            raise DomainError(422, "imagen_invalida", "Usa una imagen PNG, JPG, WEBP o GIF.")
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except (binascii.Error, ValueError):
            raise DomainError(422, "imagen_invalida", "La imagen está dañada o incompleta.")
        if len(raw) > 2_000_000:
            raise DomainError(413, "imagen_grande", "La imagen pesa más de 2 MB. Usa una más pequeña.")
        kind = m.group(1)
        magic = {"png": raw[:4] == b"\x89PNG", "jpeg": raw[:2] == b"\xff\xd8",
                 "webp": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP", "gif": raw[:4] == b"GIF8"}[kind]
        if not magic:
            raise DomainError(422, "imagen_invalida", "El archivo no es una imagen válida.")
        clear_images(tid)
        (images_dir / f"{tid}.{'jpg' if kind == 'jpeg' else kind}").write_bytes(raw)
        with store.transaction() as db:
            audit.record(db, u["username"], "imagen_actualizada", tid)
        return {"image": image_url(tid)}

    @app.delete("/api/admin/tazos/{tid}/image")
    def remove_image(tid: str, u=Depends(need_admin)):
        clear_images(tid)
        with store.transaction() as db:
            audit.record(db, u["username"], "imagen_quitada", tid)
        return {"image": None}

    @app.post("/api/admin/demo/tamper")
    def tamper(body: Tamper, _=Depends(need_admin)):
        return S.tamper(store, body.index, body.text)

    @app.post("/api/admin/demo/restore")
    def restore(_=Depends(need_admin)):
        return S.restore(store)

    # ----- laboratorio de minado (práctica: no se guarda en la cadena) -----
    mining_lock = threading.Lock()

    @app.post("/api/mine")
    def mine(body: MineRequest):
        if not mining_lock.acquire(blocking=False):
            raise DomainError(409, "minando", "Ya hay un minado en curso. Espera a que termine.")
        try:
            chain = store.read()["chain"]
            original = next_prev = None
            if body.block_index is None:
                index = len(chain)
                prev = chain[-1]["hash"] if chain else GENESIS_PREV
                text = body.data or "[PRACTICA] Bloque de prueba de minado"
                txs = [make_tx(S.now(), text, {"type": "PRACTICA", "nota": text})]
                timestamp = S.now()
            else:
                if body.block_index >= len(chain):
                    raise DomainError(404, "bloque_no_existe", "Ese bloque no existe.")
                src = chain[body.block_index]
                index, prev, timestamp = src["index"], src["prev_hash"], src["timestamp"]
                txs = copy.deepcopy(src["transactions"])
                if body.data and body.data != txs[0]["data"]:        # cambiar el texto cambia la transacción y su Merkle
                    txs[0]["data"] = body.data
                    txs[0]["id"] = tx_id(txs[0])
                original = {"hash": src["hash"], "nonce": src["nonce"], "difficulty": src["difficulty"],
                            "merkle_root": src["merkle_root"], "data": src["transactions"][0]["data"]}
                if body.block_index + 1 < len(chain):
                    next_prev = {"block": body.block_index + 1, "prev_hash": chain[body.block_index + 1]["prev_hash"]}
            try:
                block, st = mine_with_stats(index, timestamp, body.difficulty, txs, prev)
            except TimeoutError:
                raise DomainError(408, "tiempo_agotado",
                                  "El minado pasó de 60 segundos y se detuvo. Prueba con una dificultad menor.")
        finally:
            mining_lock.release()
        ok = compute_hash(block) == block["hash"] and block["hash"].startswith("0" * body.difficulty)
        return {"block": block, "attempts": st["attempts"], "seconds": st["seconds"],
                "hashes_per_second": st["attempts"] / st["seconds"] if st["seconds"] > 0 else None,
                "expected_attempts": 16 ** body.difficulty, "verified": ok, "saved": False,
                "original": original, "next_block": next_prev,
                "changed": original is not None and original["hash"] != block["hash"]}

    # ----- cadena -----
    @app.get("/api/chain")
    def chain():
        db = store.read()
        return {"integrity": S.integrity(db), "blocks": db["chain"], "pending": db["pending"],
                "difficulty": db["meta"]["difficulty"], "block_size": db["meta"]["block_size"]}

    @app.get("/api/chain/validate")
    def validate():
        return S.integrity(store.read())

    @app.get("/api/chain/proof/{block}/{position}")
    def proof(block: int, position: int):
        return S.proof_for(store.read(), block, position)

    @app.get("/")
    def home():
        return RedirectResponse("/web/")

    app.mount("/images", StaticFiles(directory=images_dir), name="images")
    app.mount("/web", StaticFiles(directory=ROOT / "static", html=True), name="web")
    return app


app = create_app()
