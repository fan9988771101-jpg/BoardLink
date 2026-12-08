"""Unit and regression tests for automatic connector pairing (`boardlink.geometry.discover`)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from boardlink.cli import main as cli_main
from boardlink.geometry import (
    FpcCableType,
    FpcContactSide,
    MatingMode,
    discover_mating_config,
)
from boardlink.models import LayerSide, PadGeometry
from boardlink.parser.eprj3 import ComponentRecord, ParsedBoard

CASES_DIR = Path(__file__).resolve().parent.parent / "cases"


def test_discover_case1_b2b_mirror_without_mating_json(capsys: pytest.CaptureFixture[str]) -> None:
    proj_dir = CASES_DIR / "case1_b2b_mirror" / "project"
    cfg = discover_mating_config(proj_dir)

    assert cfg.discovered is True
    assert cfg.ambiguities == ()
    assert len(cfg.entries) == 1

    entry = cfg.entries[0]
    assert entry.board_a_name == "CASE1_1"
    assert entry.board_b_name == "CASE1_2"
    assert entry.spec.board_a_ref == "H1"
    assert entry.spec.board_b_ref == "H1"
    assert entry.spec.mode == MatingMode.B2B_FACE_TO_FACE
    assert entry.spec.rotation_offset_deg == pytest.approx(180.0)
    assert entry.spec.flip_axis == "y"
    assert cfg.discovery_notes[0]["connector_kind"] == "header_dual"
    assert cfg.discovery_notes[0]["signal_pin_count"] == 10
    assert cfg.discovery_notes[0]["pitch_mm"] == pytest.approx(2.54, abs=0.02)

    # CLI `mate --project` produces exact same pin mapping and deterministic findings as mating.json
    assert cli_main(["mate", "--project", str(proj_dir)]) == 0
    mate_auto = json.loads(capsys.readouterr().out)
    assert mate_auto["discovered"] is True
    assert mate_auto["needs_user_confirmation"] is False
    assert mate_auto["connection_count"] == 1
    conn = mate_auto["connections"][0]
    assert [(p["board_a_pin"], p["board_b_pin"]) for p in conn["pin_pairs"]] == [
        ("1", "2"),
        ("2", "1"),
        ("3", "4"),
        ("4", "3"),
        ("5", "6"),
        ("6", "5"),
        ("7", "8"),
        ("8", "7"),
        ("9", "10"),
        ("10", "9"),
    ]
    assert len(mate_auto["findings"]) == 2
    assert all(f["severity"] == "CRITICAL" for f in mate_auto["findings"])


def test_discover_case2_fpc_without_mating_json(capsys: pytest.CaptureFixture[str]) -> None:
    proj_dir = CASES_DIR / "case2_fpc_reverse" / "project"
    cfg = discover_mating_config(proj_dir)

    assert cfg.discovered is True
    assert cfg.ambiguities == ()
    assert len(cfg.entries) == 1

    entry = cfg.entries[0]
    assert entry.board_a_name == "Board1"
    assert entry.board_b_name == "Board2"
    assert entry.spec.board_a_ref == "FPC1"
    assert entry.spec.board_b_ref == "FPC1"
    assert entry.spec.mode == MatingMode.FPC
    assert entry.spec.contact_a == FpcContactSide.TOP_CONTACT
    assert entry.spec.contact_b == FpcContactSide.TOP_CONTACT
    assert entry.spec.cable_type == FpcCableType.SAME_SIDE
    assert cfg.discovery_notes[0]["connector_kind"] == "fpc"
    assert cfg.discovery_notes[0]["signal_pin_count"] == 10
    assert cfg.discovery_notes[0]["pitch_mm"] == pytest.approx(0.5, abs=0.02)

    assert cli_main(["mate", "--project", str(proj_dir)]) == 0
    mate_auto = json.loads(capsys.readouterr().out)
    conn = mate_auto["connections"][0]
    assert conn["fpc_reversed"] is True
    assert [(p["board_a_pin"], p["board_b_pin"]) for p in conn["pin_pairs"]] == [
        (str(i), str(11 - i)) for i in range(1, 11)
    ]
    assert len(mate_auto["findings"]) == 4


def test_discover_case3_mixed_signal_without_mating_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    proj_dir = CASES_DIR / "case3_mixed_signal" / "project"
    cfg = discover_mating_config(proj_dir)

    assert cfg.discovered is True
    assert cfg.ambiguities == ()
    assert len(cfg.entries) == 1

    entry = cfg.entries[0]
    assert entry.board_a_name == "Board1"
    assert entry.board_b_name == "Board2"
    # Must match 6P H1 <-> H2 and ignore Board2's 2P power header H1
    assert entry.spec.board_a_ref == "H1"
    assert entry.spec.board_b_ref == "H2"
    assert entry.spec.mode == MatingMode.B2B_SAME_ORIENTATION
    assert entry.spec.rotation_offset_deg == pytest.approx(0.0)
    assert cfg.discovery_notes[0]["connector_kind"] == "header_single"
    assert cfg.discovery_notes[0]["signal_pin_count"] == 6
    assert cfg.discovery_notes[0]["pitch_mm"] == pytest.approx(2.54, abs=0.02)

    out_dir = tmp_path / "case3_prep_auto"
    assert cli_main(["prepare", "--project", str(proj_dir), "--out-dir", str(out_dir)]) == 0
    prep_summary = json.loads(capsys.readouterr().out)
    assert prep_summary["discovered"] is True
    assert prep_summary["needs_user_confirmation"] is False
    assert prep_summary["pin_pair_count"] == 6
    assert prep_summary["deterministic_finding_count"] == 0

    blind = json.loads((out_dir / "blind_input.json").read_text(encoding="utf-8"))
    assert "case_name" not in blind
    assert "project_file" not in blind
    assert len(blind["connections"][0]["pin_pairs"]) == 6


def _make_header_comp(refdes: str, layer: LayerSide, y_mm: float = 0.0) -> ComponentRecord:
    pads = [
        PadGeometry(
            pin_number=str(i + 1),
            x_mm=i * 2.54,
            y_mm=y_mm,
            layer=layer,
            net_name=f"NET_{i + 1}",
        )
        for i in range(6)
    ]
    return ComponentRecord(
        refdes=refdes,
        device_name="HDR-1x6P",
        footprint="HDR-TH_6P-P2.54-V-M",
        pcb_id=f"pcb_{refdes}",
        layer=layer,
        x_mm=0.0,
        y_mm=y_mm,
        rotation_deg=0.0,
        pitch_mm=2.54,
        pads=pads,
    )


def test_discover_reports_ambiguity_and_prepare_prompts_confirmation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_root = tmp_path / "ambig_proj"
    fake_root.mkdir()
    manifest = fake_root / "ambig.eprj3"
    manifest.write_text("{}", encoding="utf-8")

    board_a = ParsedBoard(
        name="Main",
        project_root=fake_root,
        manifest_path=manifest,
        pcb_files=[fake_root / "pcb" / "PCB1.epcb2"],
        pad_net_count=12,
        components={
            "H1": _make_header_comp("H1", LayerSide.TOP, 0.0),
            "H3": _make_header_comp("H3", LayerSide.TOP, 10.0),
        },
    )
    board_b = ParsedBoard(
        name="Sub",
        project_root=fake_root,
        manifest_path=manifest,
        pcb_files=[fake_root / "pcb" / "PCB2.epcb2"],
        pad_net_count=6,
        components={
            "H2": _make_header_comp("H2", LayerSide.TOP, 0.0),
        },
    )

    def _fake_parse(_path: Path, *, board_name: str | None = None, require_pcb: bool = False) -> ParsedBoard:
        return board_a if board_name == "Main" else board_b

    with (
        patch("boardlink.geometry.discover.list_eprj3_boards", return_value=["Main", "Sub"]),
        patch("boardlink.geometry.discover.parse_eprj3", side_effect=_fake_parse),
    ):
        cfg = discover_mating_config(fake_root)
        assert cfg.entries == []
        assert len(cfg.ambiguities) == 1
        amb = cfg.ambiguities[0]
        assert [c["refdes"] for c in amb["candidates_a"]] == ["H1", "H3"]
        assert [c["refdes"] for c in amb["candidates_b"]] == ["H2"]

        rc = cli_main(["prepare", "--project", str(fake_root), "--out-dir", str(tmp_path / "out")])
        assert rc == 2
        out_json = json.loads(capsys.readouterr().out)
        assert out_json["ok"] is False
        assert out_json["needs_user_confirmation"] is True
        assert len(out_json["ambiguities"]) == 1
