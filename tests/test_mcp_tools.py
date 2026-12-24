"""Tests for all 7 MCP coaching tools, Pydantic validation, and conflict policies."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.db.schema import init_db
from src.mcp_server.models import (
    DelayedCheckinInput,
    GetBriefInput,
    GetMetricTrendInput,
    LogSessionInput,
    MorningBiometricsInput,
    PlanItem,
    SavePlanWeekInput,
    UpsertIssueInput,
)
from src.mcp_server.service import CoachService
from tests.conftest import IST


def _seed_biometrics(db_path: Path, today: date) -> None:
    conn = init_db(db_path)
    for i in range(30):
        d = (today - timedelta(days=29 - i)).isoformat()
        conn.execute(
            """
            INSERT INTO daily_biometrics
                (date, rhr, hrv, sleep_mins, steps, active_zone_mins, readiness_score, source, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'takeout', '2026-12-24T00:00:00Z')
            """,
            (d, 65.0 + (i % 4), 30.0 + i * 0.2, 420 + (i % 3) * 15, 5000 + i * 100, 20 + i, 60),
        )
    conn.commit()
    conn.close()


def test_all_7_tools_end_to_end(temp_db: Path) -> None:
    today = datetime.now(IST).date()
    _seed_biometrics(temp_db, today)
    svc = CoachService(temp_db, IST)

    # 1. save_plan_week (idempotent upsert)
    plan_in = SavePlanWeekInput(
        plans=[
            PlanItem(
                date=today,
                type="workout",
                title="Lower Body A",
                details={"exercises": ["Goblet squat 3x8", "Soleus raise 3x12"]},
                target_rpe=6.5,
            ),
            PlanItem(
                date=today + timedelta(days=1),
                type="walk",
                title="Easy Flat Walk",
                details={"duration_mins": 35},
                target_rpe=3.0,
            ),
        ]
    )
    saved = svc.save_plan_week(plan_in)
    assert saved["saved_count"] == 2
    saved_again = svc.save_plan_week(plan_in)
    assert saved_again["plan_ids"] == saved["plan_ids"]

    # 2. log_session updates linked training_plans.status
    two_days_ago = today - timedelta(days=2)
    log_out = svc.log_session(
        LogSessionInput(
            date=two_days_ago,
            type="workout",
            actual_details={"sets": 3, "load_kg": 12},
            session_rpe=7,
            duration_mins=45,
            immediate_notes="Felt solid, slight calf tightness at end",
            plan_id=saved["plan_ids"][0],
            plan_status="done",
        )
    )
    assert log_out["updated_plan_status"] == "done"

    # Pending delayed check-in shows up before logging checkin
    brief_pending = svc.get_coaching_brief(GetBriefInput(days=14))
    assert any(p["log_id"] == log_out["log_id"] for p in brief_pending["pending_checkins"])

    # 3. log_delayed_checkin links to session & flags elevated pain
    ci_out = svc.log_delayed_checkin(
        DelayedCheckinInput(
            date=today,
            linked_log_id=log_out["log_id"],
            hours_post=48,
            fatigue=3,
            soreness=3,
            pain_score=4,
            affected_area="Right Knee",
            notes="Morning stiffness eased after 10 min",
        )
    )
    assert ci_out["flag"] == "pain_elevated"

    # 4. upsert_issue updates case-insensitively and hides resolved issues from brief
    upd = svc.upsert_issue(
        UpsertIssueInput(
            area="right knee",
            status="active",
            severity=4,
            triggers="Single-leg hops, fast uphill walk",
            safe_modifications="Flat walks only; isometric holds",
            notes="Monitor 48h",
        )
    )
    assert upd["status"] == "active"
    svc.upsert_issue(UpsertIssueInput(area="Left Calf", status="resolved", severity=0))

    # 5. get_coaching_brief reflects paired checkin, active issue, profile, and excludes resolved
    brief = svc.get_coaching_brief(GetBriefInput(days=14))
    assert "pending_checkins" not in brief
    assert brief["recent_sessions"][0]["checkins"][0]["pain"] == 4
    issue_areas = {i["area"] for i in brief["issues"]}
    assert "Right Knee" in issue_areas
    assert "Left Calf" not in issue_areas
    assert brief["latest_vs_28d"]["rhr"]["avg28"] is not None
    assert "equipment" in brief["profile"]

    # 6. get_metric_trend computes weekly buckets & direction
    trend = svc.get_metric_trend(GetMetricTrendInput(metric="steps", days=30))
    assert trend["metric"] == "steps"
    assert trend["count"] == 30
    assert trend["trend"] == "up"
    assert len(trend["weekly"]) >= 4

    # 7. log_morning_biometrics respects takeout protection policy
    # Today already has takeout row with rhr/hrv/sleep_mins/steps non-null
    blocked = svc.log_morning_biometrics(
        MorningBiometricsInput(date=today, rhr=55.0, sleep_mins=500)
    )
    assert blocked["updated_fields"] == []
    assert blocked["skipped_takeout_fields"] == ["rhr", "sleep_mins"]
    assert blocked["source"] == "takeout"

    # Explicit overwrite works
    forced = svc.log_morning_biometrics(
        MorningBiometricsInput(date=today, rhr=58.0, overwrite_takeout=True)
    )
    assert forced["updated_fields"] == ["rhr"]

    # Brand new date inserts as manual
    tomorrow = today + timedelta(days=1)
    manual = svc.log_morning_biometrics(MorningBiometricsInput(date=tomorrow, rhr=60.0))
    assert manual["source"] == "manual"
    assert manual["updated_fields"] == ["rhr"]


def test_foreign_key_guards(temp_db: Path) -> None:
    svc = CoachService(temp_db, IST)
    today = datetime.now(IST).date()
    with pytest.raises(ValueError, match="plan_id=999 not found"):
        svc.log_session(
            LogSessionInput(
                date=today,
                type="walk",
                actual_details={},
                session_rpe=3,
                duration_mins=20,
                plan_id=999,
            )
        )
    with pytest.raises(ValueError, match="log_id=999 not found"):
        svc.log_delayed_checkin(
            DelayedCheckinInput(date=today, fatigue=2, soreness=2, pain_score=0, linked_log_id=999)
        )


def test_pydantic_rejects_malformed_payloads() -> None:
    with pytest.raises(ValidationError):
        GetMetricTrendInput(metric="vo2max", days=30)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        SavePlanWeekInput(plans=[])
    with pytest.raises(ValidationError):
        LogSessionInput(
            date="2026-12-24",  # type: ignore[arg-type]
            type="workout",
            actual_details={},
            session_rpe=11,  # out of range
            duration_mins=30,
        )
    with pytest.raises(ValidationError):
        LogSessionInput(
            date="2026-12-24",  # type: ignore[arg-type]
            type="workout",
            actual_details={},
            session_rpe=5,
            duration_mins=0,  # must be > 0
        )
    with pytest.raises(ValidationError):
        DelayedCheckinInput(
            date="2026-12-24",  # type: ignore[arg-type]
            fatigue=6,
            soreness=1,
            pain_score=0,
        )
    with pytest.raises(ValidationError):
        MorningBiometricsInput(date="2026-12-24")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        UpsertIssueInput(
            area="Knee",
            status="monitoring",
            severity=2,
            unexpected_extra="nope",  # type: ignore[call-arg]
        )
