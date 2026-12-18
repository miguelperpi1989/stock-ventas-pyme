"""Modelo de datos (sección 4 de la especificación).

El stock NO se guarda como número: es la suma de `stock_mov`.
Las tablas de insumos/recetas/pedidos son de la Etapa 2 (sin pantallas todavía).
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

CANALES = ("ml", "wa", "local", "web")
CANAL_NOMBRE = {"ml": "Mercado Libre", "wa": "WhatsApp", "local": "Local", "web": "Web"}
TIPOS_MOV = ("venta", "fabricacion", "conteo", "ajuste", "devolucion")
ROLES = ("duenio", "local")
ESTADOS_VENTA = ("ok", "cancelada")


class Base(DeclarativeBase):
    pass


class Producto(Base):
    __tablename__ = "producto"
    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(60), unique=True)
    nombre: Mapped[str] = mapped_column(String(120))
    familia: Mapped[str] = mapped_column(String(60))
    precio_lista: Mapped[int] = mapped_column(Integer)  # pesos enteros
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    ml_item_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    woo_product_id: Mapped[str | None] = mapped_column(String(40), nullable=True)


class Usuario(Base):
    __tablename__ = "usuario"
    __table_args__ = (CheckConstraint("rol in ('duenio','local')", name="ck_usuario_rol"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(120), unique=True)
    hash_password: Mapped[str] = mapped_column(String(255))
    rol: Mapped[str] = mapped_column(String(10))


class Venta(Base):
    __tablename__ = "venta"
    __table_args__ = (
        # Idempotencia: una orden externa no puede generar dos ventas en el mismo canal.
        # (externo_id NULL, o sea ventas manuales, no entra en la restricción.)
        UniqueConstraint("canal", "externo_id", name="uq_venta_canal_externo"),
        CheckConstraint("canal in ('ml','wa','local','web')", name="ck_venta_canal"),
        CheckConstraint("estado in ('ok','cancelada')", name="ck_venta_estado"),
        Index("ix_venta_fecha", "fecha"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    fecha: Mapped[datetime] = mapped_column(DateTime)
    canal: Mapped[str] = mapped_column(String(10))
    cliente: Mapped[str | None] = mapped_column(String(120), nullable=True)
    total: Mapped[int] = mapped_column(Integer, default=0)
    externo_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuario.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(12), default="ok")

    items: Mapped[list["VentaItem"]] = relationship(back_populates="venta", cascade="all")
    usuario: Mapped[Optional["Usuario"]] = relationship()


class VentaItem(Base):
    __tablename__ = "venta_item"
    __table_args__ = (CheckConstraint("cantidad > 0", name="ck_item_cantidad"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    venta_id: Mapped[int] = mapped_column(ForeignKey("venta.id"), index=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("producto.id"))
    cantidad: Mapped[int] = mapped_column(Integer)
    precio_unit: Mapped[int] = mapped_column(Integer)

    venta: Mapped[Venta] = relationship(back_populates="items")
    producto: Mapped[Producto] = relationship()


class StockMov(Base):
    __tablename__ = "stock_mov"
    __table_args__ = (
        CheckConstraint(
            "tipo in ('venta','fabricacion','conteo','ajuste','devolucion')", name="ck_mov_tipo"
        ),
        Index("ix_mov_producto", "producto_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("producto.id"))
    fecha: Mapped[datetime] = mapped_column(DateTime)
    cantidad: Mapped[int] = mapped_column(Integer)  # + entra, - sale
    tipo: Mapped[str] = mapped_column(String(12))
    ref_venta_id: Mapped[int | None] = mapped_column(ForeignKey("venta.id"), nullable=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuario.id"), nullable=True)
    nota: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Config(Base):
    __tablename__ = "config"
    clave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[str] = mapped_column(Text)


# ------------------------------ Etapa 1B: Mercado Libre ------------------------------
class MLPublicacion(Base):
    """Publicación de Mercado Libre y a qué producto corresponde (puede haber varias por producto)."""

    __tablename__ = "ml_publicacion"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[str] = mapped_column(String(40), unique=True)
    titulo: Mapped[str] = mapped_column(String(200), default="")
    sku: Mapped[str | None] = mapped_column(String(60), nullable=True)  # seller_sku de la publicación
    producto_id: Mapped[int | None] = mapped_column(ForeignKey("producto.id"), nullable=True, index=True)
    estado: Mapped[str] = mapped_column(String(20), default="active")
    cantidad_publicada: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tiene_variantes: Mapped[bool] = mapped_column(Boolean, default=False)
    es_full: Mapped[bool] = mapped_column(Boolean, default=False)
    sync_fecha: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sync_resultado: Mapped[str | None] = mapped_column(String(120), nullable=True)

    producto: Mapped[Optional["Producto"]] = relationship()


class MLOrdenPendiente(Base):
    """Orden pagada que no se pudo convertir en venta (publicación sin mapear, etc.)."""

    __tablename__ = "ml_orden_pendiente"
    __table_args__ = (
        CheckConstraint("estado in ('pendiente','resuelta')", name="ck_mlpend_estado"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(String(40), unique=True)
    payload: Mapped[str] = mapped_column(Text)  # la orden tal cual llegó (JSON)
    motivo: Mapped[str] = mapped_column(String(200))
    fecha: Mapped[datetime] = mapped_column(DateTime)
    estado: Mapped[str] = mapped_column(String(12), default="pendiente")


# ------------------------------ Etapa 1C: WooCommerce ------------------------------
class WooOrdenPendiente(Base):
    """Pedido de WooCommerce pagado que no se pudo convertir en venta (producto sin vincular, etc.)."""

    __tablename__ = "woo_orden_pendiente"
    __table_args__ = (
        CheckConstraint("estado in ('pendiente','resuelta')", name="ck_woopend_estado"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(String(40), unique=True)
    payload: Mapped[str] = mapped_column(Text)  # el pedido tal cual llegó (JSON)
    motivo: Mapped[str] = mapped_column(String(200))
    fecha: Mapped[datetime] = mapped_column(DateTime)
    estado: Mapped[str] = mapped_column(String(12), default="pendiente")


# ---------------------------- Etapa 2 (solo modelo) ----------------------------
class Insumo(Base):
    __tablename__ = "insumo"
    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    unidad: Mapped[str] = mapped_column(String(20))
    stock: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    proveedor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    demora_dias: Mapped[int] = mapped_column(Integer, default=75)
    stock_seguridad_dias: Mapped[int] = mapped_column(Integer, default=30)


class Receta(Base):
    __tablename__ = "receta"
    producto_id: Mapped[int] = mapped_column(ForeignKey("producto.id"), primary_key=True)
    insumo_id: Mapped[int] = mapped_column(ForeignKey("insumo.id"), primary_key=True)
    cantidad: Mapped[float] = mapped_column(Numeric(12, 3))


class PedidoCompra(Base):
    __tablename__ = "pedido_compra"
    __table_args__ = (
        CheckConstraint("estado in ('en_camino','recibido')", name="ck_pedido_estado"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    proveedor: Mapped[str] = mapped_column(String(120))
    fecha_pedido: Mapped[datetime] = mapped_column(DateTime)
    fecha_estimada: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    estado: Mapped[str] = mapped_column(String(12), default="en_camino")


class PedidoItem(Base):
    __tablename__ = "pedido_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    pedido_id: Mapped[int] = mapped_column(ForeignKey("pedido_compra.id"), index=True)
    insumo_id: Mapped[int] = mapped_column(ForeignKey("insumo.id"))
    cantidad: Mapped[float] = mapped_column(Numeric(12, 2))
    costo_unit_usd: Mapped[float | None] = mapped_column(Numeric(12, 4), nullable=True)
