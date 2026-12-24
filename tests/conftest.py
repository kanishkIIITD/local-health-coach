"""Shared pytest fixtures for health coach ETL and MCP tests."""

from __future__ import annotations

import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.db.schema import init_db
from src.db.seed_profile import seed_profile

IST = ZoneInfo("Asia/Kolkata")
PROFILE_PATH = Path(__file__).resolve().parent.parent / "ATHLETE_PROFILE.example.md"


@pytest.fixture
def temp_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "coach.db"
    conn = init_db(db_path)
    seed_profile(conn, PROFILE_PATH)
    conn.close()
    return db_path


def write_zip_entries(zip_path: Path, entries: dict[str, str]) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return zip_path
