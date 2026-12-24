# Hermes Cron Job Templates

Make sure your local `llama-server` (`start_gemma4.ps1`) is running before scheduled prompts execute, and adjust CLI flags if your Hermes version uses slightly different subcommand syntax (`hermes cron --help`).

## 1. Sunday Weekly Planning Prompt (Sunday 18:00 IST)

```powershell
hermes cron add `
  --name "weekly-coach-plan" `
  --schedule "0 18 * * 0" `
  --prompt "Use the weekly-planning skill. Call get_coaching_brief(days=14) and check any pending_checkins and all active/monitoring issues. Respect the athlete's phase-gating rules, propose a balanced adaptive week of walks, strength, and mobility/recovery using available equipment, save it with save_plan_week, and give me a concise summary."
```

## 2. 48-Hour Post-Session Delayed Check-In Reminder (Daily 10:30 IST)

```powershell
hermes cron add `
  --name "delayed-checkin-reminder" `
  --schedule "30 10 * * *" `
  --prompt "Call get_coaching_brief(days=7). Look ONLY at pending_checkins (sessions from 24-72h ago without a linked delayed_checkin). If pending_checkins is empty, reply briefly 'No delayed check-ins due today.' Otherwise, ask me for fatigue (1-5), soreness (1-5), pain score (0-10), affected area if any, and brief notes for each pending session so you can record them with log_delayed_checkin (and escalate via issue-triage if pain >= 4 or any red flag appears)."
```

## 3. Useful Inspection Commands

```powershell
hermes cron list
hermes cron --help
```
