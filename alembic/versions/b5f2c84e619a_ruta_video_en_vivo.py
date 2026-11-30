"""Guarda la ruta WebRTC de cada cámara."""
from alembic import op
import sqlalchemy as sa

from app.core.config import settings


revision = "b5f2c84e619a"
down_revision = "76f43de1c0a8"
branch_labels = None
depends_on = None


def upgrade():
    ruta = "ruta_video_en_vivo"
    # MySQL conserva el DDL aunque deba reintentarse la carga de las rutas.
    if op.get_context().as_sql or not any(
        columna["name"] == ruta for columna in sa.inspect(op.get_bind()).get_columns("camara")
    ):
        op.add_column("camara", sa.Column(ruta, sa.String(255), nullable=True))

    camara = sa.table("camara", sa.column("id_camara", sa.Integer), sa.column(ruta, sa.String(255)))
    for id_camara, ruta_anterior in settings.VIDEO_EN_VIVO_RUTAS.items():
        op.execute(
            camara.update().where(
                camara.c.id_camara == op.inline_literal(id_camara),
                camara.c.ruta_video_en_vivo.is_(None),
            ).values(ruta_video_en_vivo=op.inline_literal(ruta_anterior))
        )


def downgrade():
    op.drop_column("camara", "ruta_video_en_vivo")
