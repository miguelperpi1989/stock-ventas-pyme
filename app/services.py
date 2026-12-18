"""Reglas de negocio: stock, cobertura, ventas, cancelación."""
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config
from .models import CANALES, Config, Producto, StockMov, Venta, VentaItem


log = logging.getLogger(__name__)

# Funciones `hook(db, producto_ids)` que se llaman DESPUÉS de confirmar un cambio de stock
# (las integraciones se enganchan acá; una falla de ellas nunca rompe la operación).
hooks_stock: list = []


def _stock_cambio(db: Session, producto_ids) -> None:
    for hook in list(hooks_stock):
        try:
            hook(db, sorted(set(producto_ids)))
        except Exception:  # noqa: BLE001
            log.exception("Falló un aviso de cambio de stock")
            db.rollback()


class ErrorNegocio(ValueError):
    """Error de validación que se le puede mostrar al usuario."""


# ------------------------------- configuración -------------------------------
def umbrales(db: Session) -> tuple[int, int]:
    def leer(clave: str, defecto: int) -> int:
        c = db.get(Config, clave)
        try:
            return int(c.valor) if c else defecto
        except ValueError:
            return defecto

    return leer("dias_rojo", config.DIAS_ROJO), leer("dias_amarillo", config.DIAS_AMARILLO)


# ----------------------------------- stock -----------------------------------
def stock_actual(db: Session, producto_id: int | None = None) -> dict[int, int]:
    """Stock = suma de movimientos. Devuelve {producto_id: unidades}."""
    q = select(StockMov.producto_id, func.coalesce(func.sum(StockMov.cantidad), 0)).group_by(
        StockMov.producto_id
    )
    if producto_id is not None:
        q = q.where(StockMov.producto_id == producto_id)
    res = {pid: int(n) for pid, n in db.execute(q)}
    if producto_id is not None:
        res.setdefault(producto_id, 0)
    return res


def inicio_ventana(hoy: date | datetime, dias: int = 30) -> datetime:
    """Primer instante de la ventana de `dias` días que termina hoy (inclusive)."""
    d = hoy.date() if isinstance(hoy, datetime) else hoy
    return datetime(d.year, d.month, d.day) - timedelta(days=dias - 1)


def unidades_vendidas(db: Session, desde: datetime, hasta: datetime | None = None) -> dict[int, int]:
    """Unidades vendidas por producto en [desde, hasta). Las ventas canceladas no cuentan."""
    q = (
        select(VentaItem.producto_id, func.sum(VentaItem.cantidad))
        .join(Venta, Venta.id == VentaItem.venta_id)
        .where(Venta.estado == "ok", Venta.fecha >= desde)
        .group_by(VentaItem.producto_id)
    )
    if hasta is not None:
        q = q.where(Venta.fecha < hasta)
    return {pid: int(n) for pid, n in db.execute(q)}


def ventas_por_dia(db: Session, hoy: date | datetime | None = None) -> dict[int, float]:
    """Ritmo de venta diario de los últimos 30 días (unidades ÷ 30)."""
    hoy = hoy or config.ahora()
    return {pid: n / 30 for pid, n in unidades_vendidas(db, inicio_ventana(hoy)).items()}


@dataclass(frozen=True)
class Estado:
    clase: str  # st-rojo | st-amarillo | st-verde | st-nada
    label: str
    dias: float | None
    orden: int

    @property
    def dias_txt(self) -> str:
        if self.dias is None:
            return "—"
        return "menos de 1 día" if self.dias < 1 else f"{round(self.dias)} días"


def cobertura(stock: int, por_dia: float, rojo: int = 15, amarillo: int = 30) -> Estado:
    """Semáforo por días de cobertura = stock ÷ ventas diarias (últimos 30 días)."""
    if por_dia <= 0:
        return Estado("st-nada", "Sin ventas", None, 3)
    dias = max(stock, 0) / por_dia
    if dias < rojo:
        return Estado("st-rojo", "Reponer ya", dias, 0)
    if dias < amarillo:
        return Estado("st-amarillo", "Planificar", dias, 1)
    return Estado("st-verde", "OK", dias, 2)


# ---------------------------------- movimientos ----------------------------------
def _mov(db, producto_id, cantidad, tipo, usuario_id, nota=None, ref_venta_id=None, fecha=None):
    m = StockMov(
        producto_id=producto_id,
        fecha=fecha or config.ahora(),
        cantidad=cantidad,
        tipo=tipo,
        ref_venta_id=ref_venta_id,
        usuario_id=usuario_id,
        nota=nota,
    )
    db.add(m)
    return m


def registrar_fabricacion(db: Session, producto_id: int, cantidad: int, usuario_id: int | None):
    if cantidad <= 0:
        raise ErrorNegocio("La cantidad fabricada tiene que ser mayor a 0.")
    _producto(db, producto_id)
    _mov(db, producto_id, cantidad, "fabricacion", usuario_id, "Salió de producción")
    db.commit()
    _stock_cambio(db, [producto_id])


def registrar_conteo(db: Session, producto_id: int, contado: int, usuario_id: int | None) -> int:
    """Conteo físico: registra la diferencia contra el stock del sistema. Devuelve la diferencia."""
    if contado < 0:
        raise ErrorNegocio("El conteo no puede ser negativo.")
    _producto(db, producto_id)
    actual = stock_actual(db, producto_id)[producto_id]
    dif = contado - actual
    if dif != 0:
        _mov(db, producto_id, dif, "conteo", usuario_id, f"Conteo físico: {actual} → {contado}")
    db.commit()
    if dif != 0:
        _stock_cambio(db, [producto_id])
    return dif


def _producto(db: Session, producto_id: int) -> Producto:
    p = db.get(Producto, producto_id)
    if p is None:
        raise ErrorNegocio("El producto no existe.")
    return p


# ------------------------------------ ventas ------------------------------------
def faltantes(db: Session, items: list[tuple[int, int, int | None]]) -> list[tuple[Producto, int, int]]:
    """Productos cuya cantidad pedida supera el stock: [(producto, pedido, stock)]."""
    pedido: dict[int, int] = {}
    for pid, cant, _ in items:
        pedido[pid] = pedido.get(pid, 0) + cant
    res = []
    stock = stock_actual(db)
    for pid, cant in pedido.items():
        s = stock.get(pid, 0)
        if cant > s:
            res.append((_producto(db, pid), cant, s))
    return res


def registrar_venta(
    db: Session,
    *,
    canal: str,
    items: list[tuple[int, int, int | None]],
    cliente: str | None = None,
    usuario_id: int | None = None,
    externo_id: str | None = None,
    fecha: datetime | None = None,
) -> tuple[Venta, bool]:
    """Crea una venta y baja el stock. Devuelve (venta, creada).

    `items` = [(producto_id, cantidad, precio_unit | None)]; precio None → precio de lista.
    Idempotente: si ya existe una venta con el mismo (canal, externo_id) devuelve esa
    con creada=False y NO toca el stock.
    """
    if canal not in CANALES:
        raise ErrorNegocio("Canal inválido.")
    if not items:
        raise ErrorNegocio("La venta no tiene productos.")

    if externo_id:
        previa = _por_externo(db, canal, externo_id)
        if previa is not None:
            return previa, False

    venta = Venta(
        fecha=fecha or config.ahora(),
        canal=canal,
        cliente=(cliente or "").strip() or None,
        externo_id=externo_id or None,
        usuario_id=usuario_id,
        estado="ok",
    )
    total = 0
    movs = []
    for pid, cant, precio in items:
        if cant <= 0:
            raise ErrorNegocio("La cantidad tiene que ser mayor a 0.")
        prod = _producto(db, pid)
        if not prod.activo:
            raise ErrorNegocio(f"{prod.nombre} está dado de baja.")
        precio = prod.precio_lista if precio is None else precio
        if precio < 0:
            raise ErrorNegocio("El precio no puede ser negativo.")
        venta.items.append(VentaItem(producto_id=pid, cantidad=cant, precio_unit=precio))
        total += cant * precio
        movs.append((pid, cant, prod.nombre))
    venta.total = total

    try:  # si dos pedidos iguales compiten, la restricción única deja pasar solo uno
        db.add(venta)
        db.flush()
        for pid, cant, _ in movs:
            _mov(db, pid, -cant, "venta", usuario_id, f"Venta #{venta.id}", venta.id, venta.fecha)
        db.commit()
    except IntegrityError:
        db.rollback()
        previa = _por_externo(db, canal, externo_id) if externo_id else None
        if previa is None:
            raise
        return previa, False
    _stock_cambio(db, [pid for pid, _, _ in movs])
    return venta, True


def _por_externo(db: Session, canal: str, externo_id: str) -> Venta | None:
    return db.scalar(select(Venta).where(Venta.canal == canal, Venta.externo_id == externo_id))


def cancelar_venta(db: Session, venta_id: int, usuario_id: int | None) -> bool:
    """Cancela una venta devolviendo el stock con movimientos inversos. No borra nada.

    Devuelve False si ya estaba cancelada (no repite la devolución).
    """
    venta = db.get(Venta, venta_id)
    if venta is None:
        raise ErrorNegocio("La venta no existe.")
    if venta.estado == "cancelada":
        return False
    venta.estado = "cancelada"
    for it in venta.items:
        _mov(
            db,
            it.producto_id,
            it.cantidad,
            "devolucion",
            usuario_id,
            f"Cancelación de la venta #{venta.id}",
            venta.id,
        )
    db.commit()
    _stock_cambio(db, [it.producto_id for it in venta.items])
    return True
