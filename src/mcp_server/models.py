"""Pydantic v2 input validation models for all 7 FastMCP coaching tools."""

from __future__ import annotations

from datetime import date as Date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SessionType = Literal["workout", "walk", "recovery", "mobility"]
PlanStatus = Literal["planned", "done", "modified", "skipped"]
CompletedPlanStatus = Literal["done", "modified", "skipped"]
IssueStatus = Literal["active", "monitoring", "resolved"]
MetricName = Literal["rhr", "hrv", "sleep_mins", "steps", "active_zone_mins"]


class PlanItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date
    type: SessionType
    title: str = Field(min_length=1, max_length=120)
    details: dict[str, Any] | list[dict[str, Any]]
    target_rpe: float | None = Field(default=None, ge=1.0, le=10.0)
    status: PlanStatus = "planned"


class SavePlanWeekInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plans: list[PlanItem] = Field(min_length=1, max_length=21)


class LogSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date
    type: SessionType
    actual_details: dict[str, Any]
    session_rpe: int = Field(ge=1, le=10)
    duration_mins: int = Field(gt=0, le=720)
    immediate_notes: str = Field(default="", max_length=2000)
    plan_id: int | None = Field(default=None, gt=0)
    plan_status: CompletedPlanStatus = "done"


class DelayedCheckinInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date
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

    date: Date
    rhr: float | None = Field(default=None, ge=25.0, le=200.0)
    hrv: float | None = Field(default=None, ge=5.0, le=300.0)
    sleep_mins: int | None = Field(default=None, ge=0, le=1440)
    steps: int | None = Field(default=None, ge=0, le=200000)
    overwrite_takeout: bool = False

    @model_validator(mode="after")
    def require_at_least_one_metric(self) -> "MorningBiometricsInput":
        if all(getattr(self, f) is None for f in ("rhr", "hrv", "sleep_mins", "steps")):
            raise ValueError("At least one of rhr, hrv, sleep_mins, or steps must be provided.")
        return self


class GetBriefInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(default=14, ge=1, le=90)


class GetMetricTrendInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: MetricName
    days: int = Field(default=30, ge=7, le=365)
