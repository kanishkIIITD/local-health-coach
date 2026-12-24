"""CLI importer for Google Health & legacy Fitbit Takeout ZIPs or folders.

Usage:
    python -m src.etl.import_takeout --input data/takeouts [--db data/coach.db] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

from src.config import get_settings
from src.db.schema import init_db
from src.db.seed_profile import seed_profile
from src.etl.parsers import EtlAccumulator, classify_file
from src.etl.rolling import recompute_rolling_metrics
from src.etl.timestamps import extract_export_sort_key, utc_now_iso

_DAILY_METRIC_COLS = (
    "rhr",
    "hrv",
    "sleep_mins",
    "deep_mins",
    "rem_mins",
    "steps",
    "active_zone_mins",
    "sleep_score",
    "readiness_score",
    "acwr_ratio",
    "spo2_pct",
    "resp_rate_bpm",
    "skin_temp_c",
    "weight_kg",
)


@dataclass(frozen=True)
class TakeoutSource:
    kind: str  # "zip" or "dir"
    path: Path
    sort_key: tuple[int, str, str]


def discover_sources(input_path: Path) -> list[TakeoutSource]:
    """Find Takeout ZIP files and extracted Takeout root directories sorted oldest -> newest."""
    if not input_path.exists():
        raise FileNotFoundError(f"Input path does not exist: {input_path}")

    sources: list[TakeoutSource] = []
    if input_path.is_file() and input_path.suffix.lower() == ".zip":
        return [TakeoutSource("zip", input_path, extract_export_sort_key(input_path))]

    # Collect zip files anywhere beneath input_path
    for zp in input_path.rglob("*.zip"):
        sources.append(TakeoutSource("zip", zp, extract_export_sort_key(zp)))

    # Collect extracted `Takeout` directories anywhere beneath input_path
    seen_dirs: set[Path] = set()
    for p in input_path.rglob("*"):
        if p.is_dir() and p.name.lower() == "takeout":
            resolved = p.resolve()
            if resolved not in seen_dirs:
                seen_dirs.add(resolved)
                sources.append(TakeoutSource("dir", resolved, extract_export_sort_key(resolved)))

    sources.sort(key=lambda s: s.sort_key)
    return sources


def _iter_source_members(source: TakeoutSource) -> Iterator[tuple[str, bytes]]:
    if source.kind == "zip":
        with zipfile.ZipFile(source.path, "r") as zf:
            for info in sorted(zf.infolist(), key=lambda i: i.filename):
                if info.is_dir():
                    continue
                yield info.filename.replace("\\", "/"), zf.read(info)
    else:
        for fp in sorted(source.path.rglob("*")):
            if fp.is_file():
                rel = fp.relative_to(source.path.parent).as_posix()
                yield rel, fp.read_bytes()


def run_import(
    input_dir: Path,
    db_path: Path,
    tz: ZoneInfo,
    profile_path: Path | None = None,
    dry_run: bool = False,
) -> dict:
    """Run idempotent ETL across all Takeout archives/folders inside `input_dir`."""
    started_at = utc_now_iso()
    sources = discover_sources(input_dir)
    acc = EtlAccumulator()

    for source in sources:
        for posix_path, raw_bytes in _iter_source_members(source):
            handler = classify_file(posix_path)
            acc.ingest_member(handler, posix_path, raw_bytes, tz)

    daily_rows = acc.finalize_daily_rows(tz)
    dates_sorted = sorted(daily_rows.keys())
    min_date = dates_sorted[0] if dates_sorted else None
    max_date = dates_sorted[-1] if dates_sorted else None
    unrecognized_sorted = sorted(acc.unrecognized_files)

    summary = {
        "dry_run": dry_run,
        "timezone": str(tz),
        "takeouts_scanned": len(sources),
        "files_processed": acc.processed_files,
        "files_skipped": acc.skipped_files,
        "min_date": min_date,
        "max_date": max_date,
        "rows_upserted": len(daily_rows),
        "workouts_upserted": len(acc.workouts),
        "unrecognized_files": unrecognized_sorted,
        "rolling_rows_updated": 0,
    }

    if dry_run:
        return summary

    conn = init_db(db_path)
    try:
        if profile_path is not None:
            seed_profile(conn, profile_path)

        now = utc_now_iso()
        cols_csv = ", ".join(_DAILY_METRIC_COLS)
        placeholders = ", ".join("?" for _ in _DAILY_METRIC_COLS)
        update_expr = ",\n                ".join(
            f"{col} = COALESCE(excluded.{col}, daily_biometrics.{col})" for col in _DAILY_METRIC_COLS
        )
        upsert_daily_sql = f"""
            INSERT INTO daily_biometrics (date, {cols_csv}, source, updated_at)
            VALUES (?, {placeholders}, 'takeout', ?)
            ON CONFLICT(date) DO UPDATE SET
                {update_expr},
                source = 'takeout',
                updated_at = excluded.updated_at
        """

        daily_params = [
            (d_str, *(daily_rows[d_str].get(col) for col in _DAILY_METRIC_COLS), now)
            for d_str in dates_sorted
        ]
        conn.executemany(upsert_daily_sql, daily_params)

        workout_sql = """
            INSERT INTO imported_workouts (
                workout_key, date, interval_start_utc, interval_end_utc, duration_mins,
                workout_name, workout_type, source, steps, distance_m, calories_kcal,
                avg_hr, cardio_load, active_zone_mins, rpe, total_weight_kg,
                segments_json, imported_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(workout_key) DO UPDATE SET
                date = excluded.date,
                interval_end_utc = COALESCE(excluded.interval_end_utc, imported_workouts.interval_end_utc),
                duration_mins = COALESCE(excluded.duration_mins, imported_workouts.duration_mins),
                workout_name = excluded.workout_name,
                workout_type = COALESCE(excluded.workout_type, imported_workouts.workout_type),
                source = COALESCE(excluded.source, imported_workouts.source),
                steps = COALESCE(excluded.steps, imported_workouts.steps),
                distance_m = COALESCE(excluded.distance_m, imported_workouts.distance_m),
                calories_kcal = COALESCE(excluded.calories_kcal, imported_workouts.calories_kcal),
                avg_hr = COALESCE(excluded.avg_hr, imported_workouts.avg_hr),
                cardio_load = COALESCE(excluded.cardio_load, imported_workouts.cardio_load),
                active_zone_mins = COALESCE(excluded.active_zone_mins, imported_workouts.active_zone_mins),
                rpe = COALESCE(excluded.rpe, imported_workouts.rpe),
                total_weight_kg = COALESCE(excluded.total_weight_kg, imported_workouts.total_weight_kg),
                segments_json = CASE
                    WHEN excluded.segments_json != '[]' THEN excluded.segments_json
                    ELSE imported_workouts.segments_json
                END,
                imported_at = excluded.imported_at
        """
        workout_params = [
            (
                w.workout_key,
                w.date,
                w.interval_start_utc,
                w.interval_end_utc,
                w.duration_mins,
                w.workout_name,
                w.workout_type,
                w.source,
                w.steps,
                w.distance_m,
                w.calories_kcal,
                w.avg_hr,
                w.cardio_load,
                w.active_zone_mins,
                w.rpe,
                w.total_weight_kg,
                json.dumps(sorted(w.segments), ensure_ascii=False),
                now,
            )
            for w in sorted(acc.workouts.values(), key=lambda x: (x.date, x.workout_key))
        ]
        conn.executemany(workout_sql, workout_params)

        summary["rolling_rows_updated"] = recompute_rolling_metrics(conn)

        finished_at = utc_now_iso()
        conn.execute(
            """
            INSERT INTO etl_runs (
                started_at, finished_at, takeouts_scanned, min_date, max_date,
                rows_upserted, skipped_files, unrecognized_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                started_at,
                finished_at,
                len(sources),
                min_date,
                max_date,
                len(daily_rows),
                acc.skipped_files,
                json.dumps(unrecognized_sorted, ensure_ascii=False),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return summary


def _print_summary(summary: dict) -> None:
    mode = "DRY RUN (no DB writes)" if summary["dry_run"] else "COMMITTED"
    print(f"=== Google Health Takeout Import Summary [{mode}] ===")
    print(f"Timezone:          {summary['timezone']}")
    print(f"Takeouts scanned:  {summary['takeouts_scanned']}")
    print(f"Files processed:   {summary['files_processed']}")
    print(f"Files skipped:     {summary['files_skipped']}")
    date_span = f"{summary['min_date']} -> {summary['max_date']}" if summary["min_date"] else "(none)"
    print(f"Date range:        {date_span}")
    print(f"Daily rows upsert: {summary['rows_upserted']}")
    print(f"Workouts upsert:   {summary['workouts_upserted']}")
    if not summary["dry_run"]:
        print(f"Rolling updated:   {summary['rolling_rows_updated']}")
    unrec = summary["unrecognized_files"]
    if unrec:
        print(f"Unrecognized ({len(unrec)}):")
        for item in unrec:
            flag = " [SLEEP/EXERCISE?]" if any(k in item.lower() for k in ("sleep", "exercise", "workout")) else ""
            print(f"  - {item}{flag}")
    else:
        print("Unrecognized:      0")


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Idempotent Takeout importer for coach.db")
    parser.add_argument("--input", type=Path, default=settings.takeouts_dir, help="Takeout ZIPs or folders dir")
    parser.add_argument("--db", type=Path, default=settings.db_path, help="SQLite DB path")
    parser.add_argument("--tz", type=str, default=settings.timezone_name, help="IANA timezone")
    parser.add_argument("--profile", type=Path, default=settings.profile_path, help="ATHLETE_PROFILE.md path")
    parser.add_argument("--dry-run", action="store_true", help="Parse and summarize without writing DB")
    args = parser.parse_args(argv)

    summary = run_import(
        input_dir=args.input.resolve(),
        db_path=args.db.resolve(),
        tz=ZoneInfo(args.tz),
        profile_path=args.profile.resolve(),
        dry_run=args.dry_run,
    )
    _print_summary(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
