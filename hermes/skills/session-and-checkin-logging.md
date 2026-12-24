---
name: session-and-checkin-logging
description: Record immediate completed/modified sessions and 24-48 hour delayed recovery check-ins without unnecessarily regenerating the whole weekly plan.
---

# Session & Delayed Check-In Logging

Use this skill whenever the athlete reports completing/skipping a workout or walk, or shares next-day / 48-hour stiffness, soreness, fatigue, or pain feedback.

## Distinction (Always Separate These Two Events)

1. **Immediate post-session report** -> `log_session(...)`
   - Use when a workout, walk, mobility, or recovery session just finished (or was modified/skipped).
   - Call `get_coaching_brief(days=7)` first *only if* you need the matching `plan_id` from `upcoming_plans`.
   - Record:
     - `date` (local `YYYY-MM-DD`, Asia/Kolkata)
     - `type` (`workout` | `walk` | `recovery` | `mobility`)
     - `actual_details` (concise dict: exercises, sets/reps/load, distance/steps, modifications)
     - `session_rpe` (1–10), `duration_mins` (>0), `immediate_notes`
     - `plan_id` and `plan_status` (`done`, `modified`, or `skipped`) when linked to a planned session.

2. **24–48 hour delayed response check-in** -> `log_delayed_checkin(...)`
   - Use for morning stiffness, soreness, fatigue, or pain reported 12–72h after a session.
   - Link `linked_log_id` and `hours_post` (e.g., 24 or 48) whenever it clearly follows a recent session.
   - Record `fatigue` (1–5), `soreness` (1–5), `pain_score` (0–10), `affected_area` (if applicable), and concise `notes`.
   - If the tool returns `"flag": "pain_elevated"` (`pain_score >= 4`) or the athlete mentions red-flag symptoms, immediately switch to the `issue-triage` skill.

3. **Optional morning biometrics** -> `log_morning_biometrics(...)`
   - If the athlete shares today's RHR, HRV, sleep duration, or steps between monthly Takeouts, log them here. Leave `overwrite_takeout=False` unless they explicitly want to override an existing Takeout reading.

## Restraint Rule

- **Do NOT regenerate the entire weekly plan** after a routine log or normal check-in (`pain_score <= 2`, expected mild soreness).
- Only adjust the *next* single session if mild fatigue/soreness warrants swapping intensity, or invoke `weekly-planning` if multiple sessions/week goals need rebalancing.
- Confirm concisely in 2–4 lines what was saved and whether any follow-up check-in is due.
