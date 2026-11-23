"""Gateway configuration, read from the environment or `citydb_gateway/.env`.

The CITYDB_* names match the ones the 3DCityDB Importer/Exporter tooling in
`cim-database/` already uses, so one `.env` serves both.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_DIR = Path(__file__).resolve().parent.parent
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    PROJECT_NAME: str = "CityDB Gateway"
    VERSION: str = "0.1.0"
    API_PREFIX: str = "/api/v1"

    CITYDB_HOST: str = "localhost"
    CITYDB_PORT: int = 65432
    CITYDB_NAME: str = "citydb"
    CITYDB_SCHEMA: str = "citydb"
    CITYDB_USERNAME: str = "cim_wizard_user"
    CITYDB_PASSWORD: SecretStr = SecretStr("")

    POOL_SIZE: int = Field(5, gt=0, le=50)
    MAX_OVERFLOW: int = Field(5, ge=0, le=50)
    CONNECT_TIMEOUT_S: int = Field(5, gt=0, le=60)
    STATEMENT_TIMEOUT_MS: int = Field(60_000, gt=0, le=600_000)
    META_CACHE_SECONDS: int = Field(300, ge=0)

    CORS_ORIGINS: list[str] = ["*"]

    LIST_MAX_LIMIT: int = Field(5000, gt=0)
    EXPORT_MAX_BUILDINGS: int = Field(2000, gt=0)
    UPLOAD_MAX_BYTES: int = Field(200 * 1024 * 1024, gt=0)

    # Area of use of the storage CRS (EPSG:32632, UTM 32N: 6°E–12°E, 0°N–84°N), as
    # minLon,minLat,maxLon,maxLat. Request bboxes are clipped to it before projecting.
    CRS_AREA_OF_USE_4326: tuple[float, float, float, float] = (6.0, 0.0, 12.0, 84.0)

    SCHEMA_DIR: Path = PROJECT_DIR / "schemas"
    VIS_DATA_DIR: Path | None = None
    VIS_PUBLIC_BASE_URL: str = "http://130.192.238.11:28000"
    # Public address of this gateway, used in links it hands out (CityJSON extension URL,
    # viewer thematic-data URL). Empty = derive from the request, which trusts the Host header.
    GATEWAY_PUBLIC_BASE_URL: str = ""

    @field_validator("CITYDB_SCHEMA")
    @classmethod
    def _schema_is_identifier(cls, value: str) -> str:
        if not _IDENTIFIER.match(value):
            raise ValueError(
                f"CITYDB_SCHEMA={value!r} must be a plain lower-case SQL identifier, e.g. 'citydb'"
            )
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
