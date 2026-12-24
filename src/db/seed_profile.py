"""Idempotent seeding of athlete_profile and active_issues from ATHLETE_PROFILE.md."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _extract_sections(markdown: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current_heading = "_preamble"
    buffer: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("## "):
            sections[current_heading] = "\n".join(buffer).strip()
            current_heading = line[3:].strip()
            buffer = []
        else:
            buffer.append(line)
    sections[current_heading] = "\n".join(buffer).strip()
    return sections


def _parse_bullets(section_text: str) -> list[str]:
    items: list[str] = []
    for line in section_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- "):
            items.append(stripped[2:].strip())
    return items


def _parse_kv_bullets(section_text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in _parse_bullets(section_text):
        match = re.match(r"\*\*([^*:]+):\*\*\s*(.+)", item)
        if match:
            key = re.sub(r"[^a-z0-9]+", "_", match.group(1).strip().lower()).strip("_")
            value = match.group(2).strip().strip("`")
            result[key] = value
    return result


def _parse_issues(section_text: str) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in section_text.splitlines():
        header_match = re.match(r"^\d+\.\s+\*\*(.+?)\*\*\s*$", line.strip())
        if header_match:
            if current:
                issues.append(current)
            current = {
                "area": header_match.group(1).strip(),
                "status": "monitoring",
                "triggers": "",
                "focus": "",
            }
            continue
        if current is None:
            continue
        field_match = re.match(r"^-\s+\*\*([^*:]+):\*\*\s*(.+)$", line.strip())
        if field_match:
            label = field_match.group(1).strip().lower()
            val = field_match.group(2).strip().strip("`")
            if label == "status" and val in ("active", "monitoring", "resolved"):
                current["status"] = val
            elif "trigger" in label:
                current["triggers"] = val
            elif "focus" in label:
                current["focus"] = val
    if current:
        issues.append(current)
    return issues


def parse_athlete_profile(profile_path: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Parse ATHLETE_PROFILE.md into structured profile dict and initial issues list."""
    raw = profile_path.read_text(encoding="utf-8")
    sections = _extract_sections(raw)

    meta = _parse_kv_bullets(sections.get("Metadata", ""))
    tz_raw = meta.get("timezone", "Asia/Kolkata")
    tz_match = re.search(r"([A-Za-z]+/[A-Za-z0-9_+-]+)", tz_raw)
    timezone_name = tz_match.group(1) if tz_match else "Asia/Kolkata"

    profile: dict[str, Any] = {
        "timezone": timezone_name,
        "wearable": meta.get("wearable_data_source", "Google Fitbit Air"),
        "goals": _parse_kv_bullets(sections.get("Primary Goals", "")),
        "weekly_rhythm": _parse_bullets(sections.get("Weekly Schedule & Training Rhythm", "")),
        "equipment": _parse_bullets(sections.get("Available Equipment", "")),
        "activity_preferences": _parse_kv_bullets(sections.get("Activity Preferences", "")),
        "coaching_rules": _parse_kv_bullets(sections.get("Coaching & Progression Rules", "")),
        "raw_markdown_hash": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    }

    issues_section = ""
    for heading, body in sections.items():
        if "load sensitivities" in heading.lower() or "return-to-run" in heading.lower():
            issues_section = body
            break
    issues = _parse_issues(issues_section)
    return profile, issues


def seed_profile(conn: sqlite3.Connection, profile_path: Path) -> dict[str, int]:
    """Seed athlete_profile (upsert) and active_issues (INSERT OR IGNORE) idempotently."""
    if not profile_path.exists():
        return {"profile_keys": 0, "issues_inserted": 0}

    profile, issues = parse_athlete_profile(profile_path)
    now = _utc_now_iso()

    for key, value in profile.items():
        conn.execute(
            """
            INSERT INTO athlete_profile (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (key, json.dumps(value, ensure_ascii=False), now),
        )

    inserted = 0
    for issue in issues:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO active_issues
                (area, status, severity, triggers, safe_modifications, notes, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                issue["area"],
                issue["status"],
                0,
                issue["triggers"],
                "Avoid high-impact jogging/plyometrics until pain-free tolerance is established.",
                issue["focus"],
                now,
            ),
        )
        inserted += cursor.rowcount

    conn.commit()
    return {"profile_keys": len(profile), "issues_inserted": inserted}
