"""Datos de ejemplo: usuarios, tazos y un pequeño historial de compras y reventas."""
from __future__ import annotations

from . import services as S
from .store import Store, empty_db

TAZOS = [
    ("Raichu", "Gamuza", "legendario", 120, "#2f9e7a"),
    ("Homero Simpson", "Metalico", "raro", 45, "#d9774a"),
    ("Bob Esponja", "Metalico", "épico", 80, "#3b82f6"),
    ("Pichu", "Gamuza", "legendario", 150, "#6d5bd0"),
    ("Bart", "Plastico", "común", 40, "#e0525e"),
    ("Mew", "Metalico", "épico", 75, "#14b8a6"),
    ("Lisa Simpson", "Gamuza", "épico", 90, "#d9a441"),
    ("Squirtle", "Plastico", "raro", 50, "#ec4899"),
    ("Patricio", "Plastico", "común", 15, "#c2703d"),
    ("Gary", "Plastico", "común", 12, "#f08a8a"),
    ("Mallikarp", "Plastico", "común", 10, "#8ab4f8"),
    ("Ditto", "Plastico", "común", 14, "#5fa86a"),
    ("Mewtwo", "Gamuza", "raro", 38, "#cfb15a"),
    ("Farret", "Metalico", "épico", 70, "#e8833a"),
    ("Bulbasaur", "Plastico", "raro", 42, "#8c9aa6"),
    ("Bart Simpson", "Plastico", "común", 11, "#a78bfa"),
    ("Snorlax", "Gamuza", "épico", 85, "#4d8f5b"),
    ("Patricio", "Metalico", "común", 13, "#7dd3fc"),
]

USERS = [
    ("admin", "admin123", "Admin", "admin", 0),
    ("ana", "demo123", "Ana", "comprador", 500),
    ("luis", "demo123", "Luis", "comprador", 500),
    ("marta", "demo123", "Marta", "comprador", 500),
    ("pablo", "demo123", "Pablo", "comprador", 500),
]


def seed(store: Store, difficulty: int = 4) -> None:
    store.keys.reset()
    db = empty_db()
    db["meta"]["difficulty"] = difficulty
    for u in USERS:
        S.create_user(db, store, *u[:4], balance=u[4])
    S.genesis(db, store)
    for t in TAZOS:
        S.mint(db, store, *t, auto=False)
    S.mine_all(db, per_block=6)          # las 18 acuñaciones entran en bloques de 6 transacciones
    with store.transaction() as live:
        live.clear()
        live.update(db)

    # compras y reventas de ejemplo (cada 3 transacciones se mina un bloque)
    S.buy(store, "ana", "TZ-001")
    S.buy(store, "ana", "TZ-009")
    S.buy(store, "luis", "TZ-002")
    S.buy(store, "luis", "TZ-005")
    S.buy(store, "marta", "TZ-008")
    S.buy(store, "pablo", "TZ-003")
    S.create_listing(store, "ana", "TZ-001", 175)
    S.buy(store, "luis", "TZ-001")
    S.create_listing(store, "luis", "TZ-002", 62)
    S.buy(store, "marta", "TZ-002")
    S.create_listing(store, "marta", "TZ-002", 70)
    S.buy(store, "pablo", "TZ-002")
    S.create_listing(store, "ana", "TZ-009", 22)
    S.create_listing(store, "luis", "TZ-005", 36)   # reventa con pérdida
    S.create_listing(store, "pablo", "TZ-003", 99)
    with store.transaction() as live:               # lo que quedó pendiente se agrupa en un último bloque
        S.mine_all(live)
