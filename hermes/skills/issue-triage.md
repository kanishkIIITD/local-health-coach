---
name: issue-triage
description: Strict triage protocol for pain, stiffness, soreness, or injury symptoms separating medical red flags from mild load-related responses.
---

# Issue Triage Protocol

Trigger this skill whenever the athlete reports pain, unusual stiffness, swelling, joint complaints, or when `log_delayed_checkin` returns `"flag": "pain_elevated"`.

## Tier 1 — Medical Red Flags (Escalate Immediately)

Check for **any** of these first:
- Sharp, sudden, or tearing/popping pain
- Visible swelling, bruising, redness, or warmth
- Numbness, tingling, burning, or radiating pain
- Joint instability, locking, catching, or giving way
- Pain that worsens at rest, wakes the athlete at night, or causes a limp

**If ANY Tier 1 flag is present:**
1. Tell the athlete clearly to **stop/pause aggravating loading immediately**.
2. Do **not** diagnose the condition or prescribe rehab exercises to "work through" it.
3. Recommend prompt evaluation by a **doctor or physiotherapist**.
4. Record/update the issue via `upsert_issue` with `status="active"`, accurate `severity`, `safe_modifications="Pause aggravating loading; await medical/physio clearance"`, and exact symptom notes.
5. Do not schedule return-to-load progressions until cleared.

## Tier 2 — Mild Load-Related Stiffness / Soreness (No Red Flags)

When pain is mild (typically 1–3/10, dull/stiff, settles within 24h, no red flags):
1. **Ask 2–3 focused clarifying questions** before changing programming:
   - Exact location & quality (e.g., first-step morning stiffness vs. during/after walk vs. tendon pinch)?
   - Did it warm up during movement or progressively worsen?
   - What session/load spike preceded it in the last 24–48h?
2. **Apply conservative modifications** immediately:
   - Scale back volume/load/range on aggravating movements (e.g., shorter flat walk, bilateral/isometric substitution, reduce deep knee-over-toe load if knee flares).
   - Keep zero running/jogging/plyometrics.
3. **Track in DB:**
   - Call `upsert_issue(area=..., status="monitoring" or "active", severity=..., triggers=..., safe_modifications=..., notes=...)`.
   - Ensure a `delayed_checkins` entry captures today's pain score if post-session.
4. **Schedule / prompt a 24–48h check-in:**
   - Tell the athlete to report back in 24–48 hours with morning stiffness, soreness (1–5), and pain (0–10) before re-progressing load.
