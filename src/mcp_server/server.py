"""FastMCP stdio server exposing the 7 typed coaching tools.

CRITICAL: Never write anything to stdout. All logs go to logs/mcp_server.log and stderr.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from typing import Any

from src.config import get_settings


def _configure_logging() -> logging.Logger:
    settings = get_settings()
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    log_file = settings.log_dir / "mcp_server.log"

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # Remove any accidental stdout StreamHandlers attached before us
    for handler in list(root.handlers):
        stream = getattr(handler, "stream", None)
        if stream is sys.stdout:
            root.removeHandler(handler)

    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        file_handler = RotatingFileHandler(
            log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(file_handler)

    if not any(getattr(h, "stream", None) is sys.stderr for h in root.handlers):
        err_handler = logging.StreamHandler(sys.stderr)
        err_handler.setLevel(logging.WARNING)
        err_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(err_handler)

    return logging.getLogger("health_coach.mcp")


logger = _configure_logging()

from mcp.server.fastmcp import FastMCP  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from src.mcp_server.models import (  # noqa: E402
    CompletedPlanStatus,
    DelayedCheckinInput,
    GetBriefInput,
    GetMetricTrendInput,
    IssueStatus,
    LogSessionInput,
    MetricName,
    MorningBiometricsInput,
    PlanItem,
    SavePlanWeekInput,
    SessionType,
    UpsertIssueInput,
)
from src.mcp_server.service import CoachService  # noqa: E402

_settings = get_settings()
_service = CoachService(db_path=_settings.db_path, tz=_settings.timezone)

mcp = FastMCP("health-coach", log_level="WARNING")


@mcp.tool()
def get_coaching_brief(days: int = 14) -> dict[str, Any]:
    """Return compact coaching brief: latest biometrics vs 28d baseline, sessions+checkins, plans, issues, profile."""
    payload = GetBriefInput(days=days)
    logger.info("get_coaching_brief days=%s", payload.days)
    return _service.get_coaching_brief(payload)


@mcp.tool()
def get_metric_trend(metric: MetricName, days: int = 30) -> dict[str, Any]:
    """Return weekly aggregates, min/max, and trend direction for rhr, hrv, sleep_mins, steps, or active_zone_mins."""
    payload = GetMetricTrendInput(metric=metric, days=days)
    logger.info("get_metric_trend metric=%s days=%s", payload.metric, payload.days)
    return _service.get_metric_trend(payload)


@mcp.tool()
def save_plan_week(plans: list[PlanItem]) -> dict[str, Any]:
    """Create or update upcoming workout, walk, recovery, or mobility sessions idempotently."""
    payload = SavePlanWeekInput(plans=plans)
    logger.info("save_plan_week count=%s", len(payload.plans))
    return _service.save_plan_week(payload)


@mcp.tool()
def log_session(
    date: str,
    type: SessionType,
    actual_details: dict[str, Any],
    session_rpe: int,
    duration_mins: int,
    immediate_notes: str = "",
    plan_id: int | None = None,
    plan_status: CompletedPlanStatus = "done",
) -> dict[str, Any]:
    """Log a completed/modified training session and optionally update linked training_plans.status."""
    payload = LogSessionInput(
        date=date,
        type=type,
        actual_details=actual_details,
        session_rpe=session_rpe,
        duration_mins=duration_mins,
        immediate_notes=immediate_notes,
        plan_id=plan_id,
        plan_status=plan_status,
    )
    logger.info("log_session date=%s type=%s plan_id=%s", payload.date, payload.type, payload.plan_id)
    return _service.log_session(payload)


@mcp.tool()
def log_delayed_checkin(
    date: str,
    fatigue: int,
    soreness: int,
    pain_score: int,
    notes: str = "",
    linked_log_id: int | None = None,
    hours_post: int | None = None,
    affected_area: str | None = None,
) -> dict[str, Any]:
    """Record 24-48h delayed post-session feedback (fatigue 1-5, soreness 1-5, pain 0-10)."""
    payload = DelayedCheckinInput(
        date=date,
        fatigue=fatigue,
        soreness=soreness,
        pain_score=pain_score,
        notes=notes,
        linked_log_id=linked_log_id,
        hours_post=hours_post,
        affected_area=affected_area,
    )
    logger.info(
        "log_delayed_checkin date=%s linked_log_id=%s pain=%s",
        payload.date,
        payload.linked_log_id,
        payload.pain_score,
    )
    return _service.log_delayed_checkin(payload)


@mcp.tool()
def upsert_issue(
    area: str,
    status: IssueStatus,
    severity: int,
    triggers: str = "",
    safe_modifications: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Open, update, or resolve an injury/sensitivity record in active_issues."""
    payload = UpsertIssueInput(
        area=area,
        status=status,
        severity=severity,
        triggers=triggers,
        safe_modifications=safe_modifications,
        notes=notes,
    )
    logger.info("upsert_issue area=%s status=%s sev=%s", payload.area, payload.status, payload.severity)
    return _service.upsert_issue(payload)


@mcp.tool()
def log_morning_biometrics(
    date: str,
    rhr: float | None = None,
    hrv: float | None = None,
    sleep_mins: int | None = None,
    steps: int | None = None,
    overwrite_takeout: bool = False,
) -> dict[str, Any]:
    """Optional manual daily biometric entry between Takeouts without clobbering existing Takeout values."""
    payload = MorningBiometricsInput(
        date=date,
        rhr=rhr,
        hrv=hrv,
        sleep_mins=sleep_mins,
        steps=steps,
        overwrite_takeout=overwrite_takeout,
    )
    logger.info("log_morning_biometrics date=%s", payload.date)
    return _service.log_morning_biometrics(payload)


def main() -> None:
    logger.info("Starting health-coach FastMCP stdio server db=%s tz=%s", _settings.db_path, _settings.timezone_name)
    try:
        mcp.run(transport="stdio")
    except ValidationError as exc:
        logger.exception("Validation failure: %s", exc)
        raise
    except Exception:
        logger.exception("Fatal error in FastMCP stdio server")
        raise


if __name__ == "__main__":
    main()
