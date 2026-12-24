"""Unit and integration tests for the idempotent Google Health / Fitbit ETL pipeline."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.db.schema import init_db
from src.db.seed_profile import seed_profile
from src.etl.import_takeout import run_import
from src.etl.rolling import recompute_rolling_metrics
from src.etl.timestamps import parse_daily_summary_date, to_local_date
from tests.conftest import IST, PROFILE_PATH, write_zip_entries


def test_timezone_boundary_and_literal_daily_date() -> None:
    # 18:15 UTC = 23:45 IST (same day); 18:45 UTC = 00:15 IST (next day)
    assert to_local_date("2026-10-22T18:15:00Z", IST) == "2026-10-22"
    assert to_local_date("2026-10-22T18:45:00Z", IST) == "2026-10-23"
    # Midnight UTC daily summary stays literal even if caller uses negative UTC offset
    assert parse_daily_summary_date("2026-10-23T00:00:00Z") == "2026-10-23"
    assert parse_daily_summary_date("2026-10-29") == "2026-10-29"
    # Verify negative TZ does shift intraday timestamp properly
    ny = ZoneInfo("America/New_York")
    assert to_local_date("2026-10-23T02:00:00Z", ny) == "2026-10-22"


def test_profile_seeding_from_example_and_preserves_updates(tmp_path: Path) -> None:
    db_path = tmp_path / "coach.db"
    conn = init_db(db_path)
    seed_profile(conn, PROFILE_PATH)
    areas = {r["area"] for r in conn.execute("SELECT area FROM active_issues").fetchall()}
    assert {"Right Knee", "Left Calf"}.issubset(areas)

    # Modify an issue and verify re-seeding never clobbers user changes
    conn.execute(
        "UPDATE active_issues SET status = 'active', severity = 6 WHERE area = 'Right Knee'"
    )
    conn.commit()
    seed_profile(conn, PROFILE_PATH)
    row = conn.execute(
        "SELECT status, severity FROM active_issues WHERE area = 'Right Knee'"
    ).fetchone()
    assert row["status"] == "active"
    assert row["severity"] == 6
    conn.close()


def test_cumulative_import_idempotent_tz_sleep_and_exercises(tmp_path: Path) -> None:
    takeouts = tmp_path / "takeouts"
    db_path = tmp_path / "coach.db"

    # Older October export (rhr 2026-10-23 = 69.02, CoachingContext 8-col, Glucose no data)
    oct_entries = {
        "Takeout/Google Health/Biometrics/Glucose 200706.csv": "no data\n",
        "Takeout/Google Health/Health Fitness Data_GoogleData/CoachingContextHistory.csv": (
            "coaching_context_id,start_timestamp,start_timestamp_civil_time,end_timestamp,"
            "end_timestamp_civil_time,create_timestamp,last_updated_timestamp,context\n"
            "c1,2026-10-21T18:30:00Z,2026-10-22T00:00:00,2026-10-25T18:30:00Z,"
            "2026-10-26T00:00:00,2026-10-22T10:00:00Z,2026-10-22T10:00:00Z,ctx\n"
        ),
        "Takeout/Google Health/Physical Activity_GoogleData/Daily Resting Heart Rate/daily_resting_heart_rate.csv": (
            "timestamp,beats per minute,data source\n"
            "2026-10-22T00:00:00Z,74.0,Google Health App\n"
            "2026-10-23T00:00:00Z,69.02,Google Health App\n"
        ),
        "Takeout/Google Health/Physical Activity_GoogleData/Daily Heart Rate Variability/daily_heart_rate_variability.csv": (
            "timestamp,average heart rate variability milliseconds,non rem heart rate beats per minute,entropy,"
            "deep sleep root mean square of successive differences milliseconds,data source\n"
            "2026-10-23T00:00:00Z,31.3,61.7,2.412,34.3,Google Health App\n"
        ),
        # Steps straddling IST midnight + exact timestamp multi-source collision
        "Takeout/Google Health/Physical Activity_GoogleData/Steps/steps_2026-10-01.csv": (
            "timestamp,steps,data source\n"
            "2026-10-22T18:15:00Z,100,Phone Health Kit\n"   # -> 2026-10-22 IST
            "2026-10-22T18:15:00Z,120,Fitbit Air\n"         # collision -> Fitbit Air wins (120)
            "2026-10-22T18:45:00Z,50,Google Health App\n"   # -> 2026-10-23 IST
        ),
        # AZM sums `total minutes` (not row count)
        "Takeout/Google Health/Physical Activity_GoogleData/Active Zone Minutes/active_zone_minutes_2026-10-01.csv": (
            "timestamp,heart rate zone,total minutes,data source\n"
            "2026-10-22T18:20:00Z,FAT_BURN,1,Fitbit Air\n"   # -> 2026-10-22 IST
            "2026-10-22T18:50:00Z,CARDIO,2,Fitbit Air\n"     # -> 2026-10-23 IST
        ),
        # Sleep 1 (score present, rem_sleep_percent -> rem_mins, -2 sentinel on duration_score)
        # Sleep 2 (no score -> fallback to UserSleepStages)
        "Takeout/Google Health/Health Fitness Data_GoogleData/UserSleeps_2026-10-22.csv": (
            "sleep_id,sleep_type,minutes_in_sleep_period,minutes_after_wake_up,minutes_to_fall_asleep,"
            "minutes_asleep,minutes_awake,minutes_longest_awakening,minutes_to_persistent_sleep,"
            "start_utc_offset,sleep_start,end_utc_offset,sleep_end,data_source,algorithm_version,"
            "sleep_created,sleep_last_updated\n"
            "s1,STAGES,450,0,0,420,30,0,0,+05:30,2026-10-22T21:50:00Z,+05:30,2026-10-23T05:15:00Z,"
            "DERIVED,v2,2026-10-23T05:20:00Z,2026-10-23T09:00:00Z\n"
            "s2,STAGES,380,0,0,360,20,0,0,+05:30,2026-10-23T22:00:00Z,+05:30,2026-10-24T04:20:00Z,"
            "DERIVED,v2,2026-10-24T04:30:00Z,2026-10-24T04:30:00Z\n"
            # Short nap waking on 2026-10-23 -> sums with s1
            "s1nap,CLASSIC,30,0,0,30,0,0,0,+05:30,2026-10-23T09:00:00Z,+05:30,2026-10-23T09:30:00Z,"
            "DERIVED,v1,2026-10-23T09:35:00Z,2026-10-23T09:35:00Z\n"
        ),
        "Takeout/Google Health/Health Fitness Data_GoogleData/UserSleepScores_2026-10-22.csv": (
            "sleep_id,sleep_score_id,data_source,score_utc_offset,score_time,overall_score,"
            "duration_score,composition_score,revitalization_score,sleep_time_minutes,"
            "deep_sleep_minutes,rem_sleep_percent,resting_heart_rate,sleep_goal_minutes,"
            "waso_count_long_wakes,waso_count_all_wake_time,restlessness_normalized,"
            "hr_below_resting_hr,sleep_score_created,sleep_score_last_updated\n"
            "s1,sc1,DERIVED,+05:30,2026-10-23T05:15:00Z,84.5,-2,-2,-2,420,90,20.0,69,420,1,10,0.1,0.9,"
            "2026-10-23T05:20:00Z,2026-10-23T05:20:00Z\n"
        ),
        "Takeout/Google Health/Health Fitness Data_GoogleData/UserSleepStages_2026-10-22.csv": (
            "sleep_id,sleep_stage_id,sleep_stage_type,start_utc_offset,sleep_stage_start,"
            "end_utc_offset,sleep_stage_end,data_source,algorithm_version,sleep_stage_created,"
            "sleep_stage_last_updated\n"
            "s2,st1,DEEP,+05:30,2026-10-23T22:00:00Z,+05:30,2026-10-23T23:00:00Z,DERIVED,v1,"
            "2026-10-24T04:30:00Z,2026-10-24T04:30:00Z\n"
            "s2,st2,REM,+05:30,2026-10-24T02:00:00Z,+05:30,2026-10-24T03:15:00Z,DERIVED,v1,"
            "2026-10-24T04:30:00Z,2026-10-24T04:30:00Z\n"
        ),
        # Skin temp with NaN + Weight in grams
        "Takeout/Google Health/Physical Activity_GoogleData/Daily Sleep Temperature Derivations/daily_sleep_temperature_derivations.csv": (
            "timestamp,nightly temperature celsius,baseline temperature celsius,relative nightly stddev 30d celsius,data source\n"
            "2026-10-23T00:00:00Z,31.8,NaN,NaN,Google Health App\n"
            "2026-10-24T00:00:00Z,NaN,NaN,NaN,Google Health App\n"
        ),
        "Takeout/Google Health/Physical Activity_GoogleData/Weight/weight.csv": (
            "timestamp,weight grams,data source\n"
            "2026-10-22T08:55:00Z,75000,Google Health App\n"
        ),
        # UserExercises: UNSPECIFIED kept, USER_DELETED skipped, manually_logged_* coalesced
        "Takeout/Google Health/Health Fitness Data_GoogleData/UserExercises_2026-10-22.csv": (
            "exercise_id,exercise_start,exercise_end,activity_name,log_type,deletion_reason,"
            "summary_steps,tracker_total_steps,manually_logged_total_steps,"
            "summary_distance_mm,tracker_total_distance_mm,manually_logged_total_distance_mm\n"
            "ex1,2026-10-22T12:48:00Z,2026-10-22T13:48:00Z,Outdoor Walk,AUTO_DETECTED,UNSPECIFIED,"
            ",,, , ,5060000\n"
            "ex2,2026-10-23T12:00:00Z,2026-10-23T12:30:00Z,Run,MANUAL,USER_DELETED,1000,,,,,\n"
        ),
        # Replace ex1 cleanly with numeric steps
    }
    oct_entries["Takeout/Google Health/Health Fitness Data_GoogleData/UserExercises_2026-10-22.csv"] = (
        "exercise_id,exercise_start,exercise_end,activity_name,log_type,deletion_reason,"
        "summary_steps,tracker_total_steps,manually_logged_total_steps,"
        "summary_distance_mm,tracker_total_distance_mm,manually_logged_total_distance_mm\n"
        "ex1,2026-10-22T12:48:00Z,2026-10-22T13:48:00Z,Outdoor Walk,AUTO_DETECTED,UNSPECIFIED,"
        ",,6651,,,5060000\n"
        "ex2,2026-10-23T12:00:00Z,2026-10-23T12:30:00Z,Run,MANUAL,USER_DELETED,1000,,,,,\n"
    )
    write_zip_entries(takeouts / "takeout-20261023T090000Z-1-001.zip", oct_entries)

    # Newer December export revising rhr for 2026-10-23 (69.02 -> 68.8) + schema-drifted CoachingContext + unrecognized file
    dec_entries = {
        "takeout-20261223T085719Z-1-001/Takeout/Google Health/Health Fitness Data_GoogleData/CoachingContextHistory.csv": (
            "coaching_context_id,start_timestamp,start_utc_offset_minutes,start_timestamp_civil_time,"
            "end_timestamp,end_utc_offset_minutes,end_timestamp_civil_time,create_timestamp,"
            "last_updated_timestamp,context\n"
            "c1,2026-10-21T18:30:00Z,330,2026-10-22T00:00:00,2026-10-25T18:30:00Z,330,"
            "2026-10-26T00:00:00,2026-10-22T10:00:00Z,2026-10-22T10:00:00Z,ctx\n"
        ),
        "takeout-20261223T085719Z-1-001/Takeout/Google Health/Physical Activity_GoogleData/Daily Resting Heart Rate/daily_resting_heart_rate.csv": (
            "timestamp,beats per minute,data source\n"
            "2026-10-23T00:00:00Z,68.8,Google Health App\n"
        ),
        "takeout-20261223T085719Z-1-001/Takeout/Google Health/Physical Activity_GoogleData/Daily Readiness/daily_readiness.csv": (
            "timestamp,score,type,data source\n"
            "2026-10-23,65,HIGH,Google Health App\n"
        ),
        "takeout-20261223T085719Z-1-001/Takeout/Google Health/Physical Activity_GoogleData/Steps/steps_2026-10-01.csv": (
            "timestamp,steps,data source\n"
            "2026-10-22T18:15:00Z,120,Fitbit Air\n"
            "2026-10-22T18:45:00Z,50,Google Health App\n"
        ),
        "takeout-20261223T085719Z-1-001/Takeout/Google Health/Health Fitness Data_GoogleData/WorkoutSummariesAndRounds.csv": (
            "workout_name,workout_summary_status,workout_summary_type,workout_summary_source,"
            "interval_start,interval_end,total_weight_kg,rate_perceived_exertion,segment_name\n"
            "Mobility A,WORKOUT_SUMMARY_STATUS_COMPLETED,WORKOUT_SUMMARY_TYPE_MIXED,DEVICE,"
            "2026-10-24T10:00:00Z,2026-10-24T10:15:00Z,0,0,Ankle roll\n"
            "Mobility A,WORKOUT_SUMMARY_STATUS_COMPLETED,WORKOUT_SUMMARY_TYPE_MIXED,DEVICE,"
            "2026-10-24T10:00:00Z,2026-10-24T10:15:00Z,0,0,Quad stretch\n"
            "Mobility A,WORKOUT_SUMMARY_STATUS_COMPLETED,WORKOUT_SUMMARY_TYPE_MIXED,DEVICE,"
            "2026-10-24T10:00:00Z,2026-10-24T10:15:00Z,0,0,Rest\n"
        ),
        "takeout-20261223T085719Z-1-001/Takeout/Google Health/Physical Activity_GoogleData/Mystery Sleep/mystery.csv": (
            "timestamp,value\n2026-10-23,1\n"
        ),
    }
    write_zip_entries(takeouts / "takeout-20261223T090000Z-1-001.zip", dec_entries)

    # Dry run must not create coach.db
    dry = run_import(takeouts, db_path, IST, PROFILE_PATH, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["rows_upserted"] == 3
    assert dry["workouts_upserted"] == 2  # ex1 + Mobility A (ex2 deleted)
    assert any("mystery.csv" in u for u in dry["unrecognized_files"])
    assert not db_path.exists()

    # Real import twice -> strictly idempotent
    run_import(takeouts, db_path, IST, PROFILE_PATH, dry_run=False)
    run_import(takeouts, db_path, IST, PROFILE_PATH, dry_run=False)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = {r["date"]: dict(r) for r in conn.execute("SELECT * FROM daily_biometrics").fetchall()}
    assert len(rows) == 3

    # 2026-10-22: Fitbit Air won collision (120 steps, not 220), AZM=1, weight=75.0
    assert rows["2026-10-22"]["steps"] == 120
    assert rows["2026-10-22"]["active_zone_mins"] == 1
    assert rows["2026-10-22"]["weight_kg"] == 75.0

    # 2026-10-23: revised rhr=68.8, steps=50, azm=2, sleep=420+30 nap=450, deep=90, rem=84, score=84.5
    assert rows["2026-10-23"]["rhr"] == 68.8
    assert rows["2026-10-23"]["hrv"] == 31.3
    assert rows["2026-10-23"]["steps"] == 50
    assert rows["2026-10-23"]["active_zone_mins"] == 2
    assert rows["2026-10-23"]["sleep_mins"] == 450
    assert rows["2026-10-23"]["deep_mins"] == 90
    assert rows["2026-10-23"]["rem_mins"] == 84
    assert rows["2026-10-23"]["sleep_score"] == 84.5
    assert rows["2026-10-23"]["readiness_score"] == 65
    assert rows["2026-10-23"]["skin_temp_c"] == 31.8

    # 2026-10-24: stage fallback (deep=60, rem=75), NaN skin_temp -> NULL
    assert rows["2026-10-24"]["sleep_mins"] == 360
    assert rows["2026-10-24"]["deep_mins"] == 60
    assert rows["2026-10-24"]["rem_mins"] == 75
    assert rows["2026-10-24"]["skin_temp_c"] is None

    # Workouts deduplicated & coalesced
    workouts = {r["workout_key"]: dict(r) for r in conn.execute("SELECT * FROM imported_workouts").fetchall()}
    assert len(workouts) == 2
    assert "ex2" not in workouts
    assert workouts["ex1"]["steps"] == 6651
    assert workouts["ex1"]["distance_m"] == 5060.0
    mob = next(w for k, w in workouts.items() if k != "ex1")
    assert json.loads(mob["segments_json"]) == ["Ankle roll", "Quad stretch"]
    conn.close()


def test_legacy_fitbit_json_and_rolling_averages(tmp_path: Path) -> None:
    takeouts = tmp_path / "legacy"
    db_path = tmp_path / "coach.db"
    sleep_json = [
        {
            "logId": 12345,
            "dateOfSleep": "2026-10-25",
            "endTime": "2026-10-25T07:10:00.000",
            "minutesAsleep": 410,
            "type": "stages",
            "levels": {"summary": {"deep": {"minutes": 70}, "rem": {"minutes": 95}}},
        }
    ]
    rhr_json = [{"dateTime": "10/25/26 00:00:00", "value": {"restingHeartRate": 62.0}}]
    steps_json = [{"dateTime": "10/24/26 19:00:00", "value": "300"}]  # 19:00 UTC -> 2026-10-25 IST
    write_zip_entries(
        takeouts / "fitbit_legacy.zip",
        {
            "Takeout/Fitbit/Global Export Data/sleep-2026-10-25.json": json.dumps(sleep_json),
            "Takeout/Fitbit/Global Export Data/resting_heart_rate-2026-10-25.json": json.dumps(rhr_json),
            "Takeout/Fitbit/Global Export Data/steps-2026-10-25.json": json.dumps(steps_json),
        },
    )
    run_import(takeouts, db_path, IST, PROFILE_PATH)

    conn = init_db(db_path)
    row = conn.execute("SELECT * FROM daily_biometrics WHERE date = '2026-10-25'").fetchone()
    assert row["rhr"] == 62.0
    assert row["sleep_mins"] == 410
    assert row["deep_mins"] == 70
    assert row["rem_mins"] == 95
    assert row["steps"] == 300

    # Insert 10 days of known RHR values and verify trailing 7d / 28d averages
    start = date(2026, 11, 1)
    for i in range(10):
        d = (start + timedelta(days=i)).isoformat()
        conn.execute(
            "INSERT INTO daily_biometrics (date, rhr, source, updated_at) VALUES (?, ?, 'takeout', '2026-11-11T00:00:00Z')",
            (d, 60.0 + i),
        )
    conn.commit()
    recompute_rolling_metrics(conn)
    day10 = conn.execute("SELECT rhr_7d_avg, rhr_28d_avg FROM daily_biometrics WHERE date = '2026-11-10'").fetchone()
    assert day10["rhr_7d_avg"] == 66.0  # mean(63..69)
    assert day10["rhr_28d_avg"] == 64.27  # mean(62 + 60..69) = 707/11 = 64.27
    conn.close()


def test_overlapping_duplicate_sleep_ids_deduped_while_naps_sum(tmp_path: Path) -> None:
    """Google Health exports can emit two overlapping sleep_ids (v1+v2 or STAGES+CLASSIC) for one night."""
    takeouts = tmp_path / "dup_sleep"
    db_path = tmp_path / "coach.db"
    write_zip_entries(
        takeouts / "takeout-20261223T090000Z-1-001.zip",
        {
            "Takeout/Google Health/Health Fitness Data_GoogleData/UserSleeps_2026-10-22.csv": (
                "sleep_id,sleep_type,minutes_in_sleep_period,minutes_after_wake_up,minutes_to_fall_asleep,"
                "minutes_asleep,minutes_awake,minutes_longest_awakening,minutes_to_persistent_sleep,"
                "start_utc_offset,sleep_start,end_utc_offset,sleep_end,data_source,algorithm_version,"
                "sleep_created,sleep_last_updated\n"
                # v1 STAGES (older)
                "s_v1,STAGES,480,0,0,460,20,0,0,+05:30,2026-12-22T21:30:00Z,+05:30,2026-12-23T05:30:00Z,"
                "DERIVED,sleep_session_v1,2026-12-23T05:40:00Z,2026-12-23T05:40:00Z\n"
                # v2 STAGES (newer, overlapping same night -> must win, NOT sum!)
                "s_v2,STAGES,485,0,0,479,6,0,0,+05:30,2026-12-22T21:31:00Z,+05:30,2026-12-23T05:36:00Z,"
                "DERIVED,sleep_session_v2,2026-12-23T06:00:00Z,2026-12-23T06:00:00Z\n"
                # CLASSIC overlapping same night (must be dropped, NOT sum!)
                "s_cls,CLASSIC,475,0,0,475,0,0,0,+05:30,2026-12-22T21:35:00Z,+05:30,2026-12-23T05:30:00Z,"
                "DERIVED,sleep_session_v1,2026-12-23T05:45:00Z,2026-12-23T05:45:00Z\n"
                # Real afternoon nap on same wake date (0% overlap -> MUST sum!)
                "s_nap,CLASSIC,30,0,0,30,0,0,0,+05:30,2026-12-23T09:00:00Z,+05:30,2026-12-23T09:30:00Z,"
                "DERIVED,sleep_session_v1,2026-12-23T09:35:00Z,2026-12-23T09:35:00Z\n"
            ),
            "Takeout/Google Health/Health Fitness Data_GoogleData/UserSleepScores_2026-10-22.csv": (
                "sleep_id,sleep_score_id,data_source,score_utc_offset,score_time,overall_score,"
                "duration_score,composition_score,revitalization_score,sleep_time_minutes,"
                "deep_sleep_minutes,rem_sleep_percent,resting_heart_rate,sleep_goal_minutes,"
                "waso_count_long_wakes,waso_count_all_wake_time,restlessness_normalized,"
                "hr_below_resting_hr,sleep_score_created,sleep_score_last_updated\n"
                "s_v1,sc1,DERIVED,+05:30,2026-12-23T05:30:00Z,82.0,-2,-2,-2,460,90,18.0,72,420,1,10,0.1,0.9,"
                "2026-12-23T05:40:00Z,2026-12-23T05:40:00Z\n"
                "s_v2,sc2,DERIVED,+05:30,2026-12-23T05:36:00Z,86.8,-2,-2,-2,479,92,17.7,72,420,1,10,0.1,0.9,"
                "2026-12-23T06:00:00Z,2026-12-23T06:00:00Z\n"
            ),
        },
    )
    run_import(takeouts, db_path, IST, PROFILE_PATH)
    conn = init_db(db_path)
    row = conn.execute("SELECT * FROM daily_biometrics WHERE date = '2026-12-23'").fetchone()
    assert row["sleep_mins"] == 509  # 479 (v2) + 30 (nap), NOT 1444
    assert row["deep_mins"] == 92    # v2 only, NOT 182
    assert row["rem_mins"] == 85     # round(479 * 17.7 / 100) = 85, NOT 168
    assert row["sleep_score"] == 86.8
    conn.close()
