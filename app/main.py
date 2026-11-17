"""API del mercado de tazos (FastAPI). La interfaz web vive en /web/."""
from __future__ import annotations

import base64
import binascii
import os
import re
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import services as S
from .blockchain import GENESIS_PREV, check_integrity, compute_hash, mine_with_stats
from .errors import DomainError
from .seed import seed
from .store import Store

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


class Tamper(BaseModel):
    index: int
    text: str = "[TRANSFER] Tazo TZ-001 TRANSFERIDO DE: Ana A: Alguien más"



def create_app(db_path: str | None = None) -> FastAPI:
    store = Store(db_path or os.environ.get("TAZOS_DB", ROOT / "data" / "db.json"))
    if not store.exists():
        seed(store)

    app = FastAPI(title="Mercado de tazos", version="1.1")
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
    def current(authorization: str | None = Header(default=None)) -> dict | None:
        token = authorization.removeprefix("Bearer ").strip() if authorization else None
        return S.user_from_token(store, token)

    def need_user(u=Depends(current)) -> dict:
        if not u:
            raise DomainError(401, "sin_sesion", "Inicia sesión para continuar.")
        return u

    def need_buyer(u=Depends(need_user)) -> dict:
        if u["role"] != "comprador":
            raise DomainError(403, "solo_compradores", "Esta acción es solo para cuentas de comprador.")
        return u

    def need_admin(u=Depends(need_user)) -> dict:
        if u["role"] != "admin":
            raise DomainError(403, "solo_admin", "Esta sección es solo para el administrador.")
        return u

    # ----- cuentas -----
    @app.post("/api/login")
    def login(body: Login):
        return S.login(store, body.username, body.password)

    @app.post("/api/register", status_code=201)
    def register(body: Register):
        with store.transaction() as db:
            S.create_user(db, body.username, body.password, body.name, "comprador")
        return S.login(store, body.username, body.password)

    @app.get("/api/me")
    def me(u=Depends(need_user)):
        return S.public_user(u)

    @app.post("/api/logout")
    def logout(authorization: str | None = Header(default=None)):
        token = authorization.removeprefix("Bearer ").strip() if authorization else ""
        with store.transaction() as db:
            db["sessions"].pop(token, None)
        return {"ok": True}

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
        return S.buy(store, u["username"], tid)

    @app.post("/api/tazos/{tid}/listing")
    def list_for_sale(tid: str, body: Price, u=Depends(need_buyer)):
        return S.create_listing(store, u["username"], tid, body.price)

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

    @app.post("/api/admin/tazos", status_code=201)
    def new_tazo(body: NewTazo, u=Depends(need_admin)):
        with store.transaction() as db:
            S.ensure_integrity(db)
            return S.mint(db, body.name, body.series, body.rarity, body.price, body.color)

    @app.delete("/api/admin/tazos/{tid}")
    def retire(tid: str, u=Depends(need_admin)):
        return S.burn(store, tid, u["username"])

    @app.post("/api/admin/tazos/{tid}/image")
    def set_image(tid: str, body: ImageUpload, _=Depends(need_admin)):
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
        return {"image": image_url(tid)}

    @app.delete("/api/admin/tazos/{tid}/image")
    def remove_image(tid: str, _=Depends(need_admin)):
        clear_images(tid)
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
                data = body.data or "[PRACTICA] Bloque de prueba de minado"
                payload = {"type": "PRACTICA", "nota": data}
                timestamp = S.now()
            else:
                if body.block_index >= len(chain):
                    raise DomainError(404, "bloque_no_existe", "Ese bloque no existe.")
                src = chain[body.block_index]
                index, prev, timestamp, payload = src["index"], src["prev_hash"], src["timestamp"], src["payload"]
                data = body.data or src["data"]
                original = {"hash": src["hash"], "nonce": src["nonce"], "difficulty": src["difficulty"], "data": src["data"]}
                if body.block_index + 1 < len(chain):
                    next_prev = {"block": body.block_index + 1, "prev_hash": chain[body.block_index + 1]["prev_hash"]}
            try:
                block, st = mine_with_stats(index, timestamp, body.difficulty, data, payload, prev)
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
        res = check_integrity(db["chain"], db["tazos"])
        return {"integrity": res, "blocks": db["chain"], "difficulty": db["meta"]["difficulty"]}

    @app.get("/api/chain/validate")
    def validate():
        db = store.read()
        return check_integrity(db["chain"], db["tazos"])

    @app.get("/")
    def home():
        return RedirectResponse("/web/")

    app.mount("/images", StaticFiles(directory=images_dir), name="images")
    app.mount("/web", StaticFiles(directory=ROOT / "static", html=True), name="web")
    return app


app = create_app()
