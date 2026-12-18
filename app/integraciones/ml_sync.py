"""Lógica de negocio de Mercado Libre: mapeo, órdenes → ventas y stock hacia las publicaciones.

Funciona con cualquier `ClienteML` (real o simulador). Las ventas siempre pasan por
`services.registrar_venta` con `externo_id` = id de la orden, así una orden repetida no duplica nada.
"""
import json
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config, services
from ..models import MLOrdenPendiente, MLPublicacion, Producto, Venta
from . import ml

CANAL = "ml"


# ----------------------------------- mapeo -----------------------------------
def _buscar_producto(db: Session, item_id: str, sku: str | None) -> Producto | None:
    """Producto que corresponde a una publicación: por ml_item_id y, si no, por SKU."""
    p = db.scalar(select(Producto).where(Producto.ml_item_id == item_id))
    if p is None and sku:
        p = db.scalar(select(Producto).where(func.lower(Producto.sku) == sku.strip().lower()))
    return p


def asegurar_publicacion(db: Session, item_id: str, titulo: str = "", sku: str | None = None) -> MLPublicacion:
    """La publicación (la crea si no estaba) y, si no tiene producto, intenta mapearla sola."""
    pub = db.scalar(select(MLPublicacion).where(MLPublicacion.item_id == item_id))
    if pub is None:
        pub = MLPublicacion(item_id=item_id, titulo=titulo or item_id, sku=sku)
        db.add(pub)
    else:
        pub.titulo = titulo or pub.titulo
        pub.sku = sku or pub.sku
    if pub.producto_id is None:
        p = _buscar_producto(db, item_id, pub.sku)
        if p is not None:
            pub.producto_id = p.id
    db.flush()
    return pub


def importar_publicaciones(db: Session, cliente: ml.ClienteML) -> tuple[int, int]:
    """Trae las publicaciones de Mercado Libre. Devuelve (total, sin_mapear)."""
    for item in cliente.listar_publicaciones():
        d = ml.normalizar_publicacion(item)
        pub = asegurar_publicacion(db, d["item_id"], d["titulo"], d["sku"])
        pub.estado = d["estado"]
        pub.cantidad_publicada = d["cantidad"]
        pub.tiene_variantes = d["tiene_variantes"]
        pub.es_full = d["es_full"]
    db.commit()
    total = db.scalar(select(func.count(MLPublicacion.id)))
    sin = db.scalar(select(func.count(MLPublicacion.id)).where(MLPublicacion.producto_id.is_(None)))
    return total, sin


def mapear(db: Session, pub_id: int, producto_id: int | None) -> MLPublicacion:
    """Vincula una publicación con un producto (o la desvincula con None)."""
    pub = db.get(MLPublicacion, pub_id)
    if pub is None:
        raise services.ErrorNegocio("La publicación no existe.")
    if producto_id is None:
        pub.producto_id = None
    else:
        prod = db.get(Producto, producto_id)
        if prod is None:
            raise services.ErrorNegocio("El producto no existe.")
        pub.producto_id = prod.id
        if not prod.ml_item_id:
            prod.ml_item_id = pub.item_id
    db.commit()
    return pub


# ----------------------------------- órdenes -----------------------------------
def _fecha_orden(txt: str | None) -> datetime | None:
    if not txt:
        return None
    try:
        d = datetime.fromisoformat(txt)
    except ValueError:
        return None
    return d.astimezone(config.TZ).replace(tzinfo=None, microsecond=0) if d.tzinfo else d


def _pendiente(db: Session, orden: dict, motivo: str) -> None:
    oid = str(orden["id"])
    fila = db.scalar(select(MLOrdenPendiente).where(MLOrdenPendiente.order_id == oid))
    if fila is None:
        fila = MLOrdenPendiente(order_id=oid, fecha=config.ahora())
        db.add(fila)
    fila.payload = json.dumps(orden)
    fila.motivo = motivo[:200]
    fila.estado = "pendiente"
    db.commit()


def _resolver_pendiente(db: Session, oid: str) -> None:
    fila = db.scalar(select(MLOrdenPendiente).where(MLOrdenPendiente.order_id == oid))
    if fila is not None and fila.estado != "resuelta":
        fila.estado = "resuelta"
        db.commit()


def procesar_orden(db: Session, orden: dict, usuario_id: int | None = None) -> str:
    """Convierte una orden de Mercado Libre en venta. Devuelve qué pasó:

    creada | duplicada | cancelada | ignorada | pendiente
    """
    oid = str(orden["id"])
    estado = orden.get("status")
    previa = db.scalar(select(Venta).where(Venta.canal == CANAL, Venta.externo_id == oid))

    if estado == "cancelled":
        _resolver_pendiente(db, oid)
        if previa is not None and services.cancelar_venta(db, previa.id, usuario_id):
            return "cancelada"
        return "ignorada"
    if estado != "paid":  # todavía no se pagó: se espera la próxima notificación
        return "ignorada"
    if previa is not None:
        return "duplicada"

    items, sin_mapa = [], []
    for oi in orden.get("order_items", []):
        it = oi.get("item", {})
        pub = asegurar_publicacion(db, it["id"], it.get("title", ""), it.get("seller_sku"))
        if pub.producto_id is None:
            sin_mapa.append(it["id"])
        else:
            items.append((pub.producto_id, int(oi["quantity"]), round(oi.get("unit_price") or 0)))
    if not items and not sin_mapa:
        return "ignorada"
    if sin_mapa:  # no se crea una venta a medias: queda esperando el mapeo
        _pendiente(db, orden, "Publicaciones sin producto: " + ", ".join(sin_mapa))
        return "pendiente"

    try:
        venta, creada = services.registrar_venta(
            db,
            canal=CANAL,
            items=items,
            cliente=(orden.get("buyer") or {}).get("nickname"),
            usuario_id=usuario_id,
            externo_id=oid,
            fecha=_fecha_orden(orden.get("date_created")),
        )
    except services.ErrorNegocio as e:
        _pendiente(db, orden, str(e))
        return "pendiente"
    _resolver_pendiente(db, oid)
    return "creada" if creada else "duplicada"


def reprocesar_pendientes(db: Session) -> dict[str, int]:
    """Vuelve a intentar las órdenes que esperaban un mapeo. Devuelve {resultado: cantidad}."""
    res: dict[str, int] = {}
    filas = list(db.scalars(select(MLOrdenPendiente).where(MLOrdenPendiente.estado == "pendiente")))
    for f in filas:
        r = procesar_orden(db, json.loads(f.payload))
        res[r] = res.get(r, 0) + 1
    return res


def cantidad_pendientes(db: Session) -> int:
    return db.scalar(select(func.count(MLOrdenPendiente.id)).where(MLOrdenPendiente.estado == "pendiente")) or 0


# ------------------------------- stock hacia ML -------------------------------
def sincronizar_producto(db: Session, producto_id: int, cliente: ml.ClienteML | None = None) -> list[tuple[str, str]]:
    """Publica el stock del producto en todas sus publicaciones. Devuelve [(item_id, resultado)].

    Las publicaciones Full (stock en el depósito de Mercado Libre) y las que tienen variantes
    NO se tocan: se informa en la pantalla de mapeo.
    """
    pubs = list(db.scalars(select(MLPublicacion).where(MLPublicacion.producto_id == producto_id)))
    if not pubs:
        return []
    cliente = cliente or ml.cliente_actual(db)
    stock = max(services.stock_actual(db, producto_id)[producto_id], 0)
    res = []
    for pub in pubs:
        if pub.es_full:
            r = "omitida: es Full (stock en el depósito de Mercado Libre)"
        elif pub.tiene_variantes:
            r = "omitida: tiene variantes"
        elif pub.estado == "closed":
            r = "omitida: publicación cerrada"
        elif pub.cantidad_publicada == stock:
            r = "sin cambios"
        else:
            try:
                cliente.actualizar_stock(pub.item_id, stock)
                pub.cantidad_publicada = stock
                r = f"ok: {stock} publicadas"
            except ml.ErrorML as e:
                r = f"error: {e}"
        pub.sync_fecha = config.ahora()
        pub.sync_resultado = r[:120]
        res.append((pub.item_id, r))
    db.commit()
    return res


def sincronizar_todo(db: Session, cliente: ml.ClienteML | None = None) -> int:
    """Publica el stock de todos los productos mapeados. Devuelve cuántas publicaciones se actualizaron."""
    cliente = cliente or ml.cliente_actual(db)
    ids = list(db.scalars(select(MLPublicacion.producto_id).where(MLPublicacion.producto_id.is_not(None)).distinct()))
    hechas = 0
    for pid in ids:
        hechas += sum(1 for _, r in sincronizar_producto(db, pid, cliente) if r.startswith("ok"))
    return hechas


def _hook(db: Session, producto_ids: list[int]) -> None:
    """Se llama después de cada cambio de stock (venta, cancelación, fabricación, conteo)."""
    con_publicacion = list(
        db.scalars(select(MLPublicacion.producto_id).where(MLPublicacion.producto_id.in_(producto_ids)).distinct())
    )
    if not con_publicacion:
        return
    cliente = ml.cliente_actual(db)
    for pid in con_publicacion:
        sincronizar_producto(db, pid, cliente)


def registrar_hook() -> None:
    if _hook not in services.hooks_stock:
        services.hooks_stock.append(_hook)


registrar_hook()
