"""SQLite schema DDL and connection management for coach.db."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS daily_biometrics (
    date                TEXT PRIMARY KEY,
    rhr                 REAL,
    hrv                 REAL,
    sleep_mins          INTEGER,
    deep_mins           INTEGER,
    rem_mins            INTEGER,
    steps               INTEGER,
    active_zone_mins    INTEGER,
    sleep_score         REAL,
    readiness_score     INTEGER,
    acwr_ratio          REAL,
    spo2_pct            REAL,
    resp_rate_bpm       REAL,
    skin_temp_c         REAL,
    weight_kg           REAL,
    rhr_7d_avg          REAL,
    rhr_28d_avg         REAL,
    hrv_7d_avg          REAL,
    hrv_28d_avg         REAL,
    sleep_7d_avg        REAL,
    source              TEXT NOT NULL CHECK (source IN ('takeout', 'manual')),
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS training_plans (
    plan_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    date                TEXT NOT NULL,
    type                TEXT NOT NULL CHECK (type IN ('workout', 'walk', 'recovery', 'mobility')),
    title               TEXT NOT NULL,
    details_json        TEXT NOT NULL,
    target_rpe          REAL CHECK (target_rpe IS NULL OR (target_rpe >= 1 AND target_rpe <= 10)),
    status              TEXT NOT NULL DEFAULT 'planned'
                        CHECK (status IN ('planned', 'done', 'modified', 'skipped')),
    created_at          TEXT NOT NULL,
    UNIQUE (date, type, title)
);
CREATE INDEX IF NOT EXISTS idx_training_plans_date_status ON training_plans(date, status);

CREATE TABLE IF NOT EXISTS session_logs (
    log_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id             INTEGER REFERENCES training_plans(plan_id) ON DELETE SET NULL,
    date                TEXT NOT NULL,
    type                TEXT NOT NULL CHECK (type IN ('workout', 'walk', 'recovery', 'mobility')),
    actual_details_json TEXT NOT NULL,
    session_rpe         INTEGER NOT NULL CHECK (session_rpe BETWEEN 1 AND 10),
    duration_mins       INTEGER NOT NULL CHECK (duration_mins > 0),
    immediate_notes     TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_logs_date ON session_logs(date);
CREATE INDEX IF NOT EXISTS idx_session_logs_plan ON session_logs(plan_id);

CREATE TABLE IF NOT EXISTS delayed_checkins (
    checkin_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date                TEXT NOT NULL,
    linked_log_id       INTEGER REFERENCES session_logs(log_id) ON DELETE SET NULL,
    hours_post          INTEGER CHECK (hours_post IS NULL OR (hours_post >= 0 AND hours_post <= 168)),
    fatigue             INTEGER NOT NULL CHECK (fatigue BETWEEN 1 AND 5),
    soreness            INTEGER NOT NULL CHECK (soreness BETWEEN 1 AND 5),
    pain_score          INTEGER NOT NULL CHECK (pain_score BETWEEN 0 AND 10),
    affected_area       TEXT,
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_delayed_checkins_date ON delayed_checkins(date);
CREATE INDEX IF NOT EXISTS idx_delayed_checkins_log ON delayed_checkins(linked_log_id);

CREATE TABLE IF NOT EXISTS active_issues (
    issue_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    area                TEXT NOT NULL UNIQUE COLLATE NOCASE,
    status              TEXT NOT NULL CHECK (status IN ('active', 'monitoring', 'resolved')),
    severity            INTEGER NOT NULL CHECK (severity BETWEEN 0 AND 10),
    triggers            TEXT NOT NULL DEFAULT '',
    safe_modifications  TEXT NOT NULL DEFAULT '',
    notes               TEXT NOT NULL DEFAULT '',
    last_updated        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_active_issues_status ON active_issues(status);

CREATE TABLE IF NOT EXISTS athlete_profile (
    key                 TEXT PRIMARY KEY,
    value_json          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imported_workouts (
    workout_key         TEXT PRIMARY KEY,
    date                TEXT NOT NULL,
    interval_start_utc  TEXT NOT NULL,
    interval_end_utc    TEXT,
    duration_mins       INTEGER,
    workout_name        TEXT NOT NULL,
    workout_type        TEXT,
    source              TEXT,
    steps               INTEGER,
    distance_m          REAL,
    calories_kcal       REAL,
    avg_hr              REAL,
    cardio_load         REAL,
    active_zone_mins    INTEGER,
    rpe                 REAL,
    total_weight_kg     REAL,
    segments_json       TEXT NOT NULL DEFAULT '[]',
    imported_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_imported_workouts_date ON imported_workouts(date);

CREATE TABLE IF NOT EXISTS etl_runs (
    run_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at          TEXT NOT NULL,
    finished_at         TEXT NOT NULL,
    takeouts_scanned    INTEGER NOT NULL,
    min_date            TEXT,
    max_date            TEXT,
    rows_upserted       INTEGER NOT NULL,
    skipped_files       INTEGER NOT NULL,
    unrecognized_json   TEXT NOT NULL DEFAULT '[]'
);
"""


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Open a configured SQLite connection with foreign keys and WAL mode enabled."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(db_path: Path) -> sqlite3.Connection:
    """Initialize all tables and indexes idempotently and return the open connection."""
    conn = get_connection(db_path)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn
