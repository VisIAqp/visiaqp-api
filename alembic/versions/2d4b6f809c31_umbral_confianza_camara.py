"""Permite configurar el umbral de detección por cámara."""
from alembic import op


revision = "2d4b6f809c31"
down_revision = "b5f2c84e619a"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE camara ADD COLUMN umbral_confianza DOUBLE NULL, "
        "ADD CONSTRAINT ck_camara_umbral_confianza CHECK (umbral_confianza > 0 AND umbral_confianza <= 1)"
    )


def downgrade():
    op.execute("ALTER TABLE camara DROP CHECK ck_camara_umbral_confianza, DROP COLUMN umbral_confianza")
