"""All settings come from environment variables (12-factor style)."""

import os
from dataclasses import dataclass


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    service: str
    version: str
    environment: str
    student_name: str
    student_id: str
    base_url: str
    log_format: str
    # Fault injection for demonstrations ("chaos"). Both default to 0 = off.
    chaos_error_rate: float
    chaos_max_delay_ms: float


def load_settings() -> Settings:
    return Settings(
        service=os.getenv("SERVICE_NAME", "shortlink"),
        version=os.getenv("APP_VERSION", "dev"),
        environment=os.getenv("APP_ENV", "local"),
        student_name=os.getenv("STUDENT_NAME", "unknown"),
        student_id=os.getenv("STUDENT_ID", "unknown"),
        base_url=os.getenv("BASE_URL", "http://localhost:8000").rstrip("/"),
        log_format=os.getenv("LOG_FORMAT", "json").strip().lower(),
        chaos_error_rate=min(max(_float("CHAOS_ERROR_RATE", 0.0), 0.0), 1.0),
        chaos_max_delay_ms=max(_float("CHAOS_MAX_DELAY_MS", 0.0), 0.0),
    )
