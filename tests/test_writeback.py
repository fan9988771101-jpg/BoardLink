"""Offline unit tests for BoardLink M5 JLCEDA CLI bridge and writeback engine."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from boardlink.cli import main as cli_main
from boardlink.eda_cli import (
    BOARDLINK_TEXT_PREFIX,
    DEFAULT_ANNOTATION_COLOR,
    EdaCliBridge,
    EdaCliError,
    color_for_severity,
    execute_writeback,
    filter_writeback_findings,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CASE3_DIR = REPO_ROOT / "cases" / "case3_mixed_signal"
CASE3_MATING = CASE3_DIR / "mating.json"
CASE3_PROJECT = CASE3_DIR / "project"


def _make_mixed_report() -> dict[str, Any]:
    return {
        "case_name": "case3_mixed_signal",
        "board_a": "Board1",
        "board_b": "Board2",
        "findings": [
            {
                "id": "BL-ELEC-PWRGND-001",
                "category": "power_conflict",
                "severity": "CRITICAL",
                "connection_id": "conn_mixed_hdr",
                "title": "确定性电源碰撞测试项",
                "pin_pairs": ["H1.2 <-> H2.2"],
                "verdict": "DETERMINISTIC",
                "allow_writeback": True,
            },
            {
                "id": "BL-ADJ-SIG-003",
                "category": "signal_level_dir",
                "severity": "HIGH",
                "connection_id": "conn_mixed_hdr",
                "title": "CTRL_SIG 跨压域直连无电平转换",
                "pin_pairs": ["H1.5 <-> H2.5"],
                "verdict": "CONFIRMED",
                "allow_writeback": True,
            },
            {
                "id": "BL-ADJ-GEN-004",
                "category": "bus_floating",
                "severity": "MEDIUM",
                "connection_id": "conn_mixed_hdr",
                "title": "单模型存疑项不应写回",
                "pin_pairs": ["H1.6 <-> H2.6"],
                "verdict": "REVIEW_NEEDED",
                "allow_writeback": False,
            },
            {
                "id": "BL-ADJ-GEN-005",
                "category": "bus_floating",
                "severity": "INFO",
                "connection_id": "conn_mixed_hdr",
                "title": "被篡改 allow_writeback 的 REVIEW_NEEDED 项也必须被拦截",
                "pin_pairs": ["H1.1 <-> H2.1"],
                "verdict": "REVIEW_NEEDED",
                "allow_writeback": True,
            },
            {
                "id": "BL-ADJ-GEN-006",
                "category": "signal_level_dir",
                "severity": "INFO",
                "connection_id": "conn_mixed_hdr",
                "title": "已驳回项不应写回",
                "pin_pairs": ["H1.3 <-> H2.3"],
                "verdict": "REJECTED",
                "allow_writeback": False,
            },
        ],
    }


def test_verdict_gate_blocks_review_needed_and_rejected() -> None:
    report = _make_mixed_report()
    eligible, gating = filter_writeback_findings(report)

    assert [f["id"] for f in eligible] == ["BL-ELEC-PWRGND-001", "BL-ADJ-SIG-003"]
    assert gating["total_findings"] == 5
    assert gating["eligible_count"] == 2
    assert gating["skipped_count"] == 3
    assert gating["skipped_by_verdict"] == {"REVIEW_NEEDED": 2, "REJECTED": 1}
    assert gating["skipped_finding_ids"] == [
        "BL-ADJ-GEN-004",
        "BL-ADJ-GEN-005",
        "BL-ADJ-GEN-006",
    ]


def test_copy_on_write_and_inplace_cases_guard(tmp_path: Path) -> None:
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(_make_mixed_report()), encoding="utf-8")

    # 1. Refusing direct overwrite when --out-project equals the source project directory
    with pytest.raises(ValueError, match="安全门禁拦截"):
        execute_writeback(
            report_path=report_path,
            mating_path=CASE3_MATING,
            out_project=CASE3_PROJECT,
            dry_run=True,
        )

    # 2. Refusing --out-project inside `cases/`
    cases_target = REPO_ROOT / "cases" / "_forbidden_writeback_copy"
    with pytest.raises(ValueError, match="cases/"):
        execute_writeback(
            report_path=report_path,
            mating_path=CASE3_MATING,
            out_project=cases_target,
            dry_run=True,
        )

    # 3. Refusing default in-place writeback against any project under `cases/`
    with pytest.raises(ValueError, match="cases/"):
        execute_writeback(
            report_path=report_path,
            project_path=CASE3_PROJECT,
            out_project=None,
            dry_run=True,
        )


def test_dry_run_preview_does_not_spawn_cli_and_layouts_without_overlap(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "audit_report.json"
    report_path.write_text(json.dumps(_make_mixed_report()), encoding="utf-8")
    out_copy = tmp_path / "case3_dryrun_copy"

    with patch("boardlink.eda_cli.bridge.subprocess.run") as mock_run:
        result = execute_writeback(
            report_path=report_path,
            mating_path=CASE3_MATING,
            out_project=out_copy,
            dry_run=True,
        )

    mock_run.assert_not_called()
    assert result["ok"] is True
    assert result["mode"] == "dry_run"
    assert result["gating"]["eligible_count"] == 2
    assert result["gating"]["skipped_count"] == 3
    # 2 eligible findings x 2 sides (H1 + H2) = 4 additions
    assert result["annotations_to_write"] == 4
    assert result["annotations_to_remove"] == 0

    manifest_file = Path(result["manifest_files"][0])
    script_file = Path(result["script_files"][0])
    assert manifest_file.is_file()
    assert script_file.is_file()

    js_text = script_file.read_text(encoding="utf-8")
    assert "eda.sch_SourcePrimitiveText.add" in js_text
    assert "eda.sch_PrimitiveText.modify" in js_text
    assert "eda.sch_SourceDocument.waitForPersistReady" in js_text
    assert "REVIEW_NEEDED" not in js_text
    assert "REJECTED" not in js_text

    additions = result["projects"][0]["additions"]
    assert all(a["text"].startswith(BOARDLINK_TEXT_PREFIX) for a in additions)
    assert all(a["color"] == "#D92B2B" for a in additions)
    sch1_items = [a for a in additions if a["schematic_name"] == "Schematic1"]
    sch2_items = [a for a in additions if a["schematic_name"] == "Schematic2"]
    assert len(sch1_items) == 2
    assert len(sch2_items) == 2
    assert abs(sch1_items[0]["y"] - sch1_items[1]["y"]) == pytest.approx(20.0)
    assert abs(sch2_items[0]["y"] - sch2_items[1]["y"]) == pytest.approx(20.0)
    # Page-wide circuit bbox places Schematic1 below 260 (and above 190.5 A4 title block)
    # and Schematic2 strictly below 455 (U1 GND symbol at y=455..480)
    assert all(198.5 <= a["y"] < 260.0 for a in sch1_items)
    assert all(a["y"] <= 420.0 for a in sch2_items)


def test_idempotent_cleanup_and_clean_only_mode(tmp_path: Path) -> None:
    copy_dir = tmp_path / "case3_copy"
    shutil.copytree(CASE3_PROJECT, copy_dir)

    # Inject 2 existing [BoardLink] TEXT records and 1 ordinary user TEXT record into Schematic1/P1.esch2
    sch1_p1 = copy_dir / "sch" / "Schematic1" / "P1.esch2"
    existing_lines = sch1_p1.read_text(encoding="utf-8").splitlines()
    injected_lines = [
        '{"type":"TEXT","ticket":9001,"id":"blold00000000001"}||{"zIndex":10,"x":100,"y":100,"rotation":0,"value":"[BoardLink][CONFIRMED][HIGH] OLD-1: old note","color":null,"fillColor":null,"fontFamily":null,"fontSize":null,"strikeout":null,"underline":null,"italic":null,"fontWeight":null,"align":"LEFT_BOTTOM","yAxisDirection":"up"}|',
        '{"type":"TEXT","ticket":9002,"id":"blold00000000002"}||{"zIndex":11,"x":100,"y":80,"rotation":0,"value":"[BoardLink][DETERMINISTIC][CRITICAL] OLD-2: old note","color":null,"fillColor":null,"fontFamily":null,"fontSize":null,"strikeout":null,"underline":null,"italic":null,"fontWeight":null,"align":"LEFT_BOTTOM","yAxisDirection":"up"}|',
        '{"type":"TEXT","ticket":9003,"id":"usertext00000001"}||{"zIndex":12,"x":120,"y":120,"rotation":0,"value":"USER_NOTE: keep this text intact","color":null,"fillColor":null,"fontFamily":null,"fontSize":null,"strikeout":null,"underline":null,"italic":null,"fontWeight":null,"align":"LEFT_BOTTOM","yAxisDirection":"up"}|',
    ]
    sch1_p1.write_text("\n".join(existing_lines + injected_lines) + "\n", encoding="utf-8")

    # 1. Re-run with report (dry_run inspects existing copy_dir) -> removes 2 [BoardLink] texts, keeps user text
    report_path = tmp_path / "audit_report.json"
    report_path.write_text(json.dumps(_make_mixed_report()), encoding="utf-8")
    res_rerun = execute_writeback(
        report_path=report_path,
        mating_path=CASE3_MATING,
        out_project=copy_dir,
        dry_run=True,
        clean=True,
    )
    removals = res_rerun["projects"][0]["removals"]
    assert [r["primitive_id"] for r in removals] == [
        "blold00000000001",
        "blold00000000002",
    ]
    assert "usertext00000001" not in {r["primitive_id"] for r in removals}
    assert res_rerun["annotations_to_remove"] == 2
    assert res_rerun["annotations_to_write"] == 4

    # 2. Pure --clean mode without --report removes only [BoardLink] texts and adds 0 new ones
    res_clean_only = execute_writeback(
        report_path=None,
        mating_path=CASE3_MATING,
        out_project=copy_dir,
        dry_run=True,
        clean=True,
    )
    assert res_clean_only["annotations_to_remove"] == 2
    assert res_clean_only["annotations_to_write"] == 0


def test_eda_cli_bridge_windows_invariants_and_session_guard(tmp_path: Path) -> None:
    fake_exe = tmp_path / "lceda-pro.exe"
    fake_exe.write_text("", encoding="utf-8")
    bridge = EdaCliBridge(executable=str(fake_exe))

    js_file = tmp_path / "op.js"
    js_file.write_text("return { ok: true };", encoding="utf-8")
    esch_file = tmp_path / "P1.esch2"
    esch_file.write_text('{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"u1"}|\n', encoding="utf-8")

    calls: list[tuple[list[str], dict[str, Any]]] = []

    def _fake_subprocess_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, kwargs))
        sub = cmd[1]
        if sub == "open":
            payload = {
                "ok": True,
                "value": {
                    "sessionId": "cli-sess-001",
                    "renderId": 10,
                    "path": cmd[3],
                    "headless": True,
                },
            }
        elif sub == "invoke":
            payload = {"ok": True, "value": {"addedCount": 2, "removedCount": 0}}
        elif sub == "session" and cmd[2] == "list":
            payload = {
                "ok": True,
                "value": [
                    {"sessionId": "user-sess-999", "origin": "user", "status": "alive"},
                    {"sessionId": "cli-sess-001", "origin": "cli", "status": "alive"},
                ],
            }
        elif sub == "session" and cmd[2] == "close":
            payload = {"ok": True, "value": {"closed": True}}
        elif sub == "format" and cmd[2] == "validate":
            payload = {
                "ok": True,
                "value": {"ok": False, "summary": {"errors": 1}, "problems": [{"code": "ERR"}]},
            }
        else:
            payload = {"ok": True, "value": {}}

        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )

    with patch("boardlink.eda_cli.bridge.subprocess.run", side_effect=_fake_subprocess_run):
        open_res = bridge.open_project(CASE3_PROJECT, headless=True)
        assert open_res["sessionId"] == "cli-sess-001"
        assert "cli-sess-001" in bridge.owned_sessions

        inv_res = bridge.invoke_code_file("cli-sess-001", js_file)
        assert inv_res["value"]["addedCount"] == 2

        # User session close must be blocked by safety gate
        with pytest.raises(EdaCliError, match="禁止关闭用户桌面会话"):
            bridge.close_session("user-sess-999")

        close_res = bridge.close_session("cli-sess-001", destroy=True)
        assert close_res["ok"] is True
        assert "cli-sess-001" not in bridge.owned_sessions

        # format validate must inspect inner value.ok even when outer ok is True
        val_res = bridge.validate_format(esch_file)
        assert val_res["cli_ok"] is True
        assert val_res["ok"] is False

    # Verify Windows invariants: capture_output=True, text=True, encoding="utf-8", forward slashes
    for cmd, kwargs in calls:
        assert kwargs["capture_output"] is True
        assert kwargs["text"] is True
        assert kwargs["encoding"] == "utf-8"
        for arg in cmd:
            assert "\\" not in arg


def test_live_writeback_closes_cli_session_even_on_invoke_failure(tmp_path: Path) -> None:
    report_path = tmp_path / "audit_report.json"
    report_path.write_text(json.dumps(_make_mixed_report()), encoding="utf-8")
    out_copy = tmp_path / "case3_copy_err"

    fake_exe = tmp_path / "lceda-pro.exe"
    fake_exe.write_text("", encoding="utf-8")
    bridge = EdaCliBridge(executable=str(fake_exe))

    closed_sessions: list[str] = []

    def _mock_open(*args: Any, **kwargs: Any) -> dict[str, Any]:
        bridge._owned_sessions.add("cli-fail-sess")
        return {"sessionId": "cli-fail-sess"}

    def _mock_invoke(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise EdaCliError("simulated invoke failure", code="INVOKE_FAIL")

    def _mock_close(sid: str, *, destroy: bool = True, **kwargs: Any) -> dict[str, Any]:
        assert destroy is True
        closed_sessions.append(sid)
        bridge._owned_sessions.discard(sid)
        return {"ok": True}

    with (
        patch.object(bridge, "find_active_project_session", return_value=None),
        patch.object(bridge, "open_project", side_effect=_mock_open),
        patch.object(bridge, "invoke_code_file", side_effect=_mock_invoke),
        patch.object(bridge, "close_session", side_effect=_mock_close),
    ):
        with pytest.raises(EdaCliError, match="simulated invoke failure"):
            execute_writeback(
                report_path=report_path,
                mating_path=CASE3_MATING,
                out_project=out_copy,
                dry_run=False,
                bridge=bridge,
            )

    assert closed_sessions == ["cli-fail-sess"]


def test_cli_writeback_dry_run_and_validation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report_path = tmp_path / "audit_report.json"
    report_path.write_text(json.dumps(_make_mixed_report()), encoding="utf-8")
    out_copy = tmp_path / "cli_dryrun"

    rc = cli_main(
        [
            "writeback",
            "--report",
            str(report_path),
            "--mating",
            str(CASE3_MATING),
            "--out-project",
            str(out_copy),
            "--dry-run",
        ]
    )
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["ok"] is True
    assert captured["mode"] == "dry_run"
    assert captured["gating"]["skipped_count"] == 3
    assert captured["annotations_to_write"] == 4

    # Omitting --report without --clean must fail with exit code 2
    rc_err = cli_main(
        [
            "writeback",
            "--mating",
            str(CASE3_MATING),
            "--out-project",
            str(out_copy),
        ]
    )
    assert rc_err == 2


def test_inplace_writeback_colors_and_clean_only_with_project_flag(tmp_path: Path) -> None:
    user_proj = tmp_path / "my_case3_board"
    shutil.copytree(CASE3_PROJECT, user_proj)

    report = {
        "case_name": "case3_mixed_signal",
        "board_a": "Board1",
        "board_b": "Board2",
        "findings": [
            {
                "id": "BL-ADJ-SIG-001",
                "category": "signal_level_dir",
                "severity": "HIGH",
                "connection_id": "conn_H1_H2",
                "title": "CTRL_SIG 跨压域直连",
                "pin_pairs": ["H1.5 <-> H2.5"],
                "verdict": "CONFIRMED",
                "allow_writeback": True,
            },
            {
                "id": "BL-ADJ-BUS-002",
                "category": "bus_floating",
                "severity": "MEDIUM",
                "connection_id": "conn_H1_H2",
                "title": "I2C 总线缺失上拉",
                "pin_pairs": ["H1.3 <-> H2.3", "H1.4 <-> H2.4"],
                "verdict": "CONFIRMED",
                "allow_writeback": True,
            },
        ],
    }
    report_path = tmp_path / "audit_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

    res = execute_writeback(
        report_path=report_path,
        project_path=user_proj,
        out_project=None,
        dry_run=True,
    )
    assert res["ok"] is True
    assert res["write_target_mode"] == "in_place"
    assert res["projects"][0]["in_place"] is True
    # Sidecar scripts/manifests must not pollute the hardware project directory
    assert not any(user_proj.glob("boardlink_writeback_*"))

    additions = res["projects"][0]["additions"]
    by_fid = {a["finding_id"]: a for a in additions}
    assert by_fid["BL-ADJ-SIG-001"]["color"] == "#D92B2B"
    assert by_fid["BL-ADJ-BUS-002"]["color"] == "#D97706"
    assert color_for_severity("CRITICAL") == "#D92B2B"
    assert color_for_severity("HIGH") == "#D92B2B"
    assert color_for_severity("MEDIUM") == "#D97706"
    assert DEFAULT_ANNOTATION_COLOR == "#D92B2B"

    # Pure --clean with --project and no --out-project / --mating works cleanly
    sch1_p1 = user_proj / "sch" / "Schematic1" / "P1.esch2"
    lines = sch1_p1.read_text(encoding="utf-8").splitlines()
    lines.append(
        '{"type":"TEXT","ticket":9001,"id":"blold00000000001"}||{"zIndex":10,"x":125,"y":238,"rotation":0,"value":"[BoardLink][CONFIRMED][HIGH] OLD-1: old","color":"#D92B2B","fillColor":"#D92B2B","fontFamily":null,"fontSize":null,"strikeout":null,"underline":null,"italic":null,"fontWeight":null,"align":"LEFT_BOTTOM","yAxisDirection":"up"}|'
    )
    sch1_p1.write_text("\n".join(lines) + "\n", encoding="utf-8")
    clean_res = execute_writeback(
        report_path=None,
        project_path=user_proj,
        out_project=None,
        clean=True,
        dry_run=True,
    )
    assert clean_res["write_target_mode"] == "in_place"
    assert clean_res["annotations_to_remove"] == 1
    assert clean_res["annotations_to_write"] == 0


def test_user_session_reuse_never_closes_user_session(tmp_path: Path) -> None:
    user_proj = tmp_path / "open_user_proj"
    shutil.copytree(CASE3_PROJECT, user_proj)
    report_path = tmp_path / "audit_report.json"
    report_path.write_text(json.dumps(_make_mixed_report()), encoding="utf-8")

    fake_exe = tmp_path / "lceda-pro.exe"
    fake_exe.write_text("", encoding="utf-8")
    bridge = EdaCliBridge(executable=str(fake_exe))

    with (
        patch.object(
            bridge,
            "find_active_project_session",
            return_value={
                "sessionId": "user-live-001",
                "origin": "user",
                "status": "alive",
                "title": "case3",
            },
        ),
        patch.object(bridge, "open_project") as mock_open,
        patch.object(
            bridge,
            "invoke_code_file",
            return_value={"ok": True, "value": {"addedCount": 4, "removedCount": 0}},
        ) as mock_invoke,
        patch.object(bridge, "close_session") as mock_close,
        patch.object(
            bridge,
            "validate_format",
            return_value={"ok": True, "cli_ok": True, "summary": {"error": 0}},
        ),
    ):
        res = execute_writeback(
            report_path=report_path,
            project_path=user_proj,
            out_project=None,
            dry_run=False,
            bridge=bridge,
        )

    mock_open.assert_not_called()
    mock_close.assert_not_called()
    mock_invoke.assert_called_once()
    assert mock_invoke.call_args.args[0] == "user-live-001"
    assert res["ok"] is True
    assert res["write_target_mode"] == "in_place"
    assert res["projects"][0]["session_id"] == "user-live-001"
    assert res["projects"][0]["session_origin"] == "user"
    assert res["projects"][0]["reused_user_session"] is True
    script_js = Path(res["script_files"][0]).read_text(encoding="utf-8")
    assert '"closeTabs": false' in script_js
    assert "if (syncTry === 3 || syncTry === 7)" in script_js
    assert "if (PLAN.closeTabs)" in script_js
