"""esquema inicial (Etapa 1A + tablas de la Etapa 2)

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "producto",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku", sa.String(60), nullable=False, unique=True),
        sa.Column("nombre", sa.String(120), nullable=False),
        sa.Column("familia", sa.String(60), nullable=False),
        sa.Column("precio_lista", sa.Integer(), nullable=False),
        sa.Column("activo", sa.Boolean(), nullable=False),
        sa.Column("ml_item_id", sa.String(40), nullable=True),
        sa.Column("woo_product_id", sa.String(40), nullable=True),
    )
    op.create_table(
        "usuario",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("nombre", sa.String(80), nullable=False),
        sa.Column("email", sa.String(120), nullable=False, unique=True),
        sa.Column("hash_password", sa.String(255), nullable=False),
        sa.Column("rol", sa.String(10), nullable=False),
        sa.CheckConstraint("rol in ('duenio','local')", name="ck_usuario_rol"),
    )
    op.create_table(
        "config",
        sa.Column("clave", sa.String(60), primary_key=True),
        sa.Column("valor", sa.Text(), nullable=False),
    )
    op.create_table(
        "venta",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("fecha", sa.DateTime(), nullable=False),
        sa.Column("canal", sa.String(10), nullable=False),
        sa.Column("cliente", sa.String(120), nullable=True),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("externo_id", sa.String(80), nullable=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuario.id"), nullable=True),
        sa.Column("estado", sa.String(12), nullable=False),
        sa.UniqueConstraint("canal", "externo_id", name="uq_venta_canal_externo"),
        sa.CheckConstraint("canal in ('ml','wa','local','web')", name="ck_venta_canal"),
        sa.CheckConstraint("estado in ('ok','cancelada')", name="ck_venta_estado"),
    )
    op.create_index("ix_venta_fecha", "venta", ["fecha"])
    op.create_table(
        "venta_item",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("venta_id", sa.Integer(), sa.ForeignKey("venta.id"), nullable=False),
        sa.Column("producto_id", sa.Integer(), sa.ForeignKey("producto.id"), nullable=False),
        sa.Column("cantidad", sa.Integer(), nullable=False),
        sa.Column("precio_unit", sa.Integer(), nullable=False),
        sa.CheckConstraint("cantidad > 0", name="ck_item_cantidad"),
    )
    op.create_index("ix_venta_item_venta_id", "venta_item", ["venta_id"])
    op.create_table(
        "stock_mov",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("producto_id", sa.Integer(), sa.ForeignKey("producto.id"), nullable=False),
        sa.Column("fecha", sa.DateTime(), nullable=False),
        sa.Column("cantidad", sa.Integer(), nullable=False),
        sa.Column("tipo", sa.String(12), nullable=False),
        sa.Column("ref_venta_id", sa.Integer(), sa.ForeignKey("venta.id"), nullable=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuario.id"), nullable=True),
        sa.Column("nota", sa.String(200), nullable=True),
        sa.CheckConstraint(
            "tipo in ('venta','fabricacion','conteo','ajuste','devolucion')", name="ck_mov_tipo"
        ),
    )
    op.create_index("ix_mov_producto", "stock_mov", ["producto_id"])

    # ---- Etapa 2 (sin pantallas todavía) ----
    op.create_table(
        "insumo",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("nombre", sa.String(120), nullable=False),
        sa.Column("unidad", sa.String(20), nullable=False),
        sa.Column("stock", sa.Numeric(12, 2), nullable=False),
        sa.Column("proveedor", sa.String(120), nullable=True),
        sa.Column("demora_dias", sa.Integer(), nullable=False),
        sa.Column("stock_seguridad_dias", sa.Integer(), nullable=False),
    )
    op.create_table(
        "receta",
        sa.Column("producto_id", sa.Integer(), sa.ForeignKey("producto.id"), primary_key=True),
        sa.Column("insumo_id", sa.Integer(), sa.ForeignKey("insumo.id"), primary_key=True),
        sa.Column("cantidad", sa.Numeric(12, 3), nullable=False),
    )
    op.create_table(
        "pedido_compra",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("proveedor", sa.String(120), nullable=False),
        sa.Column("fecha_pedido", sa.DateTime(), nullable=False),
        sa.Column("fecha_estimada", sa.DateTime(), nullable=True),
        sa.Column("estado", sa.String(12), nullable=False),
        sa.CheckConstraint("estado in ('en_camino','recibido')", name="ck_pedido_estado"),
    )
    op.create_table(
        "pedido_item",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pedido_id", sa.Integer(), sa.ForeignKey("pedido_compra.id"), nullable=False),
        sa.Column("insumo_id", sa.Integer(), sa.ForeignKey("insumo.id"), nullable=False),
        sa.Column("cantidad", sa.Numeric(12, 2), nullable=False),
        sa.Column("costo_unit_usd", sa.Numeric(12, 4), nullable=True),
    )
    op.create_index("ix_pedido_item_pedido_id", "pedido_item", ["pedido_id"])


def downgrade() -> None:
    for t in ("pedido_item", "pedido_compra", "receta", "insumo", "stock_mov", "venta_item",
              "venta", "config", "usuario", "producto"):
        op.drop_table(t)
