"""Unit tests for M2 geometry engine, pad preprocessing, physical rules, and `boardlink mate`."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from boardlink import cli
from boardlink.geometry import (
    FpcCableType,
    FpcContactSide,
    MatingMode,
    MatingSpec,
    filter_signal_pads,
    mate_connectors,
)
from boardlink.models import (
    ConnectorSpec,
    DefectCategory,
    LayerSide,
    PadGeometry,
    Severity,
    Verdict,
)
from boardlink.parser.eprj3 import parse_eprj3
from boardlink.rules import check_physical_mating


def _rec(header: dict, data: dict | None = None) -> str:
    h = json.dumps(header, separators=(",", ":"), ensure_ascii=False)
    if data is None:
        return f"{h}|||\n"
    d = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return f"{h}||{d}|\n"


def _make_2x5_pads(
    *,
    layer: LayerSide,
    pitch_mm: float = 2.54,
    mirrored_x: bool = False,
    offset_x_mm: float = 0.0,
    offset_y_mm: float = 0.0,
    rotate_deg: float = 0.0,
    nets: dict[str, str] | None = None,
) -> list[PadGeometry]:
    """Generate a 2x5 dual-row header pad layout (odd left, even right unless mirrored)."""
    pads: list[PadGeometry] = []
    rad = math.radians(rotate_deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    half_x = pitch_mm / 2.0
    for row in range(5):
        ly = (2 - row) * pitch_mm
        for col in range(2):
            pin_num = str(row * 2 + col + 1)
            lx = -half_x if col == 0 else half_x
            if mirrored_x:
                lx = -lx
            rx = lx * cos_a - ly * sin_a + offset_x_mm
            ry = lx * sin_a + ly * cos_a + offset_y_mm
            net = nets.get(pin_num, f"NET_{pin_num}") if nets else f"NET_{pin_num}"
            pads.append(
                PadGeometry(
                    pin_number=pin_num,
                    x_mm=rx,
                    y_mm=ry,
                    layer=layer,
                    net_name=net,
                    pin_name=pin_num,
                )
            )
    return pads


def _make_1d_fpc_pads(
    *,
    pin_count: int = 10,
    pitch_mm: float = 0.5,
    rotate_deg: float = 0.0,
    offset_x_mm: float = 0.0,
    offset_y_mm: float = 0.0,
    shuffle_order: bool = False,
) -> list[PadGeometry]:
    rad = math.radians(rotate_deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    mid = (pin_count - 1) / 2.0
    pads: list[PadGeometry] = []
    for idx in range(pin_count):
        lx = (idx - mid) * pitch_mm
        ly = 0.0
        rx = lx * cos_a - ly * sin_a + offset_x_mm
        ry = lx * sin_a + ly * cos_a + offset_y_mm
        pin_num = str(idx + 1)
        pads.append(
            PadGeometry(
                pin_number=pin_num,
                x_mm=rx,
                y_mm=ry,
                layer=LayerSide.TOP,
                net_name=f"SIG_{pin_num}",
                pin_name=f"P{pin_num}",
            )
        )
    if shuffle_order:
        # Deliberately put "10" before "2" and reverse chunks to defeat string sorting
        pads = list(reversed(pads[:5])) + list(reversed(pads[5:]))
    return pads


def _build_header_eprj3(
    root: Path,
    *,
    name: str,
    refdes: str,
    layer_id: int,
    pitch_mil: float,
    nets: dict[str, str],
    include_pcb: bool = True,
    include_pad_net: bool = True,
    pin_count: int = 10,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "sch" / "Schematic1").mkdir(parents=True, exist_ok=True)
    manifest = {"name": name, "format": "folder", "profile": {"schematics": {}, "pcbs": {}}}
    (root / f"{name}.eprj3").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    sch_lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "SCH_PAGE", "uuid": "page_1"}),
        _rec(
            {"type": "COMPONENT", "ticket": 2, "id": "c_j"},
            {"x": 100, "y": 100, "rotation": 0, "attrs": {"DeviceName": json.dumps({"name": "HDR-2x5"})}},
        ),
        _rec({"type": "ATTR", "ticket": 3, "id": "a_j"}, {"parentId": "c_j", "key": "Designator", "value": refdes}),
    ]
    (root / "sch" / "Schematic1" / "P1.esch2").write_text("".join(sch_lines), encoding="utf-8")

    if include_pcb:
        (root / "pcb").mkdir(parents=True, exist_ok=True)
        pcb_lines = [
            _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "FOOTPRINT", "uuid": "fp_hdr"}),
            _rec({"type": "META", "ticket": 2, "id": "META"}, {"title": f"HDR-2x5-P{pitch_mil}mil"}),
        ]
        half_x = pitch_mil / 2.0
        rows = pin_count // 2
        ticket = 3
        for idx in range(pin_count):
            row = idx // 2
            col = idx % 2
            lx = -half_x if col == 0 else half_x
            ly = ((rows - 1) / 2.0 - row) * pitch_mil
            pin_num = str(idx + 1)
            pcb_lines.append(
                _rec(
                    {"type": "PAD", "ticket": ticket, "id": f"pad_{pin_num}"},
                    {"num": pin_num, "centerX": lx, "centerY": ly, "layerId": 12},
                )
            )
            ticket += 1

        pcb_lines.extend(
            [
                _rec({"type": "DOCHEAD", "ticket": ticket}, {"docType": "PCB", "uuid": "pcb_1"}),
                _rec(
                    {"type": "COMPONENT", "ticket": ticket + 1, "id": "pc_j"},
                    {"layerId": layer_id, "x": 1000, "y": 1000, "angle": 0, "attrs": {}},
                ),
                _rec(
                    {"type": "ATTR", "ticket": ticket + 2, "id": "pa_d"},
                    {"parentId": "pc_j", "key": "Designator", "value": refdes},
                ),
                _rec(
                    {"type": "ATTR", "ticket": ticket + 3, "id": "pa_f"},
                    {"parentId": "pc_j", "key": "Footprint", "value": "fp_hdr"},
                ),
            ]
        )
        ticket += 4
        if include_pad_net:
            for idx in range(pin_count):
                pin_num = str(idx + 1)
                pcb_lines.append(
                    _rec(
                        {
                            "type": "PAD_NET",
                            "ticket": ticket,
                            "id": json.dumps(["PAD_NET", "pc_j", pin_num, f"pad_{pin_num}"]),
                        },
                        {"padNet": nets.get(pin_num, "")},
                    )
                )
                ticket += 1

        (root / "pcb" / "PCB1.epcb2").write_text("".join(pcb_lines), encoding="utf-8")
    return root


class TestGeometryAndPhysicalRules(unittest.TestCase):
    def test_b2b_2x5_face_to_face_mirrored_vs_unmirrored(self) -> None:
        nets_a = {
            "1": "3V3",
            "2": "GND",
            "3": "UART_TX",
            "4": "UART_RX",
            "5": "SPI_SCK",
            "6": "SPI_MOSI",
            "7": "SPI_MISO",
            "8": "SPI_CS",
            "9": "I2C_SCL",
            "10": "I2C_SDA",
        }
        nets_b = dict(nets_a)

        # Scenario 1: Correctly mirrored mating pair (Board A BOTTOM pre-mirrored footprint vs Board B TOP)
        # JLCEDA BOTTOM placement already mirrors local X once; a pre-mirrored footprint cancels that so
        # its TOP-view layout matches Board B TOP (`mirrored_x=False`) and opposite-layer mating is 1:1.
        conn_a_ok = ConnectorSpec(
            board_name="CoreBoard",
            refdes="J1",
            footprint="HDR-2x5-2.54-MIRROR",
            layer=LayerSide.BOTTOM,
            rotation_deg=0.0,
            pitch_mm=2.54,
            pads=_make_2x5_pads(
                layer=LayerSide.BOTTOM, mirrored_x=False, offset_x_mm=20.0, offset_y_mm=15.0, nets=nets_a
            ),
        )
        conn_b_std = ConnectorSpec(
            board_name="BaseBoard",
            refdes="J2",
            footprint="HDR-2x5-2.54-STD",
            layer=LayerSide.TOP,
            rotation_deg=0.0,
            pitch_mm=2.54,
            pads=_make_2x5_pads(
                layer=LayerSide.TOP, mirrored_x=False, offset_x_mm=50.0, offset_y_mm=30.0, nets=nets_b
            ),
        )
        spec = MatingSpec(
            connection_id="conn_main",
            board_a_ref="J1",
            board_b_ref="J2",
            mode=MatingMode.B2B_FACE_TO_FACE,
        )
        ok_res = mate_connectors(conn_a_ok, conn_b_std, spec)
        self.assertEqual(
            [(p.board_a_pin, p.board_b_pin) for p in ok_res.pin_pairs],
            [(str(i), str(i)) for i in range(1, 11)],
        )
        self.assertEqual(ok_res.max_displacement_mm, 0.0)
        self.assertEqual(check_physical_mating(ok_res), [])

        expected_swapped = [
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

        # Scenario 2a: Standard unmirrored footprint placed on BOTTOM (`mirrored_x=True` in TOP view) vs TOP
        conn_a_bottom_unmirrored = ConnectorSpec(
            board_name="CoreBoard_BottomBad",
            refdes="J1",
            footprint="HDR-2x5-2.54-STD",
            layer=LayerSide.BOTTOM,
            rotation_deg=0.0,
            pitch_mm=2.54,
            pads=_make_2x5_pads(
                layer=LayerSide.BOTTOM, mirrored_x=True, offset_x_mm=20.0, offset_y_mm=15.0, nets=nets_a
            ),
        )
        bad_bottom_res = mate_connectors(conn_a_bottom_unmirrored, conn_b_std, spec)
        self.assertEqual(
            [(p.board_a_pin, p.board_b_pin) for p in bad_bottom_res.pin_pairs],
            expected_swapped,
        )
        self.assertEqual(bad_bottom_res.max_displacement_mm, 0.0)

        # Scenario 2b: Novice unmirrored mistake on TOP vs TOP (identical TOP-view layout flipped face-to-face)
        conn_a_unmirrored = ConnectorSpec(
            board_name="CoreBoard_Bad",
            refdes="J1",
            footprint="HDR-2x5-2.54-STD",
            layer=LayerSide.TOP,
            rotation_deg=0.0,
            pitch_mm=2.54,
            pads=_make_2x5_pads(
                layer=LayerSide.TOP, mirrored_x=False, offset_x_mm=20.0, offset_y_mm=15.0, nets=nets_a
            ),
        )
        bad_res = mate_connectors(conn_a_unmirrored, conn_b_std, spec)
        self.assertEqual(
            [(p.board_a_pin, p.board_b_pin) for p in bad_res.pin_pairs],
            expected_swapped,
        )
        self.assertEqual(bad_res.max_displacement_mm, 0.0)

    def test_b2b_same_orientation_rotation_and_anchor(self) -> None:
        conn_a = ConnectorSpec(
            board_name="A",
            refdes="J1",
            footprint="HDR-2x5",
            layer=LayerSide.TOP,
            rotation_deg=0.0,
            pads=_make_2x5_pads(layer=LayerSide.TOP, offset_x_mm=10.0, offset_y_mm=10.0),
        )
        conn_b = ConnectorSpec(
            board_name="B",
            refdes="J2",
            footprint="HDR-2x5",
            layer=LayerSide.TOP,
            rotation_deg=180.0,
            pads=_make_2x5_pads(
                layer=LayerSide.TOP, rotate_deg=180.0, offset_x_mm=40.0, offset_y_mm=25.0
            ),
        )
        res = mate_connectors(
            conn_a,
            conn_b,
            MatingSpec(
                connection_id="stack_180",
                board_a_ref="J1",
                board_b_ref="J2",
                mode=MatingMode.B2B_SAME_ORIENTATION,
                rotation_offset_deg=180.0,
                anchor_pin_a="1",
                anchor_pin_b="1",
            ),
        )
        self.assertEqual(
            [(p.board_a_pin, p.board_b_pin) for p in res.pin_pairs],
            [(str(i), str(i)) for i in range(1, 11)],
        )
        self.assertEqual(check_physical_mating(res), [])

    def test_fpc_truth_table_all_eight_combinations(self) -> None:
        # Board A horizontal, Board B rotated 90 deg, both shuffled to prove geometric sorting
        pads_a = _make_1d_fpc_pads(pin_count=10, pitch_mm=0.5, rotate_deg=0.0, shuffle_order=True)
        pads_b = _make_1d_fpc_pads(
            pin_count=10,
            pitch_mm=0.5,
            rotate_deg=90.0,
            offset_x_mm=25.0,
            offset_y_mm=40.0,
            shuffle_order=True,
        )
        conn_a = ConnectorSpec("MainBoard", "J1", "FPC-10P-0.5", LayerSide.TOP, 0.0, 0.5, pads_a)
        conn_b = ConnectorSpec("DisplayBoard", "J2", "FPC-10P-0.5", LayerSide.TOP, 90.0, 0.5, pads_b)

        expected_forward = [(str(i), str(i)) for i in range(1, 11)]
        expected_reversed = [(str(i), str(11 - i)) for i in range(1, 11)]

        truth_table = [
            (FpcContactSide.TOP_CONTACT, FpcContactSide.TOP_CONTACT, FpcCableType.SAME_SIDE, True),
            (FpcContactSide.BOTTOM_CONTACT, FpcContactSide.BOTTOM_CONTACT, FpcCableType.SAME_SIDE, True),
            (FpcContactSide.TOP_CONTACT, FpcContactSide.BOTTOM_CONTACT, FpcCableType.SAME_SIDE, False),
            (FpcContactSide.BOTTOM_CONTACT, FpcContactSide.TOP_CONTACT, FpcCableType.SAME_SIDE, False),
            (FpcContactSide.TOP_CONTACT, FpcContactSide.TOP_CONTACT, FpcCableType.OPPOSITE_SIDE, False),
            (FpcContactSide.BOTTOM_CONTACT, FpcContactSide.BOTTOM_CONTACT, FpcCableType.OPPOSITE_SIDE, False),
            (FpcContactSide.TOP_CONTACT, FpcContactSide.BOTTOM_CONTACT, FpcCableType.OPPOSITE_SIDE, True),
            (FpcContactSide.BOTTOM_CONTACT, FpcContactSide.TOP_CONTACT, FpcCableType.OPPOSITE_SIDE, True),
        ]

        for contact_a, contact_b, cable_type, expect_rev in truth_table:
            spec = MatingSpec(
                connection_id=f"fpc_{contact_a.value}_{contact_b.value}_{cable_type.value}",
                board_a_ref="J1",
                board_b_ref="J2",
                mode=MatingMode.FPC,
                contact_a=contact_a,
                contact_b=contact_b,
                cable_type=cable_type,
            )
            res = mate_connectors(conn_a, conn_b, spec)
            self.assertEqual(res.fpc_reversed, expect_rev)
            self.assertEqual(
                [(p.board_a_pin, p.board_b_pin) for p in res.pin_pairs],
                expected_reversed if expect_rev else expected_forward,
            )
            self.assertEqual(check_physical_mating(res), [])

    def test_shield_filtering_and_nc_signal_pin_preservation(self) -> None:
        # 6-pin 1.0mm array where Pin 3 is an in-array NC signal pin (net_name == "")
        # plus shield/mechanical labels ("0", "SH1", "MH1", "MP2") and off-array ears ("11", "12")
        pads = [
            PadGeometry("0", -2.0, -3.0, LayerSide.TOP, "GND"),
            PadGeometry("0", 7.0, -3.0, LayerSide.TOP, "GND"),
            PadGeometry("SH1", -2.0, 3.0, LayerSide.TOP, "GND"),
            PadGeometry("MH1", 7.0, 3.0, LayerSide.TOP, ""),
            PadGeometry("MP2", 7.5, 3.0, LayerSide.TOP, ""),
            PadGeometry("1", 0.0, 0.0, LayerSide.TOP, "VBUS"),
            PadGeometry("2", 1.0, 0.0, LayerSide.TOP, "D_N"),
            PadGeometry("3", 2.0, 0.0, LayerSide.TOP, ""),  # In-array NC pin -> MUST keep
            PadGeometry("4", 3.0, 0.0, LayerSide.TOP, "D_P"),
            PadGeometry("5", 4.0, 0.0, LayerSide.TOP, "CC1"),
            PadGeometry("6", 5.0, 0.0, LayerSide.TOP, "GND"),
            PadGeometry("11", -3.0, 4.0, LayerSide.TOP, ""),  # Off-array mech ear -> filter
            PadGeometry("12", 8.0, 4.0, LayerSide.TOP, ""),   # Off-array mech ear -> filter
        ]
        filtered_sigs = filter_signal_pads(pads)
        self.assertEqual([p.pin_number for p in filtered_sigs], ["1", "2", "3", "4", "5", "6"])

        conn_a = ConnectorSpec("A", "J1", "CONN-6P", LayerSide.TOP, 0.0, 1.0, pads)
        conn_b = ConnectorSpec(
            "B",
            "J2",
            "CONN-6P",
            LayerSide.TOP,
            0.0,
            1.0,
            [
                PadGeometry(str(i), (i - 1) * 1.0, 0.0, LayerSide.TOP, f"B_{i}")
                for i in range(1, 7)
            ],
        )
        res = mate_connectors(
            conn_a,
            conn_b,
            MatingSpec(
                connection_id="nc_keep",
                board_a_ref="J1",
                board_b_ref="J2",
                mode=MatingMode.B2B_SAME_ORIENTATION,
            ),
        )
        self.assertEqual(len(res.pin_pairs), 6)
        pin3_pair = next(p for p in res.pin_pairs if p.board_a_pin == "3")
        self.assertEqual(pin3_pair.board_a_net, "")
        self.assertEqual(pin3_pair.board_b_pin, "3")

        # Cross-check against real sample `.eprj3` project (`J1` Type-C + `J2` PH2.0)
        sample_dir = Path(__file__).resolve().parent.parent / "samples" / "liion_555_demo"
        board = parse_eprj3(sample_dir, require_pcb=True)
        j1_sigs = filter_signal_pads(board.get_component("J1").pads)
        j2_sigs = filter_signal_pads(board.get_component("J2").pads)
        self.assertEqual([p.pin_number for p in j1_sigs], ["1", "2", "3", "4", "5", "6"])
        self.assertEqual([p.pin_number for p in j2_sigs], ["1", "2"])

    def test_physical_mismatch_rules_pitch_pincount_and_alignment(self) -> None:
        # 1. Pitch mismatch: 2.54mm vs 2.00mm (same pin count 4P)
        pads_254 = _make_2x5_pads(layer=LayerSide.TOP, pitch_mm=2.54)[:4]
        pads_200 = _make_2x5_pads(layer=LayerSide.TOP, pitch_mm=2.00)[:4]
        res_pitch = mate_connectors(
            ConnectorSpec("A", "J1", "HDR-2.54", LayerSide.TOP, 0.0, 2.54, pads_254),
            ConnectorSpec("B", "J2", "HDR-2.00", LayerSide.TOP, 0.0, 2.00, pads_200),
            MatingSpec("c_pitch", "J1", "J2", MatingMode.B2B_SAME_ORIENTATION),
        )
        findings_pitch = check_physical_mating(res_pitch)
        ids_pitch = {f.id for f in findings_pitch}
        self.assertIn("BL-PHYS-PITCH-c_pitch", ids_pitch)
        for f in findings_pitch:
            self.assertEqual(f.category, DefectCategory.PHYSICAL_MISMATCH)
            self.assertEqual(f.severity, Severity.CRITICAL)
            self.assertEqual(f.verdict, Verdict.DETERMINISTIC)

        # 2. Pin count mismatch: 8P vs 10P (same pitch 2.54mm)
        pads_8 = _make_2x5_pads(layer=LayerSide.TOP, pitch_mm=2.54)[:8]
        pads_10 = _make_2x5_pads(layer=LayerSide.TOP, pitch_mm=2.54)
        res_cnt = mate_connectors(
            ConnectorSpec("A", "J1", "HDR-8P", LayerSide.TOP, 0.0, 2.54, pads_8),
            ConnectorSpec("B", "J2", "HDR-10P", LayerSide.TOP, 0.0, 2.54, pads_10),
            MatingSpec("c_cnt", "J1", "J2", MatingMode.B2B_SAME_ORIENTATION),
        )
        findings_cnt = check_physical_mating(res_cnt)
        self.assertIn("BL-PHYS-PINCOUNT-c_cnt", {f.id for f in findings_cnt})

        # 3. Pitch within ±0.03 mm tolerance (1.01mm vs 1.00mm) must NOT trigger Pitch finding
        pads_101 = _make_1d_fpc_pads(pin_count=6, pitch_mm=1.01)
        pads_100 = _make_1d_fpc_pads(pin_count=6, pitch_mm=1.00)
        res_tol = mate_connectors(
            ConnectorSpec("A", "J1", "CONN-1.01", LayerSide.TOP, 0.0, 1.01, pads_101),
            ConnectorSpec("B", "J2", "CONN-1.00", LayerSide.TOP, 0.0, 1.00, pads_100),
            MatingSpec(
                "c_tol",
                "J1",
                "J2",
                MatingMode.FPC,
                contact_a=FpcContactSide.TOP_CONTACT,
                contact_b=FpcContactSide.BOTTOM_CONTACT,
                cable_type=FpcCableType.SAME_SIDE,
            ),
        )
        self.assertEqual(check_physical_mating(res_tol), [])

        # 4. Rigid-body rotation misalignment (2x5 rotated 90 deg) triggers BL-PHYS-ALIGN
        pads_rot = _make_2x5_pads(layer=LayerSide.TOP, pitch_mm=2.54, rotate_deg=90.0)
        res_rot = mate_connectors(
            ConnectorSpec("A", "J1", "HDR-10P", LayerSide.TOP, 0.0, 2.54, pads_10),
            ConnectorSpec("B", "J2", "HDR-10P", LayerSide.TOP, 90.0, 2.54, pads_rot),
            MatingSpec("c_rot", "J1", "J2", MatingMode.B2B_SAME_ORIENTATION, rotation_offset_deg=0.0),
        )
        findings_rot = check_physical_mating(res_rot)
        self.assertIn("BL-PHYS-ALIGN-c_rot", {f.id for f in findings_rot})

    def test_pitch_tolerance_boundary_254_vs_250_and_101_vs_100(self) -> None:
        default_spec = MatingSpec(
            connection_id="pitch_boundary",
            board_a_ref="J1",
            board_b_ref="J2",
            mode=MatingMode.B2B_SAME_ORIENTATION,
        )
        self.assertAlmostEqual(default_spec.pitch_tolerance_mm, 0.03)
        self.assertAlmostEqual(default_spec.pad_tolerance_mm, 0.15)

        # 2.54 mm vs 2.50 mm (delta 0.04 mm > 0.03 mm) MUST be intercepted
        pads_254 = _make_1d_fpc_pads(pin_count=6, pitch_mm=2.54)
        pads_250 = _make_1d_fpc_pads(pin_count=6, pitch_mm=2.50)
        res_254_250 = mate_connectors(
            ConnectorSpec("A", "J1", "HDR-1x6-2.54", LayerSide.TOP, 0.0, 2.54, pads_254),
            ConnectorSpec("B", "J2", "HDR-1x6-2.50", LayerSide.TOP, 0.0, 2.50, pads_250),
            default_spec,
        )
        findings_254_250 = check_physical_mating(res_254_250)
        pitch_findings = [f for f in findings_254_250 if f.id == "BL-PHYS-PITCH-pitch_boundary"]
        self.assertEqual(len(pitch_findings), 1)
        self.assertEqual(pitch_findings[0].category, DefectCategory.PHYSICAL_MISMATCH)
        self.assertEqual(pitch_findings[0].severity, Severity.CRITICAL)
        self.assertEqual(pitch_findings[0].verdict, Verdict.DETERMINISTIC)

        # 1.01 mm vs 1.00 mm (delta 0.01 mm <= 0.03 mm) MUST pass without findings
        pads_101 = _make_1d_fpc_pads(pin_count=6, pitch_mm=1.01)
        pads_100 = _make_1d_fpc_pads(pin_count=6, pitch_mm=1.00)
        res_101_100 = mate_connectors(
            ConnectorSpec("A", "J1", "CONN-1.01", LayerSide.TOP, 0.0, 1.01, pads_101),
            ConnectorSpec("B", "J2", "CONN-1.00", LayerSide.TOP, 0.0, 1.00, pads_100),
            MatingSpec(
                connection_id="pitch_pass",
                board_a_ref="J1",
                board_b_ref="J2",
                mode=MatingMode.B2B_SAME_ORIENTATION,
            ),
        )
        self.assertEqual(check_physical_mating(res_101_100), [])

    def test_missing_epcb2_or_pad_net_raises_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            no_pcb = _build_header_eprj3(
                root / "NoPcb",
                name="NoPcb",
                refdes="J1",
                layer_id=1,
                pitch_mil=100.0,
                nets={"1": "VCC"},
                include_pcb=False,
            )
            no_net = _build_header_eprj3(
                root / "NoNet",
                name="NoNet",
                refdes="J1",
                layer_id=1,
                pitch_mil=100.0,
                nets={},
                include_pcb=True,
                include_pad_net=False,
            )
            valid = _build_header_eprj3(
                root / "Valid",
                name="Valid",
                refdes="J2",
                layer_id=1,
                pitch_mil=100.0,
                nets={"1": "VCC"},
            )

            with self.assertRaises(ValueError) as ctx1:
                parse_eprj3(no_pcb, require_pcb=True)
            self.assertIn(".epcb2", str(ctx1.exception))

            with self.assertRaises(ValueError) as ctx2:
                parse_eprj3(no_net, require_pcb=True)
            self.assertIn("PAD_NET", str(ctx2.exception))

            err_buf = StringIO()
            with patch("sys.stderr", err_buf):
                code = cli.main(
                    [
                        "mate",
                        "--board-a",
                        str(no_net),
                        "--ref-a",
                        "J1",
                        "--board-b",
                        str(valid),
                        "--ref-b",
                        "J2",
                        "--mode",
                        "b2b_face_to_face",
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("PAD_NET", err_buf.getvalue())

    def test_cli_mate_end_to_end_unmirrored_and_pitch_conflict(self) -> None:
        nets = {
            "1": "3V3",
            "2": "GND",
            "3": "UART_TX",
            "4": "UART_RX",
            "5": "SPI_SCK",
            "6": "SPI_MOSI",
            "7": "SPI_MISO",
            "8": "SPI_CS",
            "9": "I2C_SCL",
            "10": "I2C_SDA",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board_a = _build_header_eprj3(
                root / "CoreBoard",
                name="CoreBoard",
                refdes="J1",
                layer_id=1,  # TOP -> identical top-view layout as BaseBoard -> unmirrored swap
                pitch_mil=100.0,
                nets=nets,
            )
            board_b = _build_header_eprj3(
                root / "BaseBoard",
                name="BaseBoard",
                refdes="J2",
                layer_id=1,
                pitch_mil=100.0,
                nets=nets,
            )
            board_2mm = _build_header_eprj3(
                root / "BaseBoard2mm",
                name="BaseBoard2mm",
                refdes="J2",
                layer_id=1,
                pitch_mil=2.0 / 0.0254,
                nets=nets,
            )

            out_buf = StringIO()
            with patch("sys.stdout", out_buf):
                code = cli.main(
                    [
                        "mate",
                        "--board-a",
                        str(board_a),
                        "--ref-a",
                        "J1",
                        "--board-b",
                        str(board_b),
                        "--ref-b",
                        "J2",
                        "--mode",
                        "b2b_face_to_face",
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(out_buf.getvalue())
            self.assertEqual(len(payload["pin_pairs"]), 10)
            self.assertEqual(payload["pin_pairs"][0]["board_a_pin"], "1")
            self.assertEqual(payload["pin_pairs"][0]["board_b_pin"], "2")
            finding_ids = {f["id"] for f in payload["findings"]}
            self.assertEqual(
                finding_ids,
                {"BL-ELEC-PWRGND-J1_J2-1_2", "BL-ELEC-PWRGND-J1_J2-2_1"},
            )
            for f in payload["findings"]:
                self.assertEqual(f["category"], "power_conflict")
                self.assertEqual(f["severity"], "CRITICAL")
                self.assertEqual(f["verdict"], "DETERMINISTIC")

            out_buf2 = StringIO()
            with patch("sys.stdout", out_buf2):
                code2 = cli.main(
                    [
                        "mate",
                        "--board-a",
                        str(board_a),
                        "--ref-a",
                        "J1",
                        "--board-b",
                        str(board_2mm),
                        "--ref-b",
                        "J2",
                        "--mode",
                        "b2b_face_to_face",
                    ]
                )
            self.assertEqual(code2, 0)
            payload2 = json.loads(out_buf2.getvalue())
            self.assertTrue(any(f["id"] == "BL-PHYS-PITCH-J1_J2" for f in payload2["findings"]))


if __name__ == "__main__":
    unittest.main()
