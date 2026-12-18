"""Datos iniciales: catálogo real, umbrales, dos usuarios de prueba y (opcional) ventas de ejemplo.

    python -m app.seed            # catálogo + usuarios + config (idempotente)
    python -m app.seed --demo     # además, 90 días de ventas inventadas si no hay ninguna

Credenciales de PRUEBA (solo desarrollo; cambiarlas en producción, ver README):
    duenio@brote.test / duenio-prueba-1
    local@brote.test  / local-prueba-1
"""
import random
import sys
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .catalogo import CATALOGO
from .models import Config, Producto, StockMov, Usuario, Venta
from .security import hash_password
from .services import registrar_venta

USUARIOS_PRUEBA = [
    ("Dueño (prueba)", "duenio@brote.test", "duenio-prueba-1", "duenio"),
    ("Local (prueba)", "local@brote.test", "local-prueba-1", "local"),
]
# Clientes inventados
CLIENTES = ["Juan P.", "Growshop Norte", "Lucía M.", "Cultivos del Sur", "Martín R.",
            "Sofía G.", "Indoor Palermo", "Diego F.", None, None, None]
COBERTURA = [6, 9, 22, 45, 60, 75, 27, 12, 50, 80, 35, 18, 40, 90, 65, 26, 8, 55, 70, 33, 48, 95,
             14, 58, 62, 85, 40, 100, 20]  # días de stock buscados, para tener de todo en el semáforo


def sembrar_base(db: Session) -> None:
    for sku, nombre, familia, precio, _ in CATALOGO:
        if not db.scalar(select(Producto).where(Producto.sku == sku)):
            db.add(Producto(sku=sku, nombre=nombre, familia=familia, precio_lista=precio))
    for clave, valor in (("dias_rojo", config.DIAS_ROJO), ("dias_amarillo", config.DIAS_AMARILLO)):
        if not db.get(Config, clave):
            db.add(Config(clave=clave, valor=str(valor)))
    for nombre, email, pw, rol in USUARIOS_PRUEBA:
        if not db.scalar(select(Usuario).where(Usuario.email == email)):
            db.add(Usuario(nombre=nombre, email=email, hash_password=hash_password(pw), rol=rol))
    db.commit()


def sembrar_demo(db: Session, hoy: datetime | None = None) -> bool:
    """90 días de ventas inventadas + stock inicial por conteo. Solo si no hay ventas."""
    if db.scalar(select(func.count(Venta.id))) or db.scalar(select(func.count(StockMov.id))):
        return False
    rnd = random.Random(20261208)
    hoy = (hoy or config.ahora()).replace(hour=0, minute=0, second=0)
    prods = {p.sku: p for p in db.scalars(select(Producto))}
    ids = [p[0] for p in CATALOGO]
    pesos = [p[4] for p in CATALOGO]
    canales = ["ml", "wa", "local", "web"]
    p_canal = [0.50, 0.25, 0.15, 0.10]
    duenio = db.scalar(select(Usuario).where(Usuario.rol == "duenio"))
    local = db.scalar(select(Usuario).where(Usuario.rol == "local"))

    ventas = []
    for d in range(90, -1, -1):
        dia = hoy - timedelta(days=d)
        dow = (dia.weekday() + 1) % 7  # 0 = domingo, como en la demo
        n = round(rnd.random() * 2.2 + (0 if dow == 0 else 0.8) + (1 if rnd.random() < 0.15 else 0))
        if d == 0:
            n = min(n, 2)
        for _ in range(n):
            canal = rnd.choices(canales, p_canal)[0]
            if dow == 0 and canal == "local":
                canal = "ml"
            sku = rnd.choices(ids, pesos)[0]
            cant = 1 + int(rnd.random() * 4) if sku == "poleas" else (2 if rnd.random() < 0.1 else 1)
            hora = dia + timedelta(hours=9 + rnd.random() * 10)
            if d == 0 and hora > config.ahora():
                hora = dia + timedelta(hours=8, minutes=rnd.randint(0, 50))
            cliente = "Comprador ML" if canal == "ml" else rnd.choice(CLIENTES)
            quien = None if canal in ("ml", "web") else (local if rnd.random() < 0.7 else duenio)
            ventas.append((hora, canal, sku, cant, cliente, quien))

    vendido: dict[str, int] = {}
    corte = hoy - timedelta(days=29)
    for hora, _, sku, cant, _, _ in ventas:
        vendido[sku] = vendido.get(sku, 0) + cant
    u30 = {}
    for hora, _, sku, cant, _, _ in ventas:
        if hora >= corte:
            u30[sku] = u30.get(sku, 0) + cant

    # Stock inicial (conteo hace 91 días) tal que hoy quede la cobertura buscada.
    inicio = hoy - timedelta(days=91)
    for i, sku in enumerate(ids):
        objetivo = max(0, round(u30.get(sku, 0) / 30 * COBERTURA[i % len(COBERTURA)]))
        db.add(StockMov(producto_id=prods[sku].id, fecha=inicio, cantidad=objetivo + vendido.get(sku, 0),
                        tipo="conteo", nota="Stock inicial de ejemplo"))
    db.commit()
    for hora, canal, sku, cant, cliente, quien in ventas:
        registrar_venta(db, canal=canal, items=[(prods[sku].id, cant, None)], cliente=cliente,
                        usuario_id=quien.id if quien else None, fecha=hora)
    return True


def main() -> None:
    from .db import SessionLocal

    with SessionLocal() as db:
        sembrar_base(db)
        if "--demo" in sys.argv:
            hecho = sembrar_demo(db)
            print("Datos de ejemplo cargados." if hecho else "Ya había datos: no se tocó nada.")
        print(f"Productos: {db.scalar(select(func.count(Producto.id)))} · "
              f"usuarios: {db.scalar(select(func.count(Usuario.id)))}")


if __name__ == "__main__":
    main()
