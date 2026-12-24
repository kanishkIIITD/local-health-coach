"""Timestamp parsing and timezone-safe local date helpers."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_MIDNIGHT_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T00:00:00(?:\.0+)?Z$")
_TAKEOUT_ZIP_TS_RE = re.compile(r"takeout-(\d{8}T\d{6}Z)", re.IGNORECASE)
_DMY_FOLDER_RE = re.compile(r"^(\d{2})-(\d{2})-(\d{2})$")


def parse_utc_timestamp(raw: str | None) -> datetime | None:
    """Parse an ISO-8601 UTC (or offset-aware) timestamp into a UTC datetime.

    Returns None for blanks or Unix epoch sentinel (1970-01-01T00:00:00Z).
    """
    if not raw:
        return None
    text = raw.strip()
    if not text or text.startswith("1970-01-01"):
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        # Handle legacy Fitbit JSON format: "10/22/26 18:45:00" or "2026-10-22 18:45:00"
        for fmt in ("%m/%d/%y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
            try:
                dt = datetime.strptime(raw.strip(), fmt)
                return dt.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_local_date(raw: str | None, tz: ZoneInfo) -> str | None:
    """Convert a UTC timestamp string to a local YYYY-MM-DD date string."""
    dt_utc = parse_utc_timestamp(raw)
    if dt_utc is None:
        return None
    return dt_utc.astimezone(tz).date().isoformat()


def parse_daily_summary_date(raw: str | None) -> str | None:
    """Extract literal YYYY-MM-DD for date-only or midnight-UTC daily summary rows.

    Daily summaries like `2026-10-23T00:00:00Z` represent a calendar day label;
    preserving the literal date prevents shifting backward in negative UTC offsets.
    """
    if not raw:
        return None
    text = raw.strip()
    if not text or text.startswith("1970-01-01"):
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    if _MIDNIGHT_UTC_RE.match(text):
        return text[:10]
    match = _ISO_DATE_RE.match(text)
    if match:
        return match.group(1)
    # Legacy Fitbit mm/dd/yy
    for fmt in ("%m/%d/%y %H:%M:%S", "%m/%d/%y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_sleep_wake_date(end_raw: str | None, date_of_sleep: str | None, tz: ZoneInfo) -> str | None:
    """Assign a sleep session consistently by its wake-up local date."""
    if end_raw:
        text = end_raw.strip()
        # Legacy Fitbit `endTime` is often naive local time (no Z/offset)
        if text and not text.endswith("Z") and "+" not in text[10:] and "-" not in text[10:]:
            match = _ISO_DATE_RE.match(text)
            if match:
                return match.group(1)
        local_date = to_local_date(text, tz)
        if local_date:
            return local_date
    return parse_daily_summary_date(date_of_sleep)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def extract_export_sort_key(path: Path) -> tuple[int, str, str]:
    """Derive a chronological sort key so older Takeouts are processed before newer ones."""
    full_str = str(path)
    zip_match = _TAKEOUT_ZIP_TS_RE.search(full_str)
    if zip_match:
        return (0, zip_match.group(1), path.name.lower())

    for part in path.parts:
        dmy = _DMY_FOLDER_RE.match(part)
        if dmy:
            dd, mm, yy = dmy.groups()
            iso = f"20{yy}{mm}{dd}T000000Z"
            return (0, iso, path.name.lower())

    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    except OSError:
        mtime = "99999999T999999Z"
    return (1, mtime, path.name.lower())
