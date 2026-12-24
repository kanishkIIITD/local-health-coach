# Local Personal Health & Fitness Coach — Architecture Plan

> **Phase 0 Deliverable — Updated with `User*` Sample Schema & Review Answers**
> Derived solely from `data/sample_schema/` (73 unique relative paths across 3 monthly sample snapshots), `ATHLETE_PROFILE.md`, and local environment checks. `data/takeouts/` was **not** read.

---

## 1. Environment & Tooling Findings

| Item | Verified Status |
|---|---|
| OS | Windows 11 (native PowerShell / `pwsh`) |
| Python | `Python 3.11.9` (`tzdata` package required on Windows for `zoneinfo.ZoneInfo("Asia/Kolkata")`) |
| `uv` | Not found on `PATH` — confirmed: use `python -m venv .venv` + `pip` |
| `llama-server` | Auto-detected from `PATH` or `LLAMA_SERVER_PATH` in `.env` |
| Gemma 4 26B-A4B GGUF | Configured via `GEMMA4_MODEL_PATH` in `.env` |
| Qwen3.6-35B-A3B GGUF | Configured via `QWEN36_MODEL_PATH` in `.env` |
| Hermes CLI | Native Windows install (`%LOCALAPPDATA%\hermes\bin\hermes.exe`) |
| `~/.hermes/config.yaml` | Not touched; integration files will be staged in `hermes/` for manual merge |

---

## 2. `data/sample_schema/` Audit

### 2.1 Folder Layouts & Structural Patterns
All 3 sample exports use the **newer `Google Health/` CSV format**. No legacy `Fitbit/Global Export Data/` biometric JSONs exist in `sample_schema/` (the `.json` files in `Device Events_GoogleData/` are pure PMIC/battery/charger firmware logs).

1. **Variable nesting depth:**
   - `23-10-26\Takeout\Google Health\...` (directly under `Takeout\`)
   - `23-11-26\takeout-20261123T090354Z-1-001\Takeout\Google Health\...`
   - `23-12-26\takeout-20261223T085719Z-1-001\Takeout\Google Health\...`
   - **ETL rule:** Discover files by locating the `Takeout/Google Health/` anchor (or legacy `Takeout/Fitbit/Global Export Data/`) recursively inside both extracted folders and `.zip` archives.
2. **Date-sharded filenames:**
   - Metric folders can contain multiple date-stamped CSVs (e.g., `steps_2026-07-01.csv`, `weather_forecast_2026-10-01.csv` & `weather_forecast_2026-11-01.csv`, `breathing_quality_2026-12-01.csv`, `speed_2026-11-18.csv`).
   - **ETL rule:** Always glob **all** `*.csv` files within each metric subdirectory rather than hardcoding filenames.
3. **Cumulative exports with retroactive revisions:**
   - Confirmed: `daily_resting_heart_rate.csv` for `2026-10-23` reported `69.02` in `23-10-26` and was revised to `68.8` in `23-12-26`.
   - **ETL rule:** Sort Takeout archives/folders **oldest → newest** (by embedded `takeout-YYYYMMDDTHHMMSSZ` timestamp or folder `DD-MM-YY` date, falling back to mtime) so newer snapshots cleanly overwrite revised values via `UPSERT`.
4. **Confirmed schema drift across Oct → Nov → Dec (4 files):**
   - `CoachingContextHistory.csv`: 8 cols (Oct/Nov) → 10 cols (Dec: adds `start_utc_offset_minutes`, `end_utc_offset_minutes`).
   - `Calories In Heart Rate Zone\*.csv`: 4 cols (Oct/Nov) → 5 cols (Dec: adds `heart rate zone number`).
   - `Daily Heart Rate Zones\*.csv`: 3 cols (Oct/Nov) → 4 cols (Dec: adds `heart_rate_zones_v2`).
   - `Time In Heart Rate Zone\*.csv`: 3 cols (Oct/Nov) → 4 cols (Dec: adds `heart rate zone number`).
   - **ETL rule:** Parse exclusively with `csv.DictReader` keyed by header name (case-normalized/trimmed); never rely on positional column indices.
5. **Multiple `data source` providers within the same export:**
   - `sample_schema` shows `Fitbit Air`, `Google Health App`, `Phone Health Kit`, and third-party Health Kit writers (`Bevel: AI Health Coach Health Kit` in `Hydration Log`).
   - **ETL rule (confirmed):** Deduplicate overlapping rows across Takeouts by `(timestamp_utc, metric, data_source)`. For intraday additive metrics (`steps`, `active_zone_minutes`), collapse multi-source conflicts at the exact same `(timestamp_utc)` via priority order: `Fitbit Air` > `Google Health App` > `Phone Health Kit` > other.
6. **Complete Sleep & Exercise Schemas Confirmed (Updated `sample_schema/`):**
   - The updated `sample_schema/` added 7 `User*` CSVs under `Health Fitness Data_GoogleData/`:
     - **`UserSleeps_*.csv`** (17 cols, consistent across Oct/Nov/Dec): `sleep_id`, `sleep_type` (`STAGES` / `CLASSIC`), `minutes_asleep`, `minutes_in_sleep_period`, `minutes_awake`, `start_utc_offset`, `sleep_start`, `end_utc_offset`, `sleep_end`, `sleep_last_updated`.
     - **`UserSleepStages_*.csv`** (11 cols, consistent): `sleep_id`, `sleep_stage_id`, `sleep_stage_type` (`AWAKE`/`DEEP`/`LIGHT`/`REM`), `sleep_stage_start`, `sleep_stage_end`, `sleep_stage_last_updated`.
     - **`UserSleepScores_*.csv`** (20 cols, consistent): `sleep_id`, `overall_score`, `duration_score`, `composition_score`, `revitalization_score`, `sleep_time_minutes`, `deep_sleep_minutes`, `rem_sleep_percent`, `resting_heart_rate`, `sleep_goal_minutes`, `restlessness_normalized`, `sleep_score_last_updated`.
     - **`UserExercises_*.csv`** (66 cols, consistent): `exercise_id`, `exercise_start`, `exercise_end`, `utc_offset`, `activity_name`, `log_type` (`AUTO_DETECTED`/`MANUAL`/`TRACKER`), `tracker_*`, `manually_logged_*`, `summary_*`, `deletion_reason`.
     - **`UserActivityProbabilities_*.csv`** (date-sharded per month: `_2026-10-22`, `_2026-10-28`, `_2026-11-27`) — high-frequency classifier output; explicitly ignored.
   - **No essential files are missing anymore.** Every core biometric (`rhr`, `hrv`, `sleep_mins`, `deep_mins`, `rem_mins`, `steps`, `active_zone_mins`) plus bonus enrichment metrics (`sleep_score`, `readiness_score`, `acwr_ratio`, `spo2_pct`, `resp_rate_bpm`, `skin_temp_c`, `weight_kg`) is now directly verified in `sample_schema/`.
   - **Critical quirk in `UserExercises`:** active, non-deleted exercises carry `deletion_reason = "UNSPECIFIED"`! Parser only skips rows where `deletion_reason.strip().upper() not in ("", "UNSPECIFIED", "DELETION_REASON_UNSPECIFIED")`. Also `summary_*` fields may be empty when `manually_logged_*` / `tracker_*` are populated, so coalesce `summary_*` → `tracker_*` → `manually_logged_*`.
   - **Critical quirk in `UserSleepScores`:** `duration_score`, `composition_score`, and `revitalization_score` emit `-2` when unavailable (treat `< 0` as `NULL`), and REM is reported as `rem_sleep_percent` (`rem_mins = round(sleep_time_minutes * rem_sleep_percent / 100)`).
7. **Other Notable Quirks:**
   - `Stress Score.csv`: empty in Oct; 1 row in Nov with `STATUS=READY_PREMIUM_NOT_CONSENTED` and zeroed component points; absent in Dec.
   - `Glucose 200706.csv`: contains literal `no data` (not a CSV header!). Parser must guard against empty/`no data` files.
   - Calibration sentinels: `daily_sleep_temperature_derivations.csv` uses literal `NaN`; `daily_oxygen_saturation.csv` emits `0.0` for `baseline percentage`/`standard deviation percentage` during the first 7 days. Coerce `""`, `"NaN"`, `"null"` → `None` (`SQL NULL`) and treat SpO2 baseline `0.0` as `None`.
   - `WorkoutSummariesAndRounds.csv`: denormalized join table (multiple rows per `interval_start` across rounds/segments/sets). Deduplicate by `(interval_start, workout_name)` when summarizing sessions.
   - `ATHLETE_PROFILE.md` (gitignored; copy from `ATHLETE_PROFILE.example.md`) seeds the athlete's monitored load sensitivities into `active_issues`.

### 2.2 Timestamp Formats Found
| Format | Example | Where Found | Handling Rule |
|---|---|---|---|
| ISO-8601 UTC (`Z`) | `2026-10-22T12:18:00Z` | Intraday CSVs, workouts, Device Events | Parse as UTC → convert to `ATHLETE_TIMEZONE` (`Asia/Kolkata`) → take local `.date()` |
| ISO-8601 UTC + fractional seconds | `2026-07-24T13:46:10.423812Z` | `steps`, `distance`, `active_energy_burned`, `weight`, `height`, `weather_forecast` | Same as above (`datetime.fromisoformat` with `Z`→`+00:00`) |
| Date-only string | `2026-10-29`, `2026-11-04` | `daily_readiness`, `cardio_acute_chronic_workload_ratio`, `cardio_load_observed_interval`, `general_*` | Keep literal `YYYY-MM-DD` (already a calendar day) |
| Midnight UTC daily summary | `2026-10-23T00:00:00Z` | `daily_resting_heart_rate`, `daily_heart_rate_variability`, `daily_oxygen_saturation`, `daily_respiratory_rate`, `daily_sleep_temperature_derivations`, `daily_heart_rate_zones` | **Preserve literal `YYYY-MM-DD`** (avoids shifting back 1 day in negative-offset timezones; identical date for `Asia/Kolkata`) |
| Naive local/unspecified timestamp | `2026-10-25T00:00:00`, `2026-10-25T03:11:57.159` | `Stress Score.csv`, `*_civil_time` | Interpret as local date directly |
| Epoch sentinel / Range string | `1970-01-01T00:00:00Z` / `2026-11-23T00:00:00Z - 2026-11-30T00:00:00Z` | `LabsSurveyAnswerRecords.csv` / `WeeklyFitnessPlans`, `GoalSettingsHistory` | Ignore epoch sentinel; skip non-metric plan exports |

### 2.3 Unit Conventions & Anomalies
| Metric / File | Column Name | Observed Values | True Unit / Normalization |
|---|---|---|---|
| `distance_*.csv` (`Phone Health Kit`) | `distance` | `7.13` (9 steps), `20.90` (26 steps) | **Meters** (~0.79 m/step; store as meters) |
| `live_pace_*.csv` | `distance millimeters`, `altitude gain millimeters` | `310`, `450`, `690`, `950` | **Millimeters** (÷ 1000 → m) |
| `height.csv` | `height millimeters` | e.g., `1750` | **Millimeters** (÷ 10 → 175.0 cm) |
| `weight.csv` | `weight grams` | e.g., `75000` | **Grams** (÷ 1000 → 75.0 kg) |
| `speed_*.csv` | `speed` | `3.19`–`9.39` | Unlabeled unit (likely km/h walking speed with occasional GPS spike; **not** used in core metrics) |
| `hydration_log_*.csv` | `amount consumed` | `3500.0 MILLILITER` | Embedded value + unit string |
| `oxygen_saturation_*.csv` (intraday) | `oxygen saturation percentage` | `50.0`, `81.8`, `87.7` | Noisy spot readings — **ignore**; use `daily_oxygen_saturation.csv` (`97.1%`) if optional enrichment enabled |
| `respiratory_rate_sleep_summary_*.csv` | `* - milli breaths per minute` | `12.2`, `11.2`, `12.0` | **Label bug in Google export:** values are actually **breaths/min**, not milli-breaths! |
| `body_temperature_*.csv` / `daily_sleep_temperature_derivations.csv` | `temperature celsius` / `nightly temperature celsius` | `31.8`–`33.2` | Wrist **skin** temperature (°C), NOT core body temperature |
| `WorkoutSummariesAndRounds.csv` | `avg_ground_contact_time_duration_micro_sec` | empty in mobility row | Microseconds (÷ 1000 → ms) |
| `CoachWorkouts.csv` / `SavedWorkouts.csv` | `*_micro_sec` / `METRIC_TYPE_DURATION_MILLISECONDS` | `60000` | Microseconds / milliseconds |

---

## 3. Exact File-to-Table Mapping (ETL Parser)

### 3.1 Core Ingested Files → `daily_biometrics`
| Source File Pattern (relative to `Takeout/`) | Target Column(s) | Aggregation / Keying |
|---|---|---|
| `Google Health/Physical Activity_GoogleData/Daily Resting Heart Rate/*.csv` | `daily_biometrics.rhr` (`beats per minute`) | Daily value; literal `YYYY-MM-DD` key; latest export wins |
| `Google Health/Physical Activity_GoogleData/Daily Heart Rate Variability/*.csv` | `daily_biometrics.hrv` (`average heart rate variability milliseconds`) | Daily value; literal `YYYY-MM-DD` key; latest export wins |
| `Google Health/Physical Activity_GoogleData/Steps/*.csv` | `daily_biometrics.steps` (`steps`, int) | Intraday UTC → local date (`Asia/Kolkata`); dedup `(timestamp_utc, data_source)` + source priority on exact timestamp collision; daily `SUM` |
| `Google Health/Physical Activity_GoogleData/Active Zone Minutes/*.csv` | `daily_biometrics.active_zone_mins` (`total minutes`, int) | Intraday UTC → local date (`Asia/Kolkata`); dedup `(timestamp_utc, data_source)` + source priority; daily `SUM` (never row count, since Cardio/Peak may log `2`) |
| `Google Health/Health Fitness Data_GoogleData/UserSleeps*.csv` | `daily_biometrics.sleep_mins` (`minutes_asleep`) | Deduplicate by `sleep_id` (latest `sleep_last_updated`); assign to **wake-up local date** (`sleep_end` UTC → `ATHLETE_TIMEZONE`); sum unique `sleep_id`s waking on same local date |
| `Google Health/Health Fitness Data_GoogleData/UserSleepScores*.csv` | `daily_biometrics.sleep_score`, `deep_mins` (`deep_sleep_minutes`), `rem_mins` (`round(sleep_time_minutes * rem_sleep_percent / 100)`) | Deduplicate by `sleep_id` (latest `sleep_score_last_updated`); ignore negative sentinels (`-2` → `NULL`); primary source for `deep_mins`/`rem_mins`/`sleep_score` |
| `Google Health/Health Fitness Data_GoogleData/UserSleepStages*.csv` | `daily_biometrics.deep_mins`, `rem_mins` (fallback when no `UserSleepScores` row exists for a `STAGES` `sleep_id`) | Deduplicate by `sleep_stage_id`; sum `(sleep_stage_end - sleep_stage_start)` for `DEEP` and `REM` joined by `sleep_id` |
| *(Legacy fallback)* `Fitbit/Global Export Data/sleep-*.json` | `sleep_mins`, `deep_mins`, `rem_mins` | Assigned by `endTime` converted to local date (fallback `dateOfSleep`); `minutesAsleep`, `levels.summary.deep.minutes`, `levels.summary.rem.minutes` |
| *(Legacy fallback)* `Fitbit/Global Export Data/resting_heart_rate-*.json` | `rhr` | `value.restingHeartRate` by `dateTime` |
| *(Legacy fallback)* `Fitbit/Global Export Data/steps-*.json` | `steps` | Intraday UTC → local date `SUM` |
| *(Legacy fallback)* `Fitbit/Global Export Data/heart_rate_variability-*.csv` or `Daily Heart Rate Variability Summary*.csv` | `hrv` | `rmssd` by date |

### 3.2 Enrichment Files (Confirmed — Added to Schema)
| Source File Pattern | Target Column / Table | Notes |
|---|---|---|
| `Daily Readiness/*.csv` | `daily_biometrics.readiness_score` (`score`, nullable int) | Direct Fitbit/Google readiness 0–100; very useful context for coaching |
| `Cardio Acute Chronic Workload Ratio/*.csv` | `daily_biometrics.acwr_ratio` (`ratio`, nullable float) | Google's precomputed ACWR |
| `Daily Oxygen Saturation/*.csv` | `daily_biometrics.spo2_pct` (`average percentage`, nullable float) | Nightly SpO2 (`baseline 0.0` → ignored) |
| `Daily Respiratory Rate/*.csv` | `daily_biometrics.resp_rate_bpm` (`breaths per minute`, nullable float) | Clean nightly RR (avoids mislabeled summary file) |
| `Daily Sleep Temperature Derivations/*.csv` | `daily_biometrics.skin_temp_c` (`nightly temperature celsius`, nullable float) | Wrist skin temp (`NaN` → `NULL`) |
| `Weight/*.csv` | `daily_biometrics.weight_kg` (`weight grams / 1000.0`, nullable float) | Sparse (only 4 rows across 3 months); latest reading per local date |
| `Health Fitness Data_GoogleData/UserExercises*.csv` | `imported_workouts` | Deduplicated by `exercise_id` (skip only real deletions, NOT `"UNSPECIFIED"`); coalesce `summary_*` → `tracker_*` → `manually_logged_*` |
| `Health Fitness Data_GoogleData/WorkoutSummariesAndRounds.csv` | `imported_workouts` | Deduplicated by `(interval_start, workout_name)`; gives structured mobility/strength sessions with segment names |

### 3.3 Explicitly Ignored Files (Noisy / Metadata / Firmware / Non-Biometric)
- `Biometrics/Glucose 200706.csv` (`no data`)
- `Device Events_GoogleData/*.json` (charger/PMIC/SoC/temp hardware logs)
- `Email Notifications Settings_GoogleData/*`, `Paired Devices/*`, `Social_GoogleData/*`, `SURVEYS_GoogleData/*`
- `Health Fitness Data_GoogleData/`: `AppContentHistory_*.csv`, `CalibrationStatusForReadinessAndLoad.csv`, `CoachingContextHistory.csv`, `CoachWorkouts.csv`, `GoalSettingsHistory.csv`, `LabsSurveyAnswerRecords.csv`, `MobileAppVersion.csv`, `SavedWorkouts.csv`, `TakeoutIrnAfibAlertWindows.csv`, `UserActivityProbabilities_*.csv`, `WeeklyFitnessPlans_*.csv`
- `Physical Activity_GoogleData/`: high-frequency/raw sensor streams (`Heart Rate`, `Heart Rate Variability`, `Micro Motion`, `Micro Stillness`, `Body Temperature`, `Oxygen Saturation`, `Breathing Quality`, `Live Pace`, `Speed`, `Calories`, `Calories In Heart Rate Zone`, `Time In Heart Rate Zone`, `Activity Level`, `Active Energy Burned`, `Active Minutes`, `Cardio Load`, `Cardio Load Observed Interval`, `Daily Heart Rate Zones`, `Distance`, `Floors`, `Height`, `Hydration Log`, `Nutrition Log`, `Respiratory Rate Sleep Summary`, `Sedentary Period`, `Swim Lengths Data`, `Weather Forecast`, `general_*`)
- `Stress Score/Stress Score.csv` (unconsented/empty in sample)

Any file **not** matched by Sections 3.1, 3.2, or 3.3 is printed under `unrecognized_files` in the ETL ingestion summary.

### 3.4 Rolling Metrics & Baselines (Pre-Computed in Python)
After all UPSERTs complete (inside the same transaction, skipped on `--dry-run`), `src/etl/rolling.py` recomputes rolling windows over sorted calendar dates in `daily_biometrics` using **trailing windows** (strictly `<= date`, ignoring `NULL`s, requiring a minimum valid count so early rows don't look artificially skewed: min 3 days for 7d avg, min 7 days for 28d avg):
- `rhr_7d_avg`, `rhr_28d_avg` (days `[d-6..d]` and `[d-27..d]`)
- `hrv_7d_avg`, `hrv_28d_avg`
- `sleep_7d_avg`
- `% deviations` (`(latest - baseline_28d) / baseline_28d * 100`) are computed in Python inside `get_coaching_brief` and `get_metric_trend` — **never** offloaded to the LLM.

---

## 4. SQLite Database Schema (`data/coach.db` via `src/db/schema.py`)

SQLite configuration on every connection: `PRAGMA foreign_keys = ON;`, `PRAGMA journal_mode = WAL;`, `PRAGMA busy_timeout = 5000;`.

### 4.1 Core Tables (Required)

```sql
CREATE TABLE IF NOT EXISTS daily_biometrics (
    date                TEXT PRIMARY KEY,              -- YYYY-MM-DD (local timezone)
    rhr                 REAL,                          -- bpm
    hrv                 REAL,                          -- ms (daily average RMSSD)
    sleep_mins          INTEGER,                       -- nullable (see §2.1 #6)
    deep_mins           INTEGER,
    rem_mins            INTEGER,
    steps               INTEGER,
    active_zone_mins    INTEGER,
    -- Enrichment columns (confirmed, nullable)
    sleep_score         REAL,                          -- 0-100 from UserSleepScores.overall_score
    readiness_score     INTEGER,
    acwr_ratio          REAL,
    spo2_pct            REAL,
    resp_rate_bpm       REAL,
    skin_temp_c         REAL,
    weight_kg           REAL,
    -- Pre-computed rolling metrics
    rhr_7d_avg          REAL,
    rhr_28d_avg         REAL,
    hrv_7d_avg          REAL,
    hrv_28d_avg         REAL,
    sleep_7d_avg        REAL,
    source              TEXT NOT NULL CHECK (source IN ('takeout', 'manual')),
    updated_at          TEXT NOT NULL                  -- ISO-8601 UTC
);

CREATE TABLE IF NOT EXISTS training_plans (
    plan_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    date                TEXT NOT NULL,                 -- YYYY-MM-DD
    type                TEXT NOT NULL CHECK (type IN ('workout', 'walk', 'recovery', 'mobility')),
    title               TEXT NOT NULL,
    details_json        TEXT NOT NULL,                 -- JSON object/array
    target_rpe          REAL CHECK (target_rpe IS NULL OR (target_rpe >= 1 AND target_rpe <= 10)),
    status              TEXT NOT NULL DEFAULT 'planned'
                        CHECK (status IN ('planned', 'done', 'modified', 'skipped')),
    created_at          TEXT NOT NULL,
    UNIQUE (date, type, title)                         -- idempotent weekly replanning
);
CREATE INDEX IF NOT EXISTS idx_training_plans_date_status ON training_plans(date, status);

CREATE TABLE IF NOT EXISTS session_logs (
    log_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id             INTEGER REFERENCES training_plans(plan_id) ON DELETE SET NULL,
    date                TEXT NOT NULL,                 -- YYYY-MM-DD
    type                TEXT NOT NULL CHECK (type IN ('workout', 'walk', 'recovery', 'mobility')),
    actual_details_json TEXT NOT NULL,                 -- JSON object
    session_rpe         INTEGER NOT NULL CHECK (session_rpe BETWEEN 1 AND 10),
    duration_mins       INTEGER NOT NULL CHECK (duration_mins > 0),
    immediate_notes     TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_logs_date ON session_logs(date);
CREATE INDEX IF NOT EXISTS idx_session_logs_plan ON session_logs(plan_id);

CREATE TABLE IF NOT EXISTS delayed_checkins (
    checkin_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date                TEXT NOT NULL,                 -- YYYY-MM-DD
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
    value_json          TEXT NOT NULL,                 -- JSON string/object/list
    updated_at          TEXT NOT NULL
);
```

### 4.2 Helper Tables (Confirmed)
```sql
CREATE TABLE IF NOT EXISTS imported_workouts (
    workout_key         TEXT PRIMARY KEY,              -- exercise_id or sha1(interval_start_utc|workout_name)
    date                TEXT NOT NULL,                 -- local YYYY-MM-DD
    interval_start_utc  TEXT NOT NULL,
    interval_end_utc    TEXT,
    duration_mins       INTEGER,
    workout_name        TEXT NOT NULL,
    workout_type        TEXT,
    source              TEXT,                          -- log_type / workout_summary_source
    steps               INTEGER,
    distance_m          REAL,
    calories_kcal       REAL,
    avg_hr              REAL,
    cardio_load         REAL,
    active_zone_mins    INTEGER,
    rpe                 REAL,
    total_weight_kg     REAL,
    segments_json       TEXT NOT NULL DEFAULT '[]',    -- compact unique segment names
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
```

### 4.3 Idempotency & Manual vs. Takeout Conflict Policy
- **Takeout → Takeout:** Always `UPSERT` (`COALESCE(excluded.col, daily_biometrics.col)` for each metric column so a partial Takeout never wipes an existing non-null value!). Takeouts processed oldest → newest so revised values overwrite earlier exports.
- **Manual → Takeout (later monthly import):** Takeout values overwrite manual values for every non-null field it provides and switch `source = 'takeout'`.
- **Manual entry (`log_morning_biometrics`) onto existing `takeout` row:** By default (`overwrite_takeout: bool = False`), fill **only `NULL` columns** on a `source='takeout'` row and leave existing Takeout measurements untouched (and preserve `source='takeout'`). Only overwrite if the caller explicitly sets `overwrite_takeout=True`.

### 4.4 Seeding from `ATHLETE_PROFILE.md`
A seeding routine (`src/db/seed_profile.py`, run idempotently by `init_db` / ETL) populates:
- `athlete_profile` keys: `timezone` (`"Asia/Kolkata"`), `wearable`, `goals`, `weekly_rhythm`, `equipment`, `activity_preferences`, `coaching_rules`, `raw_markdown_hash`.
- `active_issues` (only `INSERT OR IGNORE` so user-updated statuses/severities are never clobbered):
  - Seeded dynamically from the numbered items under `Persistent Load Sensitivities` in `ATHLETE_PROFILE.md` (status `monitoring`, severity `0`).

---

## 5. Local FastMCP Server (`src/mcp_server/server.py`)

### 5.1 Transport & Logging Guarantees
- **Transport:** `stdio` via `mcp.server.fastmcp.FastMCP("health-coach")`.
- **Stdout hygiene:** ZERO `print()` calls, ZERO stdout handlers. On module import, configure Python `logging` strictly to `logs/mcp_server.log` (rotating file handler) + optional `sys.stderr` handler at `WARNING`+. Disable any framework banners/rich output that could touch `stdout`.
- **Validation:** Pydantic v2 models (`ConfigDict(extra="forbid")`, strict ranges matching SQLite `CHECK`s, ISO `YYYY-MM-DD` date validation).
- **Token efficiency:** All tool responses are compact dicts (rounded floats to 1 decimal, omitted empty lists or terse keys) tailored for 64K local context.

### 5.2 Exact 7 Tool Signatures & Pydantic Models

```python
# --- Shared Types ---
SessionType = Literal["workout", "walk", "recovery", "mobility"]
PlanStatus = Literal["planned", "done", "modified", "skipped"]
IssueStatus = Literal["active", "monitoring", "resolved"]
MetricName = Literal["rhr", "hrv", "sleep_mins", "steps", "active_zone_mins"]

class PlanItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: date                                        # YYYY-MM-DD
    type: SessionType
    title: str = Field(min_length=1, max_length=120)
    details: dict[str, Any] | list[dict[str, Any]]    # exercises/sets/duration/notes
    target_rpe: float | None = Field(default=None, ge=1.0, le=10.0)
    status: PlanStatus = "planned"

class LogSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: date
    type: SessionType
    actual_details: dict[str, Any]
    session_rpe: int = Field(ge=1, le=10)
    duration_mins: int = Field(gt=0, le=720)
    immediate_notes: str = Field(default="", max_length=2000)
    plan_id: int | None = Field(default=None, gt=0)
    plan_status: Literal["done", "modified", "skipped"] = "done"

class DelayedCheckinInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: date
    fatigue: int = Field(ge=1, le=5)
    soreness: int = Field(ge=1, le=5)
    pain_score: int = Field(ge=0, le=10)
    notes: str = Field(default="", max_length=2000)
    linked_log_id: int | None = Field(default=None, gt=0)
    hours_post: int | None = Field(default=None, ge=0, le=168)
    affected_area: str | None = Field(default=None, max_length=120)

class UpsertIssueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    area: str = Field(min_length=1, max_length=120)
    status: IssueStatus
    severity: int = Field(ge=0, le=10)
    triggers: str = Field(default="", max_length=1000)
    safe_modifications: str = Field(default="", max_length=1000)
    notes: str = Field(default="", max_length=2000)

class MorningBiometricsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: date
    rhr: float | None = Field(default=None, ge=25, le=200)
    hrv: float | None = Field(default=None, ge=5, le=300)
    sleep_mins: int | None = Field(default=None, ge=0, le=1440)
    steps: int | None = Field(default=None, ge=0, le=200000)
    overwrite_takeout: bool = False
```

#### Tool Contracts
1. **`get_coaching_brief(days: int = 14) -> dict`** (`1 <= days <= 90`)
   - Returns:
     - `as_of`: latest biometric date + days since last data
     - `latest_vs_28d`: `{rhr, hrv, sleep_mins, sleep_score, steps, active_zone_mins, readiness_score, acwr_ratio}` each with `{val, avg_7d, avg_28d, pct_dev_vs_28d}` (where rolling averages exist)
     - `recent_sessions`: last `days` of `session_logs`, each paired with linked `delayed_checkins` (plus any unlinked check-ins in the window)
     - `upcoming_plans`: `training_plans` for `[today .. today+10d]` (plus overdue `planned` from last `days` if any)
     - `issues`: all rows in `active_issues` where `status IN ('active', 'monitoring')`
     - `profile`: compact summary (`timezone`, `goals`, `equipment`, `phase_gate_rule`)
     - `pending_checkins`: `session_logs` from 24–72h ago that have no linked `delayed_checkin` yet
     - `data_freshness`: warning string if latest takeout row is stale (>3 days) or `sleep_mins` is unavailable.
2. **`get_metric_trend(metric: MetricName, days: int = 30) -> dict`** (`7 <= days <= 365`)
   - Returns: `{metric, days, count, min, max, mean, latest, weekly: [{week_start, avg, min, max, n}], trend: 'up'|'down'|'flat'|'insufficient_data', pct_change_first_to_last_week}`.
3. **`save_plan_week(plans: list[PlanItem]) -> dict`** (`1 <= len(plans) <= 21`)
   - Upserts on `(date, type, title)` inside one transaction. Returns `{saved_count, plan_ids, date_range}`.
4. **`log_session(date, type, actual_details, session_rpe, duration_mins, immediate_notes, plan_id=None, plan_status="done") -> dict`**
   - Validates via `LogSessionInput`; verifies `plan_id` exists if supplied; inserts `session_logs` row and updates `training_plans.status = plan_status` atomically. Returns `{log_id, plan_id, updated_plan_status}`.
5. **`log_delayed_checkin(date, fatigue, soreness, pain_score, notes, linked_log_id=None, hours_post=None, affected_area=None) -> dict`**
   - Validates via `DelayedCheckinInput`; verifies `linked_log_id` exists if supplied; inserts row. Includes `flag: "pain_elevated"` when `pain_score >= 4` so the agent remembers to run `issue-triage`. Returns `{checkin_id, linked_log_id, flag}`.
6. **`upsert_issue(area, status, severity, triggers, safe_modifications, notes) -> dict`**
   - Validates via `UpsertIssueInput`; `INSERT ... ON CONFLICT(area) DO UPDATE`. Returns `{issue_id, area, status, severity, last_updated}`.
7. **`log_morning_biometrics(date, rhr=None, hrv=None, sleep_mins=None, steps=None, overwrite_takeout=False) -> dict`**
   - Validates via `MorningBiometricsInput` (requires at least one metric non-null); obeys manual-vs-takeout policy (§4.3); recomputes rolling averages for affected window (`[date .. date+28d]`). Returns `{date, source, updated_fields, skipped_takeout_fields}`.

---

## 6. Hermes Agent Integration Assets (`hermes/`)

All files are generated under `hermes/` — live `~/.hermes/config.yaml` is **never** modified automatically.

- **`hermes/mcp_config_snippet.yaml`**:
  - Uses literal single-quoted `<PATH_TO_REPO>` placeholders for `.venv\Scripts\python.exe`, `PYTHONPATH`, `COACH_DB_PATH`, and `LOG_DIR` with `ATHLETE_TIMEZONE`.
- **`hermes/skills/weekly-planning.md`**:
  - Calls `get_coaching_brief(days=14)` (and `get_metric_trend` if trend clarity is needed), enforces profile phase-gating rules, honors `active`/`monitoring` issues, balances outdoor walking / indoor strength / mobility / recovery around flexible readiness rhythm & listed equipment, saves via `save_plan_week`.
- **`hermes/skills/session-and-checkin-logging.md`**:
  - Distinguishes immediate post-session logging (`log_session`) vs. 24–48h delayed response check-in (`log_delayed_checkin`), links `plan_id` / `linked_log_id` when clear, explicitly avoids regenerating the entire weekly plan on routine logs.
- **`hermes/skills/issue-triage.md`**:
  - **Tier 1 (Medical Red Flags):** sharp/sudden pain, swelling, numbness/tingling, joint instability, or worsening pain at rest → pause aggravating loading immediately, log severity in `active_issues`, advise seeing a doctor or physiotherapist.
  - **Tier 2 (Mild Load-Related Stiffness/Soreness):** ask 2–3 targeted clarifying questions, apply conservative load/movement modifications, record/update via `upsert_issue`, and prompt/schedule a 24–48h delayed check-in.
- **`hermes/cron_examples.md`**:
  - Ready-to-run `hermes` cron commands/templates for: (1) Sunday weekly planning prompt, and (2) 48-hour post-session check-in reminder (checking `pending_checkins` via `get_coaching_brief`).

---

## 7. Windows PowerShell Scripts (`scripts/`)

1. **`scripts/start_gemma4.ps1`** — Reads `LLAMA_SERVER_PATH` / `GEMMA4_MODEL_PATH` from `.env` (or CLI params) and launches `llama-server.exe` with:
   `--n-cpu-moe 25 -ngl 99 --fit off -c 65536 -fa on -ctk q8_0 -ctv q8_0 -np 1 -t 6 -tb 12 --prio 2 --jinja --alias local-coach --host 127.0.0.1 --port 8080 --temp 1.0 --top-p 0.95 --top-k 64`
2. **`scripts/start_qwen36.ps1`** — Reads `LLAMA_SERVER_PATH` / `QWEN36_MODEL_PATH` from `.env` (or CLI params) and launches `llama-server.exe` with:
   `--n-cpu-moe 36 -ngl 99 --fit off -c 65536 -fa on -ctk q8_0 -ctv q8_0 -np 1 -t 6 -tb 12 --prio 2 --jinja --alias local-coach --host 127.0.0.1 --port 8080 --temp 0.7 --top-p 0.95 --top-k 20 --min-p 0.0 --reasoning-budget 4096 --reasoning-budget-message "\n\nConsidering the limited time by the user, I have to give the solution based on the thinking directly now."` (plus optional `-UseMtp` switch adding `--spec-type draft-mtp --spec-draft-n-max 2` when pointing to an MTP GGUF).
3. **`scripts/backup_db.ps1`** — Runs Python one-liner using `sqlite3.Connection.backup()` (safe online backup while WAL is active) into `data/backups/coach-YYYYMMDD-HHMMSS.db` with optional `-KeepLast` retention.
4. **`scripts/run_import.ps1`** — Activates/invokes `.venv\Scripts\python.exe -m src.etl.import_takeout --input data/takeouts` (supporting `-DryRun` passthrough).

---

## 8. File Tree to Be Created

```text
local-health-coach/
├── ARCHITECTURE_PLAN.md              # (this file)
├── ATHLETE_PROFILE.example.md        # (template; copy to gitignored ATHLETE_PROFILE.md)
├── .env.example                      # (template; copy to gitignored .env)
├── pyproject.toml                    # dependencies: mcp, pydantic>=2, python-dotenv, tzdata, pytest
├── src/
│   ├── __init__.py
│   ├── config.py                     # .env & default path/timezone settings
│   ├── db/
│   │   ├── __init__.py
│   │   ├── schema.py                 # DDL, WAL/FK connection helper, init_db()
│   │   └── seed_profile.py           # Idempotent seeding from ATHLETE_PROFILE.md
│   ├── etl/
│   │   ├── __init__.py
│   │   ├── timestamps.py             # UTC -> local tz, literal daily date & sleep wake-date helpers
│   │   ├── parsers.py                # Google Health CSV + legacy Fitbit JSON + optional Sleep parsers
│   │   ├── rolling.py                # 7d / 28d rolling avg & baseline deviation math
│   │   └── import_takeout.py         # CLI (--input, --dry-run), zip/folder discovery, upsert, summary
│   └── mcp_server/
│       ├── __init__.py
│       ├── models.py                 # Pydantic v2 input/output schemas
│       ├── service.py                # Pure DB operations behind the 7 tools (unit-testable)
│       └── server.py                 # FastMCP stdio entrypoint (zero stdout logging)
├── hermes/
│   ├── mcp_config_snippet.yaml
│   ├── cron_examples.md
│   └── skills/
│       ├── weekly-planning.md
│       ├── session-and-checkin-logging.md
│       └── issue-triage.md
├── scripts/
│   ├── start_gemma4.ps1
│   ├── start_qwen36.ps1
│   ├── backup_db.ps1
│   └── run_import.ps1
├── logs/                             # runtime logs (.gitkeep)
├── data/
│   ├── sample_schema/                # (existing)
│   ├── takeouts/                     # (existing, untouched during Phase 0)
│   └── backups/                      # created by backup_db.ps1
└── tests/
    ├── __init__.py
    ├── conftest.py                   # temp SQLite DB + synthetic Takeout fixtures
    ├── test_etl.py                   # tz boundary aggregation, cumulative revision, idempotent double-import, legacy JSON, --dry-run, schema drift, NaN/no data
    ├── test_mcp_tools.py             # all 7 tools (valid payloads, Pydantic rejections, manual-vs-takeout guard, FK checks)
    └── test_stdio_smoke.py           # subprocess stdio MCP initialize + list_tools + call_tool proving zero stray stdout bytes
```

---

## 9. Verification Plan (After Implementation)
1. `pytest -v` covering:
   - Timezone boundary test: `2026-10-22T18:45:00Z` maps to local date `2026-10-23` in `Asia/Kolkata`, while `2026-10-22T18:15:00Z` stays `2026-10-22`.
   - Daily summary literal-date test: `2026-10-23T00:00:00Z` stays `2026-10-23` even in negative UTC offsets.
   - Sleep wake-up date test (`UserSleeps` + `UserSleepScores` `rem_sleep_percent` + `-2` sentinel + `UserSleepStages` fallback + synthetic legacy Fitbit `sleep-*.json`).
   - `UserExercises` test (`deletion_reason="UNSPECIFIED"` kept, real deletion skipped, `summary_*` → `tracker_*` → `manually_logged_*` coalescing).
   - Schema-drift tolerance (Oct 8-col vs. Dec 10-col `CoachingContextHistory`, `no data`, `NaN` values, revised `rhr` in newer export).
   - Idempotent double-import (identical row counts & values after importing twice).
   - `--dry-run` writes zero rows and leaves DB untouched.
   - All 7 MCP tools happy-path + Pydantic validation rejections + `log_morning_biometrics` takeout-protection guard.
   - Subprocess `stdio` MCP handshake (`initialize` → `tools/list` → `tools/call get_coaching_brief`) asserting **every** line on `stdout` is valid JSON-RPC with zero stray log lines.
2. Live smoke test of `scripts/run_import.ps1 -DryRun` on `data/sample_schema/` to verify real-header parsing end-to-end without touching `data/takeouts/`.

---

## 10. Decisions Confirmed
1. **Sleep & Exercise schemas:** Updated `sample_schema/` now includes `UserSleeps`, `UserSleepStages`, `UserSleepScores`, `UserExercises`, and `UserActivityProbabilities` (73 unique relative paths). Nothing essential is missing.
2. **Enrichment columns & helper tables:** Approved — `sleep_score`, `readiness_score`, `acwr_ratio`, `spo2_pct`, `resp_rate_bpm`, `skin_temp_c`, `weight_kg` on `daily_biometrics`, plus `imported_workouts` and `etl_runs`.
3. **Profile seeding:** Sensitivities are seeded dynamically from `ATHLETE_PROFILE.md` (gitignored); `ATHLETE_PROFILE.example.md` provides a clean template for new clones.
4. **Multi-source priority:** Confirmed `Fitbit Air > Google Health App > Phone Health Kit > other`.
5. **Venv tooling:** Confirmed `python -m venv .venv` + `pip`.

Ready for final **"approved — proceed to Phase 1"** to begin implementation.
