"""Subprocess stdio MCP handshake smoke test proving zero stray stdout bytes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

EXPECTED_TOOLS = {
    "get_coaching_brief",
    "get_metric_trend",
    "save_plan_week",
    "log_session",
    "log_delayed_checkin",
    "upsert_issue",
    "log_morning_biometrics",
}


def _send_and_recv(proc: subprocess.Popen[str], msg: dict) -> dict:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    assert line.strip(), f"EOF or blank line on stdout for id={msg.get('id')}"
    obj = json.loads(line)  # Fails immediately if ANY stray log/print leaked to stdout
    assert obj.get("jsonrpc") == "2.0"
    assert obj.get("id") == msg["id"]
    return obj


def test_mcp_stdio_handshake_and_clean_stdout(temp_db: Path, tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    env = os.environ.copy()
    env.update(
        {
            "COACH_DB_PATH": str(temp_db),
            "LOG_DIR": str(log_dir),
            "ATHLETE_TIMEZONE": "Asia/Kolkata",
            "PYTHONUNBUFFERED": "1",
        }
    )

    proc = subprocess.Popen(
        [sys.executable, "-m", "src.mcp_server.server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=str(Path(__file__).resolve().parent.parent),
    )
    try:
        init_resp = _send_and_recv(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-smoke", "version": "0.1.0"},
                },
            },
        )
        assert "serverInfo" in init_resp["result"]

        assert proc.stdin is not None
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        tools_resp = _send_and_recv(
            proc,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
        assert set(tools.keys()) == EXPECTED_TOOLS
        # Verify enum JSON schema exposed cleanly for local LLM tool calling
        assert "enum" in tools["get_metric_trend"]["inputSchema"]["properties"]["metric"]

        call_resp = _send_and_recv(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_coaching_brief", "arguments": {"days": 14}},
            },
        )
        assert call_resp["result"]["isError"] is False

        save_resp = _send_and_recv(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "save_plan_week",
                    "arguments": {
                        "plans": [
                            {
                                "date": "2026-12-25",
                                "type": "walk",
                                "title": "Easy Walk",
                                "details": {"mins": 30},
                                "target_rpe": 3,
                            }
                        ]
                    },
                },
            },
        )
        assert save_resp["result"]["isError"] is False

        proc.stdin.close()
        trailing_stdout = proc.stdout.read() if proc.stdout else ""
        stderr_out = proc.stderr.read() if proc.stderr else ""
        rc = proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()

    assert rc == 0, f"stderr:\n{stderr_out}"
    assert trailing_stdout.strip() == "", f"Unexpected trailing stdout: {trailing_stdout!r}"

    # Verify logging went to logs/mcp_server.log
    log_file = log_dir / "mcp_server.log"
    assert log_file.exists()
    log_text = log_file.read_text(encoding="utf-8")
    assert "get_coaching_brief" in log_text
    assert "save_plan_week" in log_text
