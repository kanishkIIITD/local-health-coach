# Local Health Coach

A 100% local, privacy-first personal health and fitness coach for Windows 11. It connects [Hermes Agent](https://github.com/NousResearch/hermes-agent) and local LLMs served via `llama.cpp` (`llama-server`) to a SQLite database fed by Google Health / Fitbit Takeout exports—exposed through a typed `stdio` FastMCP server.

All wearable data, injury notes, training logs, and model inference stay strictly on your machine.

## Architecture

```text
Google Health / Fitbit Takeout (ZIPs or folders)
        │
        ▼  src/etl/import_takeout.py  (idempotent, TZ-aware, pre-computed 7d/28d math)
   data/coach.db  (SQLite WAL + foreign keys)
        │
        ▼  src/mcp_server/server.py   (FastMCP stdio, 7 Pydantic-validated tools)
   Hermes Agent   (%LOCALAPPDATA%\hermes\  +  skills\health-coach\)
        │
        ▼  http://127.0.0.1:8080/v1   (alias: local-coach, 64K ctx)
   llama-server   (Gemma 4 26B-A4B primary coach / Qwen3.6-35B-A3B coding)
```

## Features

- **Idempotent Takeout ETL:** Handles both newer Google Health CSV exports (including schema drift across months, date-sharded files, and retroactive revisions) and legacy Fitbit JSON exports. Converts UTC timestamps to your local timezone before aggregating, assigns sleep by wake-up date, deduplicates overlapping duplicate `sleep_id`s (while still summing non-overlapping naps), resolves multi-source collisions (`Fitbit Air > Google Health App > Phone Health Kit > other`), and pre-computes 7-day / 28-day rolling averages.
- **SQLite Schema:** `daily_biometrics` (core + optional enrichment columns like `sleep_score`, `readiness_score`, `acwr_ratio`, `spo2_pct`, `resp_rate_bpm`, `skin_temp_c`, `weight_kg`), `training_plans`, `session_logs`, `delayed_checkins`, `active_issues`, `athlete_profile`, `imported_workouts`, and `etl_runs`.
- **7 Typed FastMCP Tools (zero `stdout` logging):**
  - `get_coaching_brief(days=14)` — compact summary: latest biometrics vs. 28d baseline, paired sessions + delayed check-ins, pending 24–72h check-ins, upcoming plans, active/monitoring issues, and profile rules.
  - `get_metric_trend(metric, days=30)` — weekly aggregates, min/max, and trend direction for `rhr`, `hrv`, `sleep_mins`, `steps`, or `active_zone_mins`.
  - `save_plan_week(plans)` — idempotent upsert of upcoming sessions.
  - `log_session(...)` — records a completed/modified session and updates linked `training_plans.status`.
  - `log_delayed_checkin(...)` — records 24–48h post-session fatigue/soreness/pain feedback (`flag: "pain_elevated"` when `pain_score >= 4`).
  - `upsert_issue(...)` — opens, updates, or resolves an issue in `active_issues`.
  - `log_morning_biometrics(...)` — manual daily entries between Takeouts without overwriting existing Takeout values unless `overwrite_takeout=true`.
- **Safety-First Coaching Skills:** Ready-to-merge Hermes skills for weekly planning, session vs. delayed check-in logging, and two-tier injury triage (medical red-flag escalation vs. conservative load modification).

## Prerequisites

- **Windows 11** with **PowerShell** and **Python 3.11+**
- **`llama.cpp`** (`llama-server.exe`) and local GGUF model(s)
- **[Hermes Agent](https://github.com/NousResearch/hermes-agent)** installed natively

## Quick Start

### 1. Clone & Set Up Python Virtual Environment

```powershell
git clone https://github.com/kanishkIIITD/local-health-coach.git
cd local-health-coach
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. Create Your Local `.env`

Copy `.env.example` to `.env` (gitignored) and set your timezone and local model paths:

```powershell
Copy-Item .env.example .env
```

Key variables in `.env`:
- `ATHLETE_TIMEZONE` — IANA timezone (e.g., `Asia/Kolkata`, `America/New_York`, `UTC`)
- `LLAMA_SERVER_PATH` — optional if `llama-server` is already on `PATH`
- `GEMMA4_MODEL_PATH` — path to your Gemma 4 GGUF
- `QWEN36_MODEL_PATH` — path to your Qwen3.6 GGUF

### 3. Create Your `ATHLETE_PROFILE.md` (Required!)

`ATHLETE_PROFILE.md` is **gitignored** so your personal goals, equipment, and injury history never leave your machine. Create yours from the template:

```powershell
Copy-Item ATHLETE_PROFILE.example.md ATHLETE_PROFILE.md
```

Edit `ATHLETE_PROFILE.md` with your real timezone, primary goals, schedule rhythm, available equipment, any load sensitivities to monitor, and progression rules. The ETL importer seeds `athlete_profile` and `active_issues` from this file (`INSERT OR IGNORE`, so later updates you make via chat are preserved).

### 4. Import Your Google Health / Fitbit Takeout Data

Place your Takeout `.zip` archives (or extracted folders) inside `data\takeouts\` (also gitignored), preview with `--dry-run`, then import:

```powershell
.\scripts\run_import.ps1 -DryRun
.\scripts\run_import.ps1
```

Re-running after adding a newer monthly Takeout is completely idempotent—revised values update cleanly and no duplicates are created.

### 5. Wire Into Hermes Agent

1. Copy the `mcp_servers:` block from [`hermes/mcp_config_snippet.yaml`](hermes/mcp_config_snippet.yaml) into your live Hermes config:
   - Windows: `%LOCALAPPDATA%\hermes\config.yaml`
   - macOS/Linux: `~/.hermes/config.yaml`
   - Replace `<PATH_TO_REPO>` with your actual repo folder path.
2. Copy the 3 coaching skills into `%LOCALAPPDATA%\hermes\skills\health-coach\<skill-name>\SKILL.md` (from `hermes/skills/`).
3. *(Optional)* Run `hermes tools` and disable unused toolsets (`browser`, `browser-use`, `computer_use`, `vision`, `tts`, `connections`, `code_execution`, `delegation`) to shrink prompt overhead and speed up local responses.

### 6. Start the Coach

**Window 1 — Local LLM (`llama-server`):**
```powershell
.\scripts\start_gemma4.ps1
```
*(Or `.\scripts\start_qwen36.ps1` for the secondary/coding model.)*

**Window 2 — Hermes Agent (normal non-Administrator PowerShell):**
```powershell
hermes
```

See [`CHEATSHEET.md`](CHEATSHEET.md) for daily prompts, slash commands, monthly import commands, backups, and troubleshooting.

## Backups & Tests

Create a WAL-safe online backup of `data\coach.db`:
```powershell
.\scripts\backup_db.ps1
```

Run the test suite (ETL timezone/idempotency/sleep-dedup, all 7 MCP tools + Pydantic validation, and live `stdio` MCP handshake confirming zero stray `stdout` bytes):
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Privacy Note

The included `.gitignore` excludes all personal data by default: `ATHLETE_PROFILE.md`, `data/takeouts/`, `data/sample_schema/`, `data/backups/`, `data/*.db*`, `.env`, and `logs/*.log`. Never force-add those files to a public repository.

## Project Layout

```text
├── ATHLETE_PROFILE.example.md   # Copy to ATHLETE_PROFILE.md (gitignored)
├── .env.example                 # Copy to .env (gitignored)
├── CHEATSHEET.md                # Day-to-day PowerShell & prompt reference
├── ARCHITECTURE_PLAN.md         # Schema, ETL, and MCP design notes
├── pyproject.toml
├── src/
│   ├── config.py                # .env & timezone settings
│   ├── db/                      # SQLite DDL + profile seeder
│   ├── etl/                     # Takeout parser, timestamps, rolling math, CLI
│   └── mcp_server/              # Pydantic models, DB service, FastMCP stdio server
├── hermes/                      # Ready-to-merge config snippet, skills, cron examples
├── scripts/                     # start_gemma4, start_qwen36, run_import, backup_db
└── tests/                       # pytest unit + stdio smoke tests
```

## Disclaimer

This tool is for personal fitness organization and training-log tracking only. It is **not** medical advice and does not diagnose or treat injuries or health conditions. Consult a doctor or physiotherapist for sharp/sudden pain, swelling, numbness/tingling, joint instability, or pain worsening at rest.
