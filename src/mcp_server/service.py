"""Database service layer implementing the 7 coaching tools (token-efficient JSON dicts)."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.db.schema import init_db
from src.etl.rolling import pct_deviation, recompute_rolling_metrics
from src.etl.timestamps import utc_now_iso
from src.mcp_server.models import (
    DelayedCheckinInput,
    GetBriefInput,
    GetMetricTrendInput,
    LogSessionInput,
    MorningBiometricsInput,
    SavePlanWeekInput,
    UpsertIssueInput,
)


def _round1(val: Any) -> float | int | None:
    if val is None:
        return None
    f = float(val)
    if f.is_integer():
        return int(f)
    return round(f, 1)


def _safe_json_loads(raw: str | None) -> Any:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _week_start_iso(d_str: str) -> str:
    d_obj = date.fromisoformat(d_str)
    return (d_obj - timedelta(days=d_obj.weekday())).isoformat()


class CoachService:
    """Stateless-per-call SQLite repository for MCP coaching tools."""

    def __init__(self, db_path: Path, tz: ZoneInfo) -> None:
        self.db_path = db_path
        self.tz = tz

    def _today_local(self) -> date:
        return datetime.now(self.tz).date()

    def _connect(self) -> sqlite3.Connection:
        return init_db(self.db_path)

    def get_coaching_brief(self, payload: GetBriefInput) -> dict[str, Any]:
        today = self._today_local()
        since_date = (today - timedelta(days=payload.days - 1)).isoformat()
        horizon_date = (today + timedelta(days=10)).isoformat()
        baseline_since = (today - timedelta(days=27)).isoformat()

        conn = self._connect()
        try:
            # 1. Latest biometrics vs. 28d baseline
            latest_row = conn.execute(
                "SELECT * FROM daily_biometrics ORDER BY date DESC LIMIT 1"
            ).fetchone()

            baseline_rows = conn.execute(
                """
                SELECT date, rhr, hrv, sleep_mins, sleep_score, steps, active_zone_mins,
                       readiness_score, acwr_ratio
                FROM daily_biometrics
                WHERE date >= ?
                ORDER BY date ASC
                """,
                (baseline_since,),
            ).fetchall()

            def _avg_window(col: str, days_back: int) -> float | None:
                cutoff = (today - timedelta(days=days_back - 1)).isoformat()
                vals = [float(r[col]) for r in baseline_rows if r["date"] >= cutoff and r[col] is not None]
                if not vals:
                    return None
                return round(sum(vals) / len(vals), 1)

            def _latest_non_null(col: str) -> tuple[str | None, float | int | None]:
                for r in reversed(baseline_rows):
                    if r[col] is not None:
                        return r["date"], _round1(r[col])
                if latest_row is not None and latest_row[col] is not None:
                    return latest_row["date"], _round1(latest_row[col])
                return None, None

            latest_vs_28d: dict[str, Any] = {}
            for col in (
                "rhr",
                "hrv",
                "sleep_mins",
                "sleep_score",
                "steps",
                "active_zone_mins",
                "readiness_score",
                "acwr_ratio",
            ):
                val_date, val = _latest_non_null(col)
                avg_7 = _avg_window(col, 7)
                avg_28 = _avg_window(col, 28)
                entry: dict[str, Any] = {"v": val}
                if val_date and latest_row and val_date != latest_row["date"]:
                    entry["d"] = val_date
                if avg_7 is not None:
                    entry["avg7"] = avg_7
                if avg_28 is not None:
                    entry["avg28"] = avg_28
                    dev = pct_deviation(float(val) if val is not None else None, avg_28)
                    if dev is not None:
                        entry["dev28_pct"] = dev
                if val is not None or avg_28 is not None:
                    latest_vs_28d[col] = entry

            # 2. Recent session_logs paired with delayed_checkins
            log_rows = conn.execute(
                """
                SELECT log_id, plan_id, date, type, actual_details_json,
                       session_rpe, duration_mins, immediate_notes
                FROM session_logs
                WHERE date >= ?
                ORDER BY date DESC, log_id DESC
                """,
                (since_date,),
            ).fetchall()

            checkin_rows = conn.execute(
                """
                SELECT checkin_id, date, linked_log_id, hours_post,
                       fatigue, soreness, pain_score, affected_area, notes
                FROM delayed_checkins
                WHERE date >= ?
                ORDER BY date DESC, checkin_id DESC
                """,
                (since_date,),
            ).fetchall()

            checkins_by_log: dict[int, list[dict[str, Any]]] = {}
            unlinked_checkins: list[dict[str, Any]] = []
            for cr in checkin_rows:
                cd: dict[str, Any] = {
                    "id": cr["checkin_id"],
                    "d": cr["date"],
                    "fat": cr["fatigue"],
                    "sor": cr["soreness"],
                    "pain": cr["pain_score"],
                }
                if cr["hours_post"] is not None:
                    cd["h_post"] = cr["hours_post"]
                if cr["affected_area"]:
                    cd["area"] = cr["affected_area"]
                if cr["notes"]:
                    cd["notes"] = cr["notes"]
                if cr["linked_log_id"] is not None:
                    checkins_by_log.setdefault(cr["linked_log_id"], []).append(cd)
                else:
                    unlinked_checkins.append(cd)

            recent_sessions: list[dict[str, Any]] = []
            for lr in log_rows:
                item: dict[str, Any] = {
                    "id": lr["log_id"],
                    "d": lr["date"],
                    "type": lr["type"],
                    "rpe": lr["session_rpe"],
                    "min": lr["duration_mins"],
                }
                if lr["plan_id"] is not None:
                    item["plan_id"] = lr["plan_id"]
                details = _safe_json_loads(lr["actual_details_json"])
                if details:
                    item["details"] = details
                if lr["immediate_notes"]:
                    item["notes"] = lr["immediate_notes"]
                linked = checkins_by_log.get(lr["log_id"], [])
                if linked:
                    item["checkins"] = linked
                recent_sessions.append(item)

            # Pending delayed check-ins: logs from 24-72h ago (1..3 days back) with no linked checkin
            pending_start = (today - timedelta(days=3)).isoformat()
            pending_end = (today - timedelta(days=1)).isoformat()
            pending_rows = conn.execute(
                """
                SELECT sl.log_id, sl.date, sl.type, sl.session_rpe, sl.duration_mins
                FROM session_logs sl
                LEFT JOIN delayed_checkins dc ON dc.linked_log_id = sl.log_id
                WHERE sl.date BETWEEN ? AND ? AND dc.checkin_id IS NULL
                ORDER BY sl.date ASC
                """,
                (pending_start, pending_end),
            ).fetchall()
            pending_checkins = [
                {
                    "log_id": r["log_id"],
                    "d": r["date"],
                    "type": r["type"],
                    "rpe": r["session_rpe"],
                    "min": r["duration_mins"],
                }
                for r in pending_rows
            ]

            # 3. Upcoming training plans (+ overdue planned sessions in window)
            plan_rows = conn.execute(
                """
                SELECT plan_id, date, type, title, details_json, target_rpe, status
                FROM training_plans
                WHERE (date BETWEEN ? AND ?)
                   OR (date BETWEEN ? AND ? AND status = 'planned')
                ORDER BY date ASC, plan_id ASC
                """,
                (today.isoformat(), horizon_date, since_date, (today - timedelta(days=1)).isoformat()),
            ).fetchall()
            upcoming_plans: list[dict[str, Any]] = []
            for pr in plan_rows:
                p: dict[str, Any] = {
                    "id": pr["plan_id"],
                    "d": pr["date"],
                    "type": pr["type"],
                    "title": pr["title"],
                    "status": pr["status"],
                    "details": _safe_json_loads(pr["details_json"]),
                }
                if pr["target_rpe"] is not None:
                    p["target_rpe"] = _round1(pr["target_rpe"])
                upcoming_plans.append(p)

            # 4. Recent wearable-imported workouts (compact) for context between manual logs
            iw_rows = conn.execute(
                """
                SELECT date, workout_name, duration_mins, steps, cardio_load
                FROM imported_workouts
                WHERE date >= ?
                ORDER BY date DESC, interval_start_utc DESC
                LIMIT 10
                """,
                (since_date,),
            ).fetchall()
            wearable_workouts = [
                {
                    k: v
                    for k, v in {
                        "d": r["date"],
                        "name": r["workout_name"],
                        "min": r["duration_mins"],
                        "steps": r["steps"],
                        "load": _round1(r["cardio_load"]),
                    }.items()
                    if v is not None
                }
                for r in iw_rows
            ]

            # 5. Active & monitoring issues
            issue_rows = conn.execute(
                """
                SELECT issue_id, area, status, severity, triggers, safe_modifications, notes, last_updated
                FROM active_issues
                WHERE status IN ('active', 'monitoring')
                ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, severity DESC, area ASC
                """
            ).fetchall()
            issues = [
                {
                    "id": ir["issue_id"],
                    "area": ir["area"],
                    "status": ir["status"],
                    "sev": ir["severity"],
                    "triggers": ir["triggers"],
                    "mods": ir["safe_modifications"],
                    "notes": ir["notes"],
                }
                for ir in issue_rows
            ]

            # 6. Compact athlete profile summary
            prof_rows = conn.execute("SELECT key, value_json FROM athlete_profile").fetchall()
            prof_map = {r["key"]: _safe_json_loads(r["value_json"]) for r in prof_rows}
            profile_summary = {
                "tz": prof_map.get("timezone", str(self.tz)),
                "goals": prof_map.get("goals", {}),
                "equipment": prof_map.get("equipment", []),
                "rules": prof_map.get("coaching_rules", {}),
            }

            # 7. Data freshness warning
            as_of_date = latest_row["date"] if latest_row else None
            warnings: list[str] = []
            if as_of_date is None:
                warnings.append("No biometric rows found. Run scripts/run_import.ps1 or log_morning_biometrics.")
            else:
                age_days = (today - date.fromisoformat(as_of_date)).days
                if age_days > 3:
                    warnings.append(f"Latest biometric row is {age_days}d old ({as_of_date}).")
            if latest_row is not None and latest_row["sleep_mins"] is None:
                warnings.append("Latest row has no sleep_mins recorded.")

            result: dict[str, Any] = {
                "today": today.isoformat(),
                "as_of": as_of_date,
                "window_days": payload.days,
                "latest_vs_28d": latest_vs_28d,
                "recent_sessions": recent_sessions,
                "upcoming_plans": upcoming_plans,
                "issues": issues,
                "profile": profile_summary,
            }
            if unlinked_checkins:
                result["unlinked_checkins"] = unlinked_checkins
            if pending_checkins:
                result["pending_checkins"] = pending_checkins
            if wearable_workouts:
                result["wearable_workouts"] = wearable_workouts
            if warnings:
                result["warnings"] = warnings
            return result
        finally:
            conn.close()

    def get_metric_trend(self, payload: GetMetricTrendInput) -> dict[str, Any]:
        today = self._today_local()
        since_date = (today - timedelta(days=payload.days - 1)).isoformat()
        metric = payload.metric  # Validated by Pydantic Literal

        conn = self._connect()
        try:
            rows = conn.execute(
                f"""
                SELECT date, {metric} AS val
                FROM daily_biometrics
                WHERE date >= ? AND {metric} IS NOT NULL
                ORDER BY date ASC
                """,
                (since_date,),
            ).fetchall()

            if not rows:
                return {
                    "metric": metric,
                    "days": payload.days,
                    "count": 0,
                    "trend": "insufficient_data",
                    "weekly": [],
                }

            values = [float(r["val"]) for r in rows]
            weekly_buckets: dict[str, list[float]] = {}
            for r in rows:
                wk = _week_start_iso(r["date"])
                weekly_buckets.setdefault(wk, []).append(float(r["val"]))

            weekly: list[dict[str, Any]] = []
            for wk in sorted(weekly_buckets.keys()):
                wv = weekly_buckets[wk]
                weekly.append(
                    {
                        "week": wk,
                        "avg": round(sum(wv) / len(wv), 1),
                        "min": _round1(min(wv)),
                        "max": _round1(max(wv)),
                        "n": len(wv),
                    }
                )

            trend = "insufficient_data"
            pct_change: float | None = None
            if len(weekly) >= 2:
                first_avg = weekly[0]["avg"]
                last_avg = weekly[-1]["avg"]
                pct_change = pct_deviation(last_avg, first_avg)
                if pct_change is not None:
                    if pct_change > 3.0:
                        trend = "up"
                    elif pct_change < -3.0:
                        trend = "down"
                    else:
                        trend = "flat"

            out: dict[str, Any] = {
                "metric": metric,
                "days": payload.days,
                "count": len(values),
                "min": _round1(min(values)),
                "max": _round1(max(values)),
                "mean": round(sum(values) / len(values), 1),
                "latest": {"d": rows[-1]["date"], "v": _round1(values[-1])},
                "weekly": weekly,
                "trend": trend,
            }
            if pct_change is not None:
                out["pct_change_first_to_last_week"] = pct_change
            return out
        finally:
            conn.close()

    def save_plan_week(self, payload: SavePlanWeekInput) -> dict[str, Any]:
        now = utc_now_iso()
        conn = self._connect()
        try:
            plan_ids: list[int] = []
            dates: list[str] = []
            with conn:
                for item in payload.plans:
                    d_str = item.date.isoformat()
                    dates.append(d_str)
                    details_str = json.dumps(item.details, ensure_ascii=False)
                    conn.execute(
                        """
                        INSERT INTO training_plans
                            (date, type, title, details_json, target_rpe, status, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(date, type, title) DO UPDATE SET
                            details_json = excluded.details_json,
                            target_rpe = excluded.target_rpe,
                            status = excluded.status
                        """,
                        (d_str, item.type, item.title.strip(), details_str, item.target_rpe, item.status, now),
                    )
                    row = conn.execute(
                        "SELECT plan_id FROM training_plans WHERE date = ? AND type = ? AND title = ?",
                        (d_str, item.type, item.title.strip()),
                    ).fetchone()
                    if row:
                        plan_ids.append(int(row["plan_id"]))
            dates.sort()
            return {
                "saved_count": len(plan_ids),
                "plan_ids": plan_ids,
                "date_range": {"start": dates[0], "end": dates[-1]},
            }
        finally:
            conn.close()

    def log_session(self, payload: LogSessionInput) -> dict[str, Any]:
        now = utc_now_iso()
        conn = self._connect()
        try:
            with conn:
                updated_plan_status: str | None = None
                if payload.plan_id is not None:
                    plan_row = conn.execute(
                        "SELECT plan_id FROM training_plans WHERE plan_id = ?",
                        (payload.plan_id,),
                    ).fetchone()
                    if plan_row is None:
                        raise ValueError(f"training_plans.plan_id={payload.plan_id} not found.")
                    conn.execute(
                        "UPDATE training_plans SET status = ? WHERE plan_id = ?",
                        (payload.plan_status, payload.plan_id),
                    )
                    updated_plan_status = payload.plan_status

                cur = conn.execute(
                    """
                    INSERT INTO session_logs (
                        plan_id, date, type, actual_details_json,
                        session_rpe, duration_mins, immediate_notes, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.plan_id,
                        payload.date.isoformat(),
                        payload.type,
                        json.dumps(payload.actual_details, ensure_ascii=False),
                        payload.session_rpe,
                        payload.duration_mins,
                        payload.immediate_notes.strip(),
                        now,
                    ),
                )
                log_id = int(cur.lastrowid)
            return {
                "log_id": log_id,
                "date": payload.date.isoformat(),
                "plan_id": payload.plan_id,
                "updated_plan_status": updated_plan_status,
            }
        finally:
            conn.close()

    def log_delayed_checkin(self, payload: DelayedCheckinInput) -> dict[str, Any]:
        now = utc_now_iso()
        conn = self._connect()
        try:
            with conn:
                if payload.linked_log_id is not None:
                    log_row = conn.execute(
                        "SELECT log_id FROM session_logs WHERE log_id = ?",
                        (payload.linked_log_id,),
                    ).fetchone()
                    if log_row is None:
                        raise ValueError(f"session_logs.log_id={payload.linked_log_id} not found.")

                cur = conn.execute(
                    """
                    INSERT INTO delayed_checkins (
                        date, linked_log_id, hours_post, fatigue, soreness,
                        pain_score, affected_area, notes, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.date.isoformat(),
                        payload.linked_log_id,
                        payload.hours_post,
                        payload.fatigue,
                        payload.soreness,
                        payload.pain_score,
                        payload.affected_area.strip() if payload.affected_area else None,
                        payload.notes.strip(),
                        now,
                    ),
                )
                checkin_id = int(cur.lastrowid)
            out: dict[str, Any] = {
                "checkin_id": checkin_id,
                "date": payload.date.isoformat(),
                "linked_log_id": payload.linked_log_id,
            }
            if payload.pain_score >= 4:
                out["flag"] = "pain_elevated"
            return out
        finally:
            conn.close()

    def upsert_issue(self, payload: UpsertIssueInput) -> dict[str, Any]:
        now = utc_now_iso()
        conn = self._connect()
        try:
            area = payload.area.strip()
            with conn:
                conn.execute(
                    """
                    INSERT INTO active_issues (
                        area, status, severity, triggers, safe_modifications, notes, last_updated
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(area) DO UPDATE SET
                        status = excluded.status,
                        severity = excluded.severity,
                        triggers = excluded.triggers,
                        safe_modifications = excluded.safe_modifications,
                        notes = excluded.notes,
                        last_updated = excluded.last_updated
                    """,
                    (
                        area,
                        payload.status,
                        payload.severity,
                        payload.triggers.strip(),
                        payload.safe_modifications.strip(),
                        payload.notes.strip(),
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT issue_id, area, status, severity, last_updated FROM active_issues WHERE area = ?",
                    (area,),
                ).fetchone()
            return {
                "issue_id": int(row["issue_id"]),
                "area": row["area"],
                "status": row["status"],
                "severity": int(row["severity"]),
                "last_updated": row["last_updated"],
            }
        finally:
            conn.close()

    def log_morning_biometrics(self, payload: MorningBiometricsInput) -> dict[str, Any]:
        now = utc_now_iso()
        d_str = payload.date.isoformat()
        incoming = {
            col: getattr(payload, col)
            for col in ("rhr", "hrv", "sleep_mins", "steps")
            if getattr(payload, col) is not None
        }
        conn = self._connect()
        try:
            updated_fields: list[str] = []
            skipped_takeout_fields: list[str] = []
            resulting_source = "manual"
            with conn:
                existing = conn.execute(
                    "SELECT rhr, hrv, sleep_mins, steps, source FROM daily_biometrics WHERE date = ?",
                    (d_str,),
                ).fetchone()
                if existing is None:
                    cols = ["date", *incoming.keys(), "source", "updated_at"]
                    placeholders = ", ".join("?" for _ in cols)
                    conn.execute(
                        f"INSERT INTO daily_biometrics ({', '.join(cols)}) VALUES ({placeholders})",
                        (d_str, *incoming.values(), "manual", now),
                    )
                    updated_fields = sorted(incoming.keys())
                else:
                    existing_source = existing["source"]
                    to_set: dict[str, Any] = {}
                    for col, val in incoming.items():
                        if existing_source == "takeout" and existing[col] is not None and not payload.overwrite_takeout:
                            skipped_takeout_fields.append(col)
                        else:
                            to_set[col] = val
                            updated_fields.append(col)
                    if existing_source == "takeout" and not (payload.overwrite_takeout and to_set):
                        resulting_source = "takeout"
                    if to_set:
                        set_clause = ", ".join(f"{col} = ?" for col in to_set)
                        conn.execute(
                            f"""
                            UPDATE daily_biometrics
                            SET {set_clause}, source = ?, updated_at = ?
                            WHERE date = ?
                            """,
                            (*to_set.values(), resulting_source, now, d_str),
                        )
                    else:
                        resulting_source = existing_source

                if updated_fields:
                    recompute_rolling_metrics(conn, from_date=d_str)

            return {
                "date": d_str,
                "source": resulting_source,
                "updated_fields": sorted(updated_fields),
                "skipped_takeout_fields": sorted(skipped_takeout_fields),
            }
        finally:
            conn.close()
