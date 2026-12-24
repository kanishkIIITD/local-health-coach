"""Pre-computed rolling averages (7d / 28d) and percentage deviations."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

MIN_7D_SAMPLES = 3
MIN_28D_SAMPLES = 7


def _window_mean(values_by_date: dict[date, float], anchor: date, window_days: int, min_samples: int) -> float | None:
    start = anchor - timedelta(days=window_days - 1)
    samples = [v for d, v in values_by_date.items() if start <= d <= anchor]
    if len(samples) < min_samples:
        return None
    return round(sum(samples) / len(samples), 2)


def pct_deviation(value: float | None, baseline: float | None) -> float | None:
    """Compute percentage deviation from baseline, returning None when undefined."""
    if value is None or baseline is None or baseline == 0:
        return None
    return round(((value - baseline) / baseline) * 100.0, 1)


def recompute_rolling_metrics(conn: sqlite3.Connection, from_date: str | None = None) -> int:
    """Recompute trailing calendar-day 7d/28d averages inside daily_biometrics.

    If `from_date` is specified, updates rows with `date >= from_date` (reading up to
    27 preceding calendar days to keep trailing windows exact).
    """
    if from_date:
        anchor = date.fromisoformat(from_date)
        fetch_since = (anchor - timedelta(days=27)).isoformat()
        rows = conn.execute(
            "SELECT date, rhr, hrv, sleep_mins FROM daily_biometrics WHERE date >= ? ORDER BY date ASC",
            (fetch_since,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT date, rhr, hrv, sleep_mins FROM daily_biometrics ORDER BY date ASC"
        ).fetchall()

    rhr_map: dict[date, float] = {}
    hrv_map: dict[date, float] = {}
    sleep_map: dict[date, float] = {}
    target_dates: list[tuple[str, date]] = []

    for row in rows:
        d_str = row["date"]
        d_obj = date.fromisoformat(d_str)
        if row["rhr"] is not None:
            rhr_map[d_obj] = float(row["rhr"])
        if row["hrv"] is not None:
            hrv_map[d_obj] = float(row["hrv"])
        if row["sleep_mins"] is not None:
            sleep_map[d_obj] = float(row["sleep_mins"])
        if from_date is None or d_str >= from_date:
            target_dates.append((d_str, d_obj))

    updates: list[tuple[float | None, float | None, float | None, float | None, float | None, str]] = []
    for d_str, d_obj in target_dates:
        updates.append(
            (
                _window_mean(rhr_map, d_obj, 7, MIN_7D_SAMPLES),
                _window_mean(rhr_map, d_obj, 28, MIN_28D_SAMPLES),
                _window_mean(hrv_map, d_obj, 7, MIN_7D_SAMPLES),
                _window_mean(hrv_map, d_obj, 28, MIN_28D_SAMPLES),
                _window_mean(sleep_map, d_obj, 7, MIN_7D_SAMPLES),
                d_str,
            )
        )

    conn.executemany(
        """
        UPDATE daily_biometrics
        SET rhr_7d_avg = ?,
            rhr_28d_avg = ?,
            hrv_7d_avg = ?,
            hrv_28d_avg = ?,
            sleep_7d_avg = ?
        WHERE date = ?
        """,
        updates,
    )
    return len(updates)
