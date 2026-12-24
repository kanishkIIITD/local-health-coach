"""Schema-tolerant parsers for Google Health CSVs and legacy Fitbit JSON files."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any
from zoneinfo import ZoneInfo

from src.etl.timestamps import (
    parse_daily_summary_date,
    parse_sleep_wake_date,
    parse_utc_timestamp,
    to_local_date,
)

# Confirmed multi-source collision priority (higher wins exact same timestamp_utc)
SOURCE_PRIORITY: dict[str, int] = {
    "fitbit air": 3,
    "google health app": 2,
    "phone health kit": 1,
}

# Relative paths (lowercased, under `Google Health/`) explicitly ignored as noise/metadata
_IGNORED_PREFIXES = (
    "biometrics/",
    "device events_googledata/",
    "email notifications settings_googledata/",
    "paired devices/",
    "social_googledata/",
    "surveys_googledata/",
    "stress score/",
)

_IGNORED_HFD_PREFIXES = (
    "appcontenthistory",
    "calibrationstatusforreadinessandload",
    "coachingcontexthistory",
    "coachworkouts",
    "goalsettingshistory",
    "labssurveyanswerrecords",
    "mobileappversion",
    "savedworkouts",
    "takeoutirnafibalertwindows",
    "useractivityprobabilities",
    "weeklyfitnessplans",
)

_IGNORED_PA_FOLDERS = frozenset(
    {
        "active energy burned",
        "active minutes",
        "activity level",
        "body temperature",
        "breathing quality",
        "calories",
        "calories in heart rate zone",
        "cardio load",
        "cardio load observed interval",
        "daily heart rate zones",
        "distance",
        "floors",
        "heart rate",
        "heart rate variability",
        "height",
        "hydration log",
        "live pace",
        "micro motion",
        "micro stillness",
        "nutrition log",
        "oxygen saturation",
        "respiratory rate sleep summary",
        "sedentary period",
        "speed",
        "swim lengths data",
        "time in heart rate zone",
        "weather forecast",
        "general_bloodpressureassessment",
        "general_dailyinsulinresistance",
        "general_healthguardianmonthlysummary",
    }
)

_NO_DELETE_REASONS = frozenset({"", "UNSPECIFIED", "DELETION_REASON_UNSPECIFIED"})


def _norm_key(key: str) -> str:
    return key.strip().lower()


def _source_rank(source: str | None) -> int:
    if not source:
        return 0
    return SOURCE_PRIORITY.get(source.strip().lower(), 0)


def parse_float(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in {"nan", "null", "none", "n/a", "no data"}:
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    if math.isnan(val) or math.isinf(val):
        return None
    return val


def parse_int(raw: Any) -> int | None:
    val = parse_float(raw)
    if val is None:
        return None
    return int(round(val))


def _read_csv_dicts(raw_bytes: bytes) -> list[dict[str, str]]:
    """Decode UTF-8 (with optional BOM), guard against `no data`, return normalized dicts."""
    text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
    if not text or text.lower() == "no data":
        return []
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []
    rows: list[dict[str, str]] = []
    for row in reader:
        norm = {_norm_key(k): (v.strip() if isinstance(v, str) else "") for k, v in row.items() if k is not None}
        if any(norm.values()):
            rows.append(norm)
    return rows


def _extract_anchor_rel(posix_path: str) -> tuple[str | None, str]:
    """Return `(format_kind, rel_subpath_lowercased)` relative to Google Health or Fitbit root."""
    parts = PurePosixPath(posix_path.replace("\\", "/")).parts
    lower_parts = [p.lower() for p in parts]
    for i, part in enumerate(lower_parts):
        if part == "google health":
            return ("google_health", "/".join(parts[i + 1 :]))
        if part == "global export data" and i > 0 and lower_parts[i - 1] == "fitbit":
            return ("fitbit_legacy", "/".join(parts[i + 1 :]))
    return (None, posix_path)


def classify_file(posix_path: str) -> str:
    """Classify a Takeout member path as a parser handler key, `ignored`, or `unrecognized`."""
    kind, rel = _extract_anchor_rel(posix_path)
    if kind is None:
        return "ignored"
    rel_low = rel.lower()
    filename = PurePosixPath(rel_low).name

    if kind == "google_health":
        if not (filename.endswith(".csv") or filename.endswith(".json")):
            return "ignored"
        if any(rel_low.startswith(prefix) for prefix in _IGNORED_PREFIXES):
            return "ignored"
        if rel_low.startswith("health fitness data_googledata/") and filename.endswith(".csv"):
            if filename.startswith("usersleepscores"):
                return "gh_sleep_scores"
            if filename.startswith("usersleepstages"):
                return "gh_sleep_stages"
            if filename.startswith("usersleeps"):
                return "gh_sleeps"
            if filename.startswith("userexercises"):
                return "gh_user_exercises"
            if filename.startswith("workoutsummariesandrounds"):
                return "gh_workout_summaries"
            if any(filename.startswith(p) for p in _IGNORED_HFD_PREFIXES):
                return "ignored"
            return "unrecognized"
        if rel_low.startswith("physical activity_googledata/") and filename.endswith(".csv"):
            segments = rel_low.split("/")
            if len(segments) < 3:
                return "unrecognized"
            folder = segments[1]
            if folder == "daily resting heart rate":
                return "gh_daily_rhr"
            if folder == "daily heart rate variability":
                return "gh_daily_hrv"
            if folder == "steps":
                return "gh_steps"
            if folder == "active zone minutes":
                return "gh_azm"
            if folder == "daily readiness":
                return "gh_daily_readiness"
            if folder == "cardio acute chronic workload ratio":
                return "gh_acwr"
            if folder == "daily oxygen saturation":
                return "gh_daily_spo2"
            if folder == "daily respiratory rate":
                return "gh_daily_resp_rate"
            if folder == "daily sleep temperature derivations":
                return "gh_daily_skin_temp"
            if folder == "weight":
                return "gh_weight"
            if folder in _IGNORED_PA_FOLDERS:
                return "ignored"
            return "unrecognized"
        return "unrecognized"

    # Legacy Fitbit/Global Export Data/
    if re.fullmatch(r"sleep-\d{4}-\d{2}-\d{2}\.json", filename) or (
        filename.startswith("sleep-") and filename.endswith(".json")
    ):
        return "fb_sleep"
    if filename.startswith("resting_heart_rate-") and filename.endswith(".json"):
        return "fb_rhr"
    if filename.startswith("steps-") and filename.endswith(".json"):
        return "fb_steps"
    if "heart rate variability summary" in filename and filename.endswith(".csv"):
        return "fb_hrv_csv"
    if filename.startswith("heart_rate_variability") and filename.endswith(".csv"):
        return "fb_hrv_csv"
    if filename.endswith((".json", ".csv")):
        return "ignored"
    return "ignored"


@dataclass
class SleepRecord:
    sleep_id: str
    wake_date: str
    last_updated: str
    sleep_type: str
    minutes_asleep: int | None
    start_dt: datetime | None = None
    end_dt: datetime | None = None
    algorithm_version: str = ""
    deep_mins: int | None = None
    rem_mins: int | None = None


def _sessions_overlap(a: SleepRecord, b: SleepRecord) -> bool:
    """Return True if two sleep records overlap by >50% of the shorter interval."""
    if a.start_dt is None or a.end_dt is None or b.start_dt is None or b.end_dt is None:
        return False
    overlap_sec = (min(a.end_dt, b.end_dt) - max(a.start_dt, b.start_dt)).total_seconds()
    if overlap_sec <= 0:
        return False
    shorter_sec = min((a.end_dt - a.start_dt).total_seconds(), (b.end_dt - b.start_dt).total_seconds())
    if shorter_sec <= 0:
        return False
    return (overlap_sec / shorter_sec) > 0.5


def _sleep_priority_key(rec: SleepRecord, has_score: bool) -> tuple[int, int, str, str, int]:
    """Higher tuple wins when two sleep_ids represent the same night."""
    type_rank = 2 if rec.sleep_type == "STAGES" else (1 if rec.sleep_type == "CLASSIC" else 0)
    return (
        1 if has_score else 0,
        type_rank,
        rec.algorithm_version,
        rec.last_updated,
        rec.minutes_asleep or 0,
    )


@dataclass
class SleepScoreRecord:
    sleep_id: str
    last_updated: str
    overall_score: float | None
    deep_mins: int | None
    rem_mins: int | None


@dataclass
class WorkoutRecord:
    workout_key: str
    date: str
    interval_start_utc: str
    interval_end_utc: str | None
    duration_mins: int | None
    workout_name: str
    workout_type: str | None
    source: str | None
    steps: int | None = None
    distance_m: float | None = None
    calories_kcal: float | None = None
    avg_hr: float | None = None
    cardio_load: float | None = None
    active_zone_mins: int | None = None
    rpe: float | None = None
    total_weight_kg: float | None = None
    segments: set[str] = field(default_factory=set)


@dataclass
class EtlAccumulator:
    """In-memory cross-takeout state that deduplicates before SQLite UPSERT."""

    # Daily scalar fields keyed by local YYYY-MM-DD
    daily: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Track latest weight timestamp per local date
    weight_latest_ts: dict[str, str] = field(default_factory=dict)
    # Intraday additive streams keyed by (timestamp_utc_iso, data_source) -> value
    steps_raw: dict[tuple[str, str], int] = field(default_factory=dict)
    azm_raw: dict[tuple[str, str], int] = field(default_factory=dict)
    # Sleep entities keyed by sleep_id
    sleeps: dict[str, SleepRecord] = field(default_factory=dict)
    sleep_scores: dict[str, SleepScoreRecord] = field(default_factory=dict)
    # Sleep stages keyed by sleep_stage_id -> (sleep_id, stage_type, duration_mins, last_updated)
    sleep_stages: dict[str, tuple[str, str, float, str]] = field(default_factory=dict)
    # Workouts keyed by workout_key
    workouts: dict[str, WorkoutRecord] = field(default_factory=dict)
    # Accounting
    skipped_files: int = 0
    processed_files: int = 0
    unrecognized_files: list[str] = field(default_factory=list)

    def _set_daily(self, d_str: str | None, field_name: str, value: Any) -> None:
        if d_str is None or value is None:
            return
        self.daily.setdefault(d_str, {})[field_name] = value

    def ingest_member(self, handler: str, posix_path: str, raw_bytes: bytes, tz: ZoneInfo) -> None:
        if handler == "ignored":
            self.skipped_files += 1
            return
        if handler == "unrecognized":
            if posix_path not in self.unrecognized_files:
                self.unrecognized_files.append(posix_path)
            return

        self.processed_files += 1
        if handler == "gh_daily_rhr":
            self._parse_gh_daily_rhr(raw_bytes)
        elif handler == "gh_daily_hrv":
            self._parse_gh_daily_hrv(raw_bytes)
        elif handler == "gh_steps":
            self._parse_gh_steps(raw_bytes)
        elif handler == "gh_azm":
            self._parse_gh_azm(raw_bytes)
        elif handler == "gh_sleeps":
            self._parse_gh_sleeps(raw_bytes, tz)
        elif handler == "gh_sleep_scores":
            self._parse_gh_sleep_scores(raw_bytes)
        elif handler == "gh_sleep_stages":
            self._parse_gh_sleep_stages(raw_bytes)
        elif handler == "gh_daily_readiness":
            self._parse_gh_daily_readiness(raw_bytes)
        elif handler == "gh_acwr":
            self._parse_gh_acwr(raw_bytes)
        elif handler == "gh_daily_spo2":
            self._parse_gh_daily_spo2(raw_bytes)
        elif handler == "gh_daily_resp_rate":
            self._parse_gh_daily_resp_rate(raw_bytes)
        elif handler == "gh_daily_skin_temp":
            self._parse_gh_daily_skin_temp(raw_bytes)
        elif handler == "gh_weight":
            self._parse_gh_weight(raw_bytes, tz)
        elif handler == "gh_user_exercises":
            self._parse_gh_user_exercises(raw_bytes, tz)
        elif handler == "gh_workout_summaries":
            self._parse_gh_workout_summaries(raw_bytes, tz)
        elif handler == "fb_sleep":
            self._parse_fb_sleep(raw_bytes, tz)
        elif handler == "fb_rhr":
            self._parse_fb_rhr(raw_bytes)
        elif handler == "fb_steps":
            self._parse_fb_steps(raw_bytes)
        elif handler == "fb_hrv_csv":
            self._parse_fb_hrv_csv(raw_bytes)

    def _parse_gh_daily_rhr(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp"))
            val = parse_float(row.get("beats per minute"))
            if val is not None and 25 <= val <= 200:
                self._set_daily(d_str, "rhr", round(val, 2))

    def _parse_gh_daily_hrv(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp"))
            val = parse_float(row.get("average heart rate variability milliseconds"))
            if val is not None and val > 0:
                self._set_daily(d_str, "hrv", round(val, 2))

    def _parse_gh_steps(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            dt_utc = parse_utc_timestamp(row.get("timestamp"))
            steps = parse_int(row.get("steps"))
            if dt_utc is None or steps is None or steps < 0:
                continue
            ts_key = dt_utc.isoformat()
            src = (row.get("data source") or "unknown").strip().lower()
            self.steps_raw[(ts_key, src)] = steps

    def _parse_gh_azm(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            dt_utc = parse_utc_timestamp(row.get("timestamp"))
            mins = parse_int(row.get("total minutes"))
            if dt_utc is None or mins is None or mins < 0:
                continue
            ts_key = dt_utc.isoformat()
            src = (row.get("data source") or "unknown").strip().lower()
            self.azm_raw[(ts_key, src)] = mins

    def _parse_gh_sleeps(self, raw_bytes: bytes, tz: ZoneInfo) -> None:
        for row in _read_csv_dicts(raw_bytes):
            sleep_id = row.get("sleep_id", "").strip()
            if not sleep_id:
                continue
            wake_date = parse_sleep_wake_date(row.get("sleep_end"), None, tz)
            if not wake_date:
                continue
            last_upd = row.get("sleep_last_updated") or row.get("sleep_created") or ""
            existing = self.sleeps.get(sleep_id)
            if existing and existing.last_updated > last_upd:
                continue
            mins_asleep = parse_int(row.get("minutes_asleep"))
            if mins_asleep is not None and mins_asleep < 0:
                mins_asleep = None
            self.sleeps[sleep_id] = SleepRecord(
                sleep_id=sleep_id,
                wake_date=wake_date,
                last_updated=last_upd,
                sleep_type=row.get("sleep_type", "").strip().upper(),
                minutes_asleep=mins_asleep,
                start_dt=parse_utc_timestamp(row.get("sleep_start")),
                end_dt=parse_utc_timestamp(row.get("sleep_end")),
                algorithm_version=row.get("algorithm_version", "").strip().lower(),
            )

    def _parse_gh_sleep_scores(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            sleep_id = row.get("sleep_id", "").strip()
            if not sleep_id:
                continue
            last_upd = row.get("sleep_score_last_updated") or row.get("sleep_score_created") or ""
            existing = self.sleep_scores.get(sleep_id)
            if existing and existing.last_updated > last_upd:
                continue
            overall = parse_float(row.get("overall_score"))
            if overall is not None and (overall < 0 or overall > 100):
                overall = None
            sleep_mins = parse_float(row.get("sleep_time_minutes"))
            if sleep_mins is not None and sleep_mins < 0:
                sleep_mins = None
            deep = parse_int(row.get("deep_sleep_minutes"))
            if deep is not None and deep < 0:
                deep = None
            rem_pct = parse_float(row.get("rem_sleep_percent"))
            rem_mins: int | None = None
            if sleep_mins is not None and rem_pct is not None and rem_pct >= 0:
                rem_mins = int(round(sleep_mins * rem_pct / 100.0))
            self.sleep_scores[sleep_id] = SleepScoreRecord(
                sleep_id=sleep_id,
                last_updated=last_upd,
                overall_score=round(overall, 1) if overall is not None else None,
                deep_mins=deep,
                rem_mins=rem_mins,
            )

    def _parse_gh_sleep_stages(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            sleep_id = row.get("sleep_id", "").strip()
            stage_id = row.get("sleep_stage_id", "").strip()
            stage_type = row.get("sleep_stage_type", "").strip().upper()
            if not sleep_id or not stage_id or stage_type not in {"DEEP", "REM", "LIGHT", "AWAKE"}:
                continue
            start_dt = parse_utc_timestamp(row.get("sleep_stage_start"))
            end_dt = parse_utc_timestamp(row.get("sleep_stage_end"))
            if start_dt is None or end_dt is None or end_dt <= start_dt:
                continue
            last_upd = row.get("sleep_stage_last_updated") or row.get("sleep_stage_created") or ""
            existing = self.sleep_stages.get(stage_id)
            if existing and existing[3] > last_upd:
                continue
            dur_mins = (end_dt - start_dt).total_seconds() / 60.0
            self.sleep_stages[stage_id] = (sleep_id, stage_type, dur_mins, last_upd)

    def _parse_gh_daily_readiness(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp"))
            score = parse_int(row.get("score"))
            if score is not None and 0 <= score <= 100:
                self._set_daily(d_str, "readiness_score", score)

    def _parse_gh_acwr(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp"))
            ratio = parse_float(row.get("ratio"))
            if ratio is not None and ratio >= 0:
                self._set_daily(d_str, "acwr_ratio", round(ratio, 3))

    def _parse_gh_daily_spo2(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp"))
            val = parse_float(row.get("average percentage"))
            if val is not None and 50.0 <= val <= 100.0:
                self._set_daily(d_str, "spo2_pct", round(val, 1))

    def _parse_gh_daily_resp_rate(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp"))
            val = parse_float(row.get("breaths per minute"))
            if val is not None and 4.0 <= val <= 60.0:
                self._set_daily(d_str, "resp_rate_bpm", round(val, 1))

    def _parse_gh_daily_skin_temp(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp"))
            val = parse_float(row.get("nightly temperature celsius"))
            if val is not None and 20.0 <= val <= 45.0:
                self._set_daily(d_str, "skin_temp_c", round(val, 2))

    def _parse_gh_weight(self, raw_bytes: bytes, tz: ZoneInfo) -> None:
        for row in _read_csv_dicts(raw_bytes):
            dt_utc = parse_utc_timestamp(row.get("timestamp"))
            grams = parse_float(row.get("weight grams"))
            if dt_utc is None or grams is None or grams <= 0:
                continue
            d_str = dt_utc.astimezone(tz).date().isoformat()
            ts_iso = dt_utc.isoformat()
            if ts_iso >= self.weight_latest_ts.get(d_str, ""):
                self.weight_latest_ts[d_str] = ts_iso
                self._set_daily(d_str, "weight_kg", round(grams / 1000.0, 2))

    def _parse_gh_user_exercises(self, raw_bytes: bytes, tz: ZoneInfo) -> None:
        for row in _read_csv_dicts(raw_bytes):
            deletion_reason = (row.get("deletion_reason") or "").strip().upper()
            if deletion_reason not in _NO_DELETE_REASONS:
                continue
            ex_id = row.get("exercise_id", "").strip()
            start_dt = parse_utc_timestamp(row.get("exercise_start"))
            if not ex_id or start_dt is None:
                continue
            end_dt = parse_utc_timestamp(row.get("exercise_end"))
            dur_mins = int(round((end_dt - start_dt).total_seconds() / 60.0)) if end_dt and end_dt > start_dt else None
            local_date = start_dt.astimezone(tz).date().isoformat()

            def _coalesce_num(*cols: str) -> float | None:
                for col in cols:
                    v = parse_float(row.get(col))
                    if v is not None:
                        return v
                return None

            steps_f = _coalesce_num("summary_steps", "tracker_total_steps", "manually_logged_total_steps")
            dist_mm = _coalesce_num("summary_distance_mm", "tracker_total_distance_mm", "manually_logged_total_distance_mm")
            cal_f = _coalesce_num("summary_calories_kcal", "tracker_total_calories", "manually_logged_total_calories")
            avg_hr = _coalesce_num("summary_avg_heart_rate", "tracker_avg_heart_rate")
            cardio_load = _coalesce_num("summary_cardio_load", "tracker_cardio_load")
            azm_f = _coalesce_num("summary_active_zone_minutes")

            workout_name = row.get("activity_name") or "Exercise"
            self.workouts[ex_id] = WorkoutRecord(
                workout_key=ex_id,
                date=local_date,
                interval_start_utc=start_dt.isoformat().replace("+00:00", "Z"),
                interval_end_utc=end_dt.isoformat().replace("+00:00", "Z") if end_dt else None,
                duration_mins=dur_mins,
                workout_name=workout_name,
                workout_type=row.get("activity_name") or None,
                source=row.get("log_type") or "GOOGLE_HEALTH",
                steps=int(round(steps_f)) if steps_f is not None else None,
                distance_m=round(dist_mm / 1000.0, 1) if dist_mm is not None else None,
                calories_kcal=round(cal_f, 1) if cal_f is not None else None,
                avg_hr=round(avg_hr, 1) if avg_hr is not None else None,
                cardio_load=round(cardio_load, 2) if cardio_load is not None else None,
                active_zone_mins=int(round(azm_f)) if azm_f is not None else None,
            )

    def _parse_gh_workout_summaries(self, raw_bytes: bytes, tz: ZoneInfo) -> None:
        for row in _read_csv_dicts(raw_bytes):
            start_dt = parse_utc_timestamp(row.get("interval_start"))
            name = (row.get("workout_name") or "").strip()
            if start_dt is None or not name:
                continue
            status = (row.get("workout_summary_status") or "").strip().upper()
            if status and "DELETED" in status:
                continue
            start_iso = start_dt.isoformat().replace("+00:00", "Z")
            w_key = hashlib.sha1(f"{start_iso}|{name}".encode("utf-8")).hexdigest()[:24]
            end_dt = parse_utc_timestamp(row.get("interval_end"))
            dur_mins = int(round((end_dt - start_dt).total_seconds() / 60.0)) if end_dt and end_dt > start_dt else None
            rec = self.workouts.get(w_key)
            if rec is None:
                rpe = parse_float(row.get("rate_perceived_exertion"))
                if rpe is not None and rpe <= 0:
                    rpe = None
                rec = WorkoutRecord(
                    workout_key=w_key,
                    date=start_dt.astimezone(tz).date().isoformat(),
                    interval_start_utc=start_iso,
                    interval_end_utc=end_dt.isoformat().replace("+00:00", "Z") if end_dt else None,
                    duration_mins=dur_mins,
                    workout_name=name,
                    workout_type=row.get("workout_summary_type") or None,
                    source=row.get("workout_summary_source") or "WORKOUT_SUMMARY",
                    rpe=rpe,
                    total_weight_kg=parse_float(row.get("total_weight_kg")),
                )
                self.workouts[w_key] = rec
            seg = (row.get("segment_name") or "").strip()
            if seg and seg.lower() != "rest":
                rec.segments.add(seg)

    def _parse_fb_sleep(self, raw_bytes: bytes, tz: ZoneInfo) -> None:
        try:
            payload = json.loads(raw_bytes.decode("utf-8-sig", errors="replace"))
        except json.JSONDecodeError:
            return
        if not isinstance(payload, list):
            return
        for item in payload:
            if not isinstance(item, dict):
                continue
            log_id = str(item.get("logId") or "").strip()
            if not log_id:
                continue
            wake_date = parse_sleep_wake_date(item.get("endTime"), item.get("dateOfSleep"), tz)
            if not wake_date:
                continue
            mins_asleep = parse_int(item.get("minutesAsleep"))
            summary = (item.get("levels") or {}).get("summary") or {}
            deep = parse_int((summary.get("deep") or {}).get("minutes"))
            rem = parse_int((summary.get("rem") or {}).get("minutes"))
            self.sleeps[f"fb_{log_id}"] = SleepRecord(
                sleep_id=f"fb_{log_id}",
                wake_date=wake_date,
                last_updated=str(item.get("endTime") or item.get("dateOfSleep") or ""),
                sleep_type=str(item.get("type") or "LEGACY").upper(),
                minutes_asleep=mins_asleep,
                deep_mins=deep,
                rem_mins=rem,
            )

    def _parse_fb_rhr(self, raw_bytes: bytes) -> None:
        try:
            payload = json.loads(raw_bytes.decode("utf-8-sig", errors="replace"))
        except json.JSONDecodeError:
            return
        if not isinstance(payload, list):
            return
        for item in payload:
            if not isinstance(item, dict):
                continue
            d_str = parse_daily_summary_date(item.get("dateTime"))
            rhr = parse_float((item.get("value") or {}).get("restingHeartRate"))
            if rhr is not None and 25 <= rhr <= 200:
                self._set_daily(d_str, "rhr", round(rhr, 2))

    def _parse_fb_steps(self, raw_bytes: bytes) -> None:
        try:
            payload = json.loads(raw_bytes.decode("utf-8-sig", errors="replace"))
        except json.JSONDecodeError:
            return
        if not isinstance(payload, list):
            return
        for item in payload:
            if not isinstance(item, dict):
                continue
            dt_utc = parse_utc_timestamp(item.get("dateTime"))
            steps = parse_int(item.get("value"))
            if dt_utc is None or steps is None or steps < 0:
                continue
            self.steps_raw[(dt_utc.isoformat(), "fitbit legacy")] = steps

    def _parse_fb_hrv_csv(self, raw_bytes: bytes) -> None:
        for row in _read_csv_dicts(raw_bytes):
            d_str = parse_daily_summary_date(row.get("timestamp") or row.get("date"))
            val = parse_float(row.get("rmssd"))
            if val is not None and val > 0:
                self._set_daily(d_str, "hrv", round(val, 2))

    def finalize_daily_rows(self, tz: ZoneInfo) -> dict[str, dict[str, Any]]:
        """Collapse multi-source intraday metrics and join sleeps/scores/stages by wake-up date."""
        merged: dict[str, dict[str, Any]] = {d: dict(vals) for d, vals in self.daily.items()}

        # 1. Collapse exact timestamp_utc collisions by SOURCE_PRIORITY, then sum per local date
        def _aggregate_intraday(raw_map: dict[tuple[str, str], int], target_field: str) -> None:
            best_by_ts: dict[str, tuple[int, str, int]] = {}
            for (ts_iso, src), val in raw_map.items():
                rank = _source_rank(src)
                prev = best_by_ts.get(ts_iso)
                if prev is None or (rank, src) > (prev[0], prev[1]):
                    best_by_ts[ts_iso] = (rank, src, val)
            totals_by_date: dict[str, int] = {}
            for ts_iso, (_, _, val) in best_by_ts.items():
                d_str = to_local_date(ts_iso, tz)
                if d_str:
                    totals_by_date[d_str] = totals_by_date.get(d_str, 0) + val
            for d_str, total in totals_by_date.items():
                merged.setdefault(d_str, {})[target_field] = total

        _aggregate_intraday(self.steps_raw, "steps")
        _aggregate_intraday(self.azm_raw, "active_zone_mins")

        # 2. Sum stage durations per sleep_id as fallback when UserSleepScores is absent
        stage_totals: dict[str, dict[str, float]] = {}
        for sleep_id, stage_type, dur_mins, _ in self.sleep_stages.values():
            if stage_type in ("DEEP", "REM"):
                stage_totals.setdefault(sleep_id, {"DEEP": 0.0, "REM": 0.0})[stage_type] += dur_mins

        # 3. Assign sleeps to wake-up local date; deduplicate overlapping duplicate sleep_ids
        #    (e.g., sleep_session_v1 vs v2 or STAGES vs CLASSIC covering the same night)
        #    while still summing genuine non-overlapping naps.
        sleeps_by_date: dict[str, list[SleepRecord]] = {}
        for rec in self.sleeps.values():
            sleeps_by_date.setdefault(rec.wake_date, []).append(rec)

        sleep_agg: dict[str, dict[str, Any]] = {}
        for d_str, recs in sleeps_by_date.items():
            ranked = sorted(
                recs,
                key=lambda r: _sleep_priority_key(r, r.sleep_id in self.sleep_scores),
                reverse=True,
            )
            accepted: list[SleepRecord] = []
            for rec in ranked:
                if any(_sessions_overlap(rec, kept) for kept in accepted):
                    continue
                accepted.append(rec)

            bucket = sleep_agg.setdefault(
                d_str,
                {
                    "sleep_mins": 0,
                    "has_sleep": False,
                    "deep_mins": 0,
                    "has_deep": False,
                    "rem_mins": 0,
                    "has_rem": False,
                    "best_score": None,
                    "best_score_dur": -1,
                },
            )
            for rec in accepted:
                s_id = rec.sleep_id
                if rec.minutes_asleep is not None:
                    bucket["sleep_mins"] += rec.minutes_asleep
                    bucket["has_sleep"] = True

                score_rec = self.sleep_scores.get(s_id)
                deep_val = rec.deep_mins
                rem_val = rec.rem_mins
                if score_rec is not None:
                    if score_rec.deep_mins is not None:
                        deep_val = score_rec.deep_mins
                    if score_rec.rem_mins is not None:
                        rem_val = score_rec.rem_mins
                    dur_ref = rec.minutes_asleep or 0
                    if score_rec.overall_score is not None and dur_ref >= bucket["best_score_dur"]:
                        bucket["best_score"] = score_rec.overall_score
                        bucket["best_score_dur"] = dur_ref

                stages = stage_totals.get(s_id)
                if deep_val is None and stages and stages["DEEP"] > 0:
                    deep_val = int(round(stages["DEEP"]))
                if rem_val is None and stages and stages["REM"] > 0:
                    rem_val = int(round(stages["REM"]))

                if deep_val is not None:
                    bucket["deep_mins"] += deep_val
                    bucket["has_deep"] = True
                if rem_val is not None:
                    bucket["rem_mins"] += rem_val
                    bucket["has_rem"] = True

        for d_str, bucket in sleep_agg.items():
            row = merged.setdefault(d_str, {})
            if bucket["has_sleep"]:
                row["sleep_mins"] = bucket["sleep_mins"]
            if bucket["has_deep"]:
                row["deep_mins"] = bucket["deep_mins"]
            if bucket["has_rem"]:
                row["rem_mins"] = bucket["rem_mins"]
            if bucket["best_score"] is not None:
                row["sleep_score"] = bucket["best_score"]

        return merged
