"""Lógica de negocio de WooCommerce: mapeo, pedidos → ventas y (opcional) stock hacia la tienda.

Las ventas pasan siempre por `services.registrar_venta` con `externo_id` = id del pedido y canal
"web": un pedido repetido (reintento del webhook, order.updated) no duplica nada.
"""
import json
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config, services
from ..models import Producto, Venta, WooOrdenPendiente
from . import woo

CANAL = "web"
PAGADOS = {"processing", "completed"}  # el cliente ya pagó
ANULADOS = {"cancelled", "refunded", "failed"}  # si había venta, se cancela


# ----------------------------------- mapeo -----------------------------------
def buscar_producto(db: Session, product_id, sku: str | None) -> Producto | None:
    """Producto de un renglón del pedido: por woo_product_id y, si no, por SKU (sin mayúsculas)."""
    p = None
    if product_id:
        p = db.scalar(select(Producto).where(Producto.woo_product_id == str(product_id)))
    if p is None and sku:
        p = db.scalar(select(Producto).where(func.lower(Producto.sku) == sku.strip().lower()))
        if p is not None and not p.woo_product_id and product_id:
            p.woo_product_id = str(product_id)  # queda aprendido para la próxima
    return p


def mapear(db: Session, producto_id: int, woo_product_id: str | None) -> Producto:
    """Vincula un producto con su id en WooCommerce (o lo desvincula con None / vacío)."""
    prod = db.get(Producto, producto_id)
    if prod is None:
        raise services.ErrorNegocio("El producto no existe.")
    prod.woo_product_id = (woo_product_id or "").strip() or None
    db.commit()
    return prod


# ----------------------------------- pedidos -----------------------------------
def _fecha(orden: dict) -> datetime | None:
    txt = orden.get("date_created_gmt")
    if not txt:
        return None
    try:
        d = datetime.fromisoformat(txt)
    except ValueError:
        return None
    if d.tzinfo is None:  # los campos *_gmt vienen sin zona, en UTC
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(config.TZ).replace(tzinfo=None, microsecond=0)


def _cliente(orden: dict) -> str | None:
    b = orden.get("billing") or {}
    nombre = f"{b.get('first_name', '')} {b.get('last_name', '')}".strip()
    return nombre or None


def _pendiente(db: Session, orden: dict, motivo: str) -> None:
    oid = str(orden["id"])
    fila = db.scalar(select(WooOrdenPendiente).where(WooOrdenPendiente.order_id == oid))
    if fila is None:
        fila = WooOrdenPendiente(order_id=oid, fecha=config.ahora())
        db.add(fila)
    fila.payload = json.dumps(orden)
    fila.motivo = motivo[:200]
    fila.estado = "pendiente"
    db.commit()


def _resolver_pendiente(db: Session, oid: str) -> None:
    fila = db.scalar(select(WooOrdenPendiente).where(WooOrdenPendiente.order_id == oid))
    if fila is not None and fila.estado != "resuelta":
        fila.estado = "resuelta"
        db.commit()


def procesar_orden(db: Session, orden: dict, usuario_id: int | None = None) -> str:
    """Convierte un pedido de WooCommerce en venta. Devuelve qué pasó:

    creada | duplicada | cancelada | ignorada | pendiente
    """
    oid = str(orden["id"])
    estado = orden.get("status")
    previa = db.scalar(select(Venta).where(Venta.canal == CANAL, Venta.externo_id == oid))

    if estado in ANULADOS:
        _resolver_pendiente(db, oid)
        if previa is not None and services.cancelar_venta(db, previa.id, usuario_id):
            return "cancelada"
        return "ignorada"
    if estado not in PAGADOS:  # pending, on-hold, etc.: se espera la próxima notificación
        return "ignorada"
    if previa is not None:
        return "duplicada"

    items, sin_mapa = [], []
    for li in orden.get("line_items", []):
        ident = li.get("variation_id") or li.get("product_id")
        prod = buscar_producto(db, li.get("product_id"), li.get("sku"))
        if prod is None and li.get("variation_id"):
            prod = buscar_producto(db, li["variation_id"], li.get("sku"))
        if prod is None:
            sin_mapa.append(str(li.get("sku") or ident))
        else:
            items.append((prod.id, int(li["quantity"]), round(float(li.get("price") or 0))))
    if not items and not sin_mapa:
        return "ignorada"
    if sin_mapa:  # no se crea una venta a medias: queda esperando el mapeo
        _pendiente(db, orden, "Productos sin vincular: " + ", ".join(sin_mapa))
        return "pendiente"

    try:
        venta, creada = services.registrar_venta(
            db, canal=CANAL, items=items, cliente=_cliente(orden), usuario_id=usuario_id,
            externo_id=oid, fecha=_fecha(orden),
        )
    except services.ErrorNegocio as e:
        _pendiente(db, orden, str(e))
        return "pendiente"
    _resolver_pendiente(db, oid)
    return "creada" if creada else "duplicada"


def reprocesar_pendientes(db: Session) -> dict[str, int]:
    """Vuelve a intentar los pedidos que esperaban un mapeo. Devuelve {resultado: cantidad}."""
    res: dict[str, int] = {}
    filas = list(db.scalars(select(WooOrdenPendiente).where(WooOrdenPendiente.estado == "pendiente")))
    for f in filas:
        r = procesar_orden(db, json.loads(f.payload))
        res[r] = res.get(r, 0) + 1
    return res


def cantidad_pendientes(db: Session) -> int:
    return db.scalar(select(func.count(WooOrdenPendiente.id)).where(WooOrdenPendiente.estado == "pendiente")) or 0


# ------------------------------- stock hacia WooCommerce -------------------------------
def sincronizar_producto(db: Session, producto_id: int, cliente: woo.ClienteWoo | None = None) -> str:
    """Publica el stock del producto en WooCommerce. Devuelve el resultado (texto)."""
    prod = db.get(Producto, producto_id)
    if prod is None or not prod.woo_product_id:
        return "sin vincular"
    cliente = cliente or woo.cliente_actual(db)
    stock = max(services.stock_actual(db, producto_id)[producto_id], 0)
    try:
        cliente.actualizar_stock(prod.woo_product_id, stock)
    except woo.ErrorWoo as e:
        return f"error: {e}"
    return f"ok: {stock} publicadas"


def _hook(db: Session, producto_ids: list[int]) -> None:
    """Después de cada cambio de stock; no hace nada si WOO_SYNC_STOCK está apagado."""
    if not config.WOO_SYNC_STOCK:
        return
    vinculados = list(
        db.scalars(select(Producto.id).where(Producto.id.in_(producto_ids), Producto.woo_product_id.is_not(None)))
    )
    if not vinculados:
        return
    cliente = woo.cliente_actual(db)
    for pid in vinculados:
        sincronizar_producto(db, pid, cliente)


def registrar_hook() -> None:
    if _hook not in services.hooks_stock:
        services.hooks_stock.append(_hook)


registrar_hook()
