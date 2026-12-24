"""Configuration loader for local paths and timezone settings."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load .env without overriding already-set process environment variables (e.g. from Hermes MCP config)
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _resolve_path(raw: str, default_rel: str) -> Path:
    value = raw.strip() if raw else default_rel
    path = Path(value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


@dataclass(frozen=True)
class Settings:
    project_root: Path
    timezone_name: str
    timezone: ZoneInfo
    db_path: Path
    takeouts_dir: Path
    profile_path: Path
    log_dir: Path


def get_settings() -> Settings:
    tz_name = os.getenv("ATHLETE_TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata"
    return Settings(
        project_root=PROJECT_ROOT,
        timezone_name=tz_name,
        timezone=ZoneInfo(tz_name),
        db_path=_resolve_path(os.getenv("COACH_DB_PATH", ""), "data/coach.db"),
        takeouts_dir=_resolve_path(os.getenv("TAKEOUTS_DIR", ""), "data/takeouts"),
        profile_path=_resolve_path(os.getenv("ATHLETE_PROFILE_PATH", ""), "ATHLETE_PROFILE.md"),
        log_dir=_resolve_path(os.getenv("LOG_DIR", ""), "logs"),
    )
