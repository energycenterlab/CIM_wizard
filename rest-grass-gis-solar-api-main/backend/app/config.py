"""Application settings and path normalization for the backend."""

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


# Project and path resolution
CONFIG_FILE = Path(__file__).resolve()
APP_DIR = CONFIG_FILE.parent
BACKEND_DIR = APP_DIR.parent
PROJECT_ROOT = BACKEND_DIR.parent
ENV_FILE = PROJECT_ROOT / ".env"

load_dotenv(dotenv_path=ENV_FILE, override=False)


class Settings(BaseSettings):
    # Actinia / storage
    ACTINIA_BASE_URL: str = Field(...)
    ACTINIA_USERNAME: str | None = os.getenv("ACTINIA_USER")
    ACTINIA_PASSWORD: str | None = os.getenv("ACTINIA_PASSWORD")
    FILE_STORAGE_ROOT: str = Field(...)  # host-side userdata root
    USERDATA_CONTAINER_ROOT: str = Field(...)  # container-side userdata root

    # Workspace execution
    ACTINIA_CONTAINER_NAME: str | None = Field(default=None)
    VALKEY_CONTAINER_NAME: str | None = Field(default=None)
    WORKSPACE_TMP_HOST_ROOT: str = "./data/actinia-data/workspace/tmp"
    WORKSPACE_TMP_CONTAINER_ROOT: str = "/actinia_core/workspace/tmp"

    # JWT / auth
    JWT_SECRET: str = Field(...)
    JWT_ALG: str = "HS256"
    ACCESS_TTL: int = 604800
    REFRESH_TTL: int = 2592000

    # Database
    SQLALCHEMY_DATABASE_URL: str = Field(...)

    # Development / runtime
    DEBUG: bool = True
    LOG_LEVEL: str = "INFO"

    # Valkey
    VALKEY_HOST: str = "localhost"
    VALKEY_PORT: int = 6379
    VALKEY_PASSWORD: str = "pass"

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )


settings = Settings()


def _normalize_host_path(path_value: str) -> str:
    """Resolve relative host paths against PROJECT_ROOT for consistent runtime behavior."""
    if os.path.isabs(path_value):
        return str(Path(path_value).resolve())
    return str((PROJECT_ROOT / path_value).resolve())


# Normalize host-side filesystem paths to stable absolute paths.
settings.FILE_STORAGE_ROOT = _normalize_host_path(settings.FILE_STORAGE_ROOT)
settings.WORKSPACE_TMP_HOST_ROOT = _normalize_host_path(settings.WORKSPACE_TMP_HOST_ROOT)


