"""
Newton Insights DLT - Configuration
Loads all settings from environment variables with safe defaults.
"""

import os
import secrets
import logging
from typing import List

logger = logging.getLogger(__name__)


class Settings:
    """Application settings loaded from environment variables."""

    def __init__(self) -> None:
        # -- Security ----------------------------------------------------------
        secret_key = os.getenv("SECRET_KEY", "")
        if not secret_key:
            secret_key = secrets.token_hex(32)
            logger.warning(
                "SECRET_KEY not set. A random key was generated; block HMAC "
                "signatures will not survive a server restart. "
                "Set SECRET_KEY in production."
            )
        self.SECRET_KEY: str = secret_key

        self.API_KEY: str = os.getenv("API_KEY", "")
        if not self.API_KEY:
            logger.warning(
                "API_KEY not set. API authentication is DISABLED. "
                "Set API_KEY in production."
            )

        # -- CORS --------------------------------------------------------------
        cors_env = os.getenv("CORS_ORIGINS", "http://localhost:3000")
        self.CORS_ORIGINS: List[str] = [
            o.strip() for o in cors_env.split(",") if o.strip()
        ]

        # -- Database ----------------------------------------------------------
        self.DATABASE_URL: str = os.getenv(
            "DATABASE_URL", "sqlite:///./newton_dlt.db"
        )

        # -- Smart-contract thresholds -----------------------------------------
        self.MIN_MEASUREMENTS: int = int(os.getenv("MIN_MEASUREMENTS", "5"))
        self.LOOKBACK_MEASUREMENTS: int = int(
            os.getenv("LOOKBACK_MEASUREMENTS", "3")
        )

        # -- Server ------------------------------------------------------------
        self.HOST: str = os.getenv("HOST", "0.0.0.0")
        self.PORT: int = int(os.getenv("PORT", "8000"))
        self.LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()
        self.LOG_FORMAT: str = os.getenv("LOG_FORMAT", "json")  # "json" | "text"

    def __repr__(self) -> str:
        return (
            f"Settings(cors={self.CORS_ORIGINS}, db={self.DATABASE_URL}, "
            f"auth={'enabled' if self.API_KEY else 'disabled'})"
        )


settings = Settings()
