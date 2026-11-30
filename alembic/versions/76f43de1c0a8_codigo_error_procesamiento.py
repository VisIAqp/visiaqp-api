"""Distingue los fallos de captura de otros errores de procesamiento."""
from alembic import op
import sqlalchemy as sa


revision = "76f43de1c0a8"
down_revision = "3c1f421d8f40"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("procesamiento", sa.Column("codigo_error", sa.String(32), nullable=True))


def downgrade():
    op.drop_column("procesamiento", "codigo_error")
