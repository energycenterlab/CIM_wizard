"""Gateway configuration, read from the environment or `citydb_gateway/.env`.

The CITYDB_* names match the ones the 3DCityDB Importer/Exporter tooling in
`cim-database/` already uses, so one `.env` serves both.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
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
    # EuReCa contracts (/eureca/contracts): contracts per page when `limit` is not given, and
    # the most a client may ask for in one page. Each contract is ~50 surfaces, so keep
    # the maximum modest.
    EURECA_PAGE_SIZE_DEFAULT: int = Field(50, gt=0)
    EURECA_PAGE_SIZE_MAX: int = Field(500, gt=0)
    # The most building ids one POST /eureca/contracts may list.
    EURECA_LIST_MAX: int = Field(10000, gt=0)
    # EnergyPlus IDF contracts (/idf/contracts): the same three limits, plus the largest neighbour
    # distance R (metres) a request may ask for. A contract holds every polygon of its building
    # (and, with neighbours, the outside faces of the buildings within R), so pages stay smaller.
    IDF_PAGE_SIZE_DEFAULT: int = Field(20, gt=0)
    IDF_PAGE_SIZE_MAX: int = Field(200, gt=0)
    IDF_LIST_MAX: int = Field(10000, gt=0)
    IDF_NEIGHBOURS_MAX_M: float = Field(100.0, gt=0)
    # Polygon clip (/clip/{format}): the largest polygon accepted, in km².
    CLIP_MAX_AREA_KM2: float = Field(1.0, gt=0)
    # Stored clips (/clip/glb, /clip/webmap): where they live and how long an unused one is kept.
    # Empty = the container's temp dir. On the server it is the clip-cache volume (docker-compose.yml).
    CLIP_CACHE_DIR: Path | None = None
    CLIP_KEEP_HOURS: float = Field(168.0, gt=0)
    # Importer/Exporter VIS layers the web-map link of a clip shows, as clip layer:VIS layer name.
    CLIP_WEBMAP_LAYERS: str = (
        "buildings:torino_v2.5,buildings:torino_windows_v2.4,vegetation:torino_trees_v2,"
        "relief:torino_relief,roads:torino_roads,water:torino_water"
    )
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

    @model_validator(mode="after")
    def _eureca_page_default_within_max(self) -> "Settings":
        if self.EURECA_PAGE_SIZE_DEFAULT > self.EURECA_PAGE_SIZE_MAX:
            raise ValueError("EURECA_PAGE_SIZE_DEFAULT must be <= EURECA_PAGE_SIZE_MAX")
        if self.IDF_PAGE_SIZE_DEFAULT > self.IDF_PAGE_SIZE_MAX:
            raise ValueError("IDF_PAGE_SIZE_DEFAULT must be <= IDF_PAGE_SIZE_MAX")
        return self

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
