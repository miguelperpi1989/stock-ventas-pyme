"""Etapa 1B: publicaciones de Mercado Libre y órdenes pendientes

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ml_publicacion",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.String(40), nullable=False, unique=True),
        sa.Column("titulo", sa.String(200), nullable=False),
        sa.Column("sku", sa.String(60), nullable=True),
        sa.Column("producto_id", sa.Integer(), sa.ForeignKey("producto.id"), nullable=True),
        sa.Column("estado", sa.String(20), nullable=False),
        sa.Column("cantidad_publicada", sa.Integer(), nullable=True),
        sa.Column("tiene_variantes", sa.Boolean(), nullable=False),
        sa.Column("es_full", sa.Boolean(), nullable=False),
        sa.Column("sync_fecha", sa.DateTime(), nullable=True),
        sa.Column("sync_resultado", sa.String(120), nullable=True),
    )
    op.create_index("ix_ml_publicacion_producto_id", "ml_publicacion", ["producto_id"])
    op.create_table(
        "ml_orden_pendiente",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.String(40), nullable=False, unique=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("motivo", sa.String(200), nullable=False),
        sa.Column("fecha", sa.DateTime(), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False),
        sa.CheckConstraint("estado in ('pendiente','resuelta')", name="ck_mlpend_estado"),
    )


def downgrade() -> None:
    op.drop_table("ml_orden_pendiente")
    op.drop_table("ml_publicacion")
