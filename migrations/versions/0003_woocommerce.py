"""Etapa 1C: pedidos pendientes de WooCommerce

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "woo_orden_pendiente",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.String(40), nullable=False, unique=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("motivo", sa.String(200), nullable=False),
        sa.Column("fecha", sa.DateTime(), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False),
        sa.CheckConstraint("estado in ('pendiente','resuelta')", name="ck_woopend_estado"),
    )


def downgrade() -> None:
    op.drop_table("woo_orden_pendiente")
