"""
config.py
Configuración centralizada de la aplicación, leída desde variables de
entorno (.env). Usa pydantic-settings para validar tipos automáticamente.
"""

from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, Field, PositiveInt, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


RutaVideoEnVivo = Annotated[str, StringConstraints(
    strip_whitespace=True,
    max_length=255,
    pattern=r"^[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*$",
)]


class Settings(BaseSettings):
    # Base de datos
    DATABASE_URL: str
    DATABASE_HOST: str | None = None
    DATABASE_PORT: int = 3306
    TEST_DATABASE_URL: str = ""

    # Autenticación
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Seguridad
    MOTOR_API_KEY: str = ""
    MOTOR_INACTIVIDAD_SEG: int = Field(default=120, ge=30, le=3600)
    MOTOR_MUESTRA_VIGENCIA_SEG: int = Field(default=30, gt=0)
    CORS_ORIGINS: str = "http://localhost:4200"

    # Aplicación
    APP_NAME: str = "VisIAqp API"
    DEBUG: bool = False
    CONTEXTO_TIMEOUT_SEG: int = Field(default=8, ge=1, le=30)

    VIDEO_EN_VIVO_BASE_URL: AnyHttpUrl | None = None
    # Entrada anterior, leída solo para importar las rutas durante la migración.
    VIDEO_EN_VIVO_RUTAS: dict[PositiveInt, RutaVideoEnVivo] = Field(default_factory=dict)

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("VIDEO_EN_VIVO_BASE_URL")
    @classmethod
    def validar_base_video(cls, valor: AnyHttpUrl | None) -> AnyHttpUrl | None:
        if valor is None:
            return None
        url = urlsplit(str(valor))
        if url.path != "/" or url.username is not None or url.query or url.fragment:
            raise ValueError("Indica solo el origen de MediaMTX, sin credenciales, rutas ni parámetros")
        if url.scheme != "https" and url.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("La URL del servidor de video requiere HTTPS fuera de loopback")
        return valor

    @property
    def database_url(self) -> URL:
        url = make_url(self.DATABASE_URL)
        if self.DATABASE_HOST:
            return url.set(host=self.DATABASE_HOST, port=self.DATABASE_PORT)
        return url


# Instancia única, reutilizada en toda la app
settings = Settings()
