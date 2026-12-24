# Health Coach — Command Cheatsheet

All commands run from **normal (non-Administrator) PowerShell** inside your cloned `local-health-coach` directory.

---

## 1. Daily Coaching Startup (2 Windows)

**Window 1 — Start Primary Coach LLM (Gemma 4 26B-A4B):**
```powershell
cd "<PATH_TO_REPO>"
.\scripts\start_gemma4.ps1
```
*(Wait until you see `listening on http://localhost:8080`.)*

**Window 2 — Open Hermes Agent:**
```powershell
hermes
```
*(Full-screen TUI alternative: `hermes --tui`)*

---

## 2. Switch to Secondary / Coding Model (Run One Model at a Time)

Stop `start_gemma4.ps1` with `Ctrl+C`, then run:
```powershell
cd "<PATH_TO_REPO>"
.\scripts\start_qwen36.ps1
```
If using an MTP-enabled Qwen3.6 GGUF:
```powershell
.\scripts\start_qwen36.ps1 -UseMtp
```

---

## 3. Useful Prompts Inside Hermes

- **Weekly brief & plan:**
  > Use the `weekly-planning` skill. Call `get_coaching_brief` and give me my baseline vs. 28-day average, active issues, and plan for this week.
- **Check a metric trend (30d / 60d):**
  > Show my 30-day HRV and resting heart rate trends.
- **Log a completed session:**
  > I did a 30-minute flat walk today, felt easy, RPE 3.
- **Log a 24–48h delayed check-in:**
  > 48 hours after my last strength session: fatigue 2, soreness 2, pain 1 in my left calf.
- **Manual morning biometrics (between monthly Takeouts):**
  > Log today's morning metrics: RHR 68, HRV 33, sleep 450 mins.
- **Report pain / stiffness (triggers `issue-triage`):**
  > My right knee feels stiff at 3/10 the morning after walking.

---

## 4. Slash Commands Inside Hermes

| Command | What it does |
|---|---|
| `/tools` | List all active tools (including `mcp-health_coach`) |
| `/new` | Start a fresh conversation (resets context usage back down) |
| `/compact` | Compress long chat history manually |
| `/skills` | List available skills (including `health-coach` skills) |

---

## 5. Monthly Takeout Update (Back Up First!)

When you download a new monthly Google Health Takeout ZIP, drop it into `data\takeouts\` and run:

```powershell
cd "<PATH_TO_REPO>"
.\scripts\backup_db.ps1
.\scripts\run_import.ps1 -DryRun
.\scripts\run_import.ps1
```
*(Safe to re-run anytime—cumulative exports are deduplicated and revised values update cleanly.)*

---

## 6. Database Backups & Health Checks

- **Manual online backup (safe even while Hermes is running):**
  ```powershell
  .\scripts\backup_db.ps1
  ```
  Saves timestamped backups in `data\backups\` (keeps the latest 30 by default; override with `-KeepLast 60`).

- **Check MCP server logs (errors & tool calls):**
  ```powershell
  Get-Content .\logs\mcp_server.log -Tail 30
  ```

- **Quick DB row count check:**
  ```powershell
  .\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('data/coach.db'); print({t: c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ['daily_biometrics','training_plans','session_logs','delayed_checkins','active_issues','imported_workouts']}); c.close()"
  ```

- **Run automated tests (after any code edit):**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -v
  ```

---

## 7. Manual Routine (No Cron / Always-On Needed)

Since `start_gemma4.ps1` only needs to run while you're actively coaching, skip cron jobs and just open both windows when needed:

- **Sunday evening (Weekly Planning):**
  > Use the `weekly-planning` skill. Call `get_coaching_brief(days=14)`, check `pending_checkins` and all active/monitoring issues, respect the profile's phase-gating rules, build and save an adaptive weekly plan with `save_plan_week`, and summarize.
- **After a workout / walk (Immediate Log):**
  > I did a 30-minute flat walk today, felt easy, RPE 3.
- **24–48h after a strength session (Delayed Check-In):**
  > Any pending delayed check-ins? *(then reply with fatigue 1–5, soreness 1–5, pain 0–10, affected area, and notes.)*

*(Optional future automation templates are kept in `hermes\cron_examples.md` if you ever decide to run a persistent gateway + model server.)*

---

## 8. Trimming Unused Hermes Tools (Faster Prompts & More Context Room)

Run from PowerShell (outside Hermes chat):
```powershell
hermes tools
```
- **Keep ON:** `mcp-health_coach`, `skills`, `memory`, `cronjob`, `clarify`, `todo`
- **Optional:** `file`, `terminal`, `web`, `session_search`
- **Safe to disable for a dedicated health coach:** `browser`, `browser-use`, `computer_use`, `vision`, `tts`, `connections`, `code_execution`, `delegation`

---

## 9. Common Troubleshooting

| Symptom | Fix |
|---|---|
| `Gateway inaccessible: client_elevated` | Close the Admin PowerShell window and run `hermes` from a normal PowerShell window |
| `Access is denied` on `hermes.exe` | Run `takeown` + `icacls /reset` once on `%LOCALAPPDATA%\hermes\bin` from Admin PowerShell |
| `sleep_mins` looks doubled (~900m) | Fixed in `src\etl\parsers.py`; re-run `.\scripts\backup_db.ps1` then `.\scripts\run_import.ps1` |
| Connection refused on `127.0.0.1:8080` | Make sure Window 1 (`.\scripts\start_gemma4.ps1`) is still running |
| Key config path on Windows | `%LOCALAPPDATA%\hermes\config.yaml` and `%LOCALAPPDATA%\hermes\skills\health-coach\` |
