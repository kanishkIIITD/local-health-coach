---
name: weekly-planning
description: Build or revise an adaptive weekly training plan using the athlete's latest recovery metrics, active issues, equipment, and phase-gating rules.
---

# Weekly Planning Procedure

Use this skill when asked to plan the week, run a Sunday check-in plan, or adjust upcoming sessions.

## Steps

1. **Gather current state first (never guess numbers):**
   - Call `get_coaching_brief(days=14)`.
   - If a key metric (`rhr`, `hrv`, `sleep_mins`, `steps`) looks shifted or volatile, call `get_metric_trend(metric, days=30)` for that metric to verify weekly direction.
   - Do **not** compute rolling averages manually—rely strictly on tool outputs.

2. **Respect safety & phase gates:**
   - Check every item in `issues` (`status` in `active`, `monitoring`).
   - Honor the athlete's phase-gating rule from `profile.rules`: do **not** prescribe high-impact running, sprinting, or plyometrics while monitored lower-body areas remain sensitive or show pain >= 3/10.
   - If any `active` issue has `sev >= 5` or recent delayed check-in reports medical red flags, follow `issue-triage` instead of progressing load.

3. **Respect recovery signals (autoregulation):**
   - Elevated `rhr` (`dev28_pct >= +5%`), depressed `hrv` (`dev28_pct <= -10%`), poor `sleep_mins`, or `readiness_score < 40` -> hold or reduce volume/RPE; swap intense lower-body work for easy walking or mobility.
   - Check `pending_checkins`: ask for delayed feedback on any unreviewed session from 24–72h ago before ramping volume.

4. **Structure a flexible, balanced week:**
   - Honor the athlete's readiness-based alternating rhythm:
     - **Outdoor:** `walk` sessions (progressive step/time targets, pain-free surface)
     - **Indoor:** `workout` (strength using only items in `profile.equipment`) and `mobility` / `recovery`
   - Space heavier lower-body tendon-loading sessions ~48h apart to capture delayed response.
   - Keep `target_rpe` conservative (typically 5–7 during tissue capacity rebuilding).

5. **Persist cleanly:**
   - Save the upcoming schedule via `save_plan_week(plans=[...])`.
   - Give the athlete a concise day-by-day summary highlighting the *why* (data drivers, active-issue safeguards, and 24–48h monitoring cues).
