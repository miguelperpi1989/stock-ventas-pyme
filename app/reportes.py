"""Datos de las pantallas Resumen y Stock."""
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import CANAL_NOMBRE, CANALES, Producto, Venta, VentaItem
from .services import Estado, cobertura, inicio_ventana, stock_actual, umbrales, ventas_por_dia


def filas_stock(db: Session, hoy: datetime | None = None, familia: str = "", estado: str = ""):
    """Una fila por producto activo, ordenada por urgencia."""
    hoy = hoy or config.ahora()
    rojo, amarillo = umbrales(db)
    stock = stock_actual(db)
    ritmo = ventas_por_dia(db, hoy)
    filas = []
    for p in db.scalars(select(Producto).where(Producto.activo).order_by(Producto.id)):
        s = stock.get(p.id, 0)
        r = ritmo.get(p.id, 0.0)
        e = cobertura(s, r, rojo, amarillo)
        filas.append({"p": p, "stock": s, "por_mes": r * 30, "e": e, "valor": s * p.precio_lista})
    if familia:
        filas = [f for f in filas if f["p"].familia == familia]
    if estado:
        filas = [f for f in filas if f["e"].clase == estado]
    filas.sort(key=lambda f: (f["e"].orden, f["e"].dias if f["e"].dias is not None else 1e9))
    return filas


def resumen(db: Session, hoy: datetime | None = None) -> dict:
    hoy = hoy or config.ahora()
    dia0 = datetime(hoy.year, hoy.month, hoy.day)
    lunes = dia0 - timedelta(days=dia0.weekday())
    desde30 = inicio_ventana(dia0)
    previo = desde30 - timedelta(days=30)
    lunes12 = lunes - timedelta(weeks=11)
    desde = min(previo, lunes12)

    filas = db.execute(
        select(Venta.id, Venta.fecha, Venta.canal, VentaItem.producto_id, VentaItem.cantidad, VentaItem.precio_unit)
        .join(VentaItem, VentaItem.venta_id == Venta.id)
        .where(Venta.estado == "ok", Venta.fecha >= desde)
    ).all()

    def agg(f):
        vs = {r.id for r in f}
        return {"ventas": len(vs), "unidades": sum(r.cantidad for r in f), "pesos": sum(r.cantidad * r.precio_unit for r in f)}

    def en(a, b=None):
        return [r for r in filas if r.fecha >= a and (b is None or r.fecha < b)]

    hoy_, sem, d30, prev = agg(en(dia0)), agg(en(lunes)), agg(en(desde30)), agg(en(previo, desde30))
    delta = round((d30["pesos"] / prev["pesos"] - 1) * 100) if prev["pesos"] else 0

    alertas = [f for f in filas_stock(db, hoy) if f["e"].orden < 2]
    en_rojo = sum(1 for f in alertas if f["e"].orden == 0)

    nombres = {p.id: p.nombre for p in db.scalars(select(Producto))}
    por_prod: dict[int, int] = {}
    for r in en(desde30):
        por_prod[r.producto_id] = por_prod.get(r.producto_id, 0) + r.cantidad
    top = sorted(((nombres[i], u) for i, u in por_prod.items()), key=lambda x: -x[1])[:8]

    por_canal = []
    for c in CANALES:
        f = [r for r in en(desde30) if r.canal == c]
        a = agg(f)
        por_canal.append({"id": c, "nombre": CANAL_NOMBRE[c], **a})

    semanas = []
    for i in range(11, -1, -1):
        a = lunes - timedelta(weeks=i)
        f = en(a, a + timedelta(days=7))
        semanas.append({
            "etiqueta": a.strftime("%d/%m"),
            "pesos": {c: sum(r.cantidad * r.precio_unit for r in f if r.canal == c) for c in CANALES},
            "unidades": {c: sum(r.cantidad for r in f if r.canal == c) for c in CANALES},
        })

    return {
        "hoy": hoy_, "semana": sem, "d30": d30, "delta": delta,
        "alertas": alertas, "en_rojo": en_rojo, "top": top, "por_canal": por_canal, "semanas": semanas,
    }
