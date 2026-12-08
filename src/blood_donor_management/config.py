"""Application configuration helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
DEFAULT_PROJECT_ROOT = PACKAGE_DIR.parent.parent
DEFAULT_DATA_DIR = DEFAULT_PROJECT_ROOT / "data"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "blood_bank.db"


@dataclass(frozen=True)
class AppConfig:
    """Runtime settings for the Blood Donor Management application."""

    db_path: Path
    host: str = "127.0.0.1"
    port: int = 8080
    secret_key: str | None = None
    session_ttl_seconds: int = 60 * 60 * 12  # 12 hours

    @classmethod
    def from_env(
        cls,
        db_path: str | Path | None = None,
        host: str | None = None,
        port: int | None = None,
    ) -> "AppConfig":
        """Build configuration from explicit overrides or environment variables."""
        resolved_db = Path(
            db_path or os.environ.get("BDM_DB_PATH") or DEFAULT_DB_PATH
        ).expanduser()
        resolved_host = host or os.environ.get("BDM_HOST") or "127.0.0.1"
        resolved_port = int(port or os.environ.get("BDM_PORT") or 8080)
        secret_key = os.environ.get("BDM_SECRET_KEY") or None
        return cls(
            db_path=resolved_db,
            host=resolved_host,
            port=resolved_port,
            secret_key=secret_key,
        )
