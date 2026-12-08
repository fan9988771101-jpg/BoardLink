"""Unit tests for the deterministic `.eprj3` / `.esch2` / `.epcb2` parser."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from boardlink import cli
from boardlink.models import LayerSide
from boardlink.parser.eprj3 import (
    MIL_TO_MM,
    _transform_pad_to_board_mm,
    list_eprj3_boards,
    parse_eprj3,
)
from boardlink.parser.stream import parse_record_stream


def _rec(header: dict, data: dict | None = None) -> str:
    h = json.dumps(header, separators=(",", ":"), ensure_ascii=False)
    if data is None:
        return f"{h}|||\n"
    d = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return f"{h}||{d}|\n"


def _build_fixture_eprj3(root: Path) -> Path:
    """Create a minimal valid v4.1.126-style `.eprj3` project folder on disk."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "sch" / "Schematic1").mkdir(parents=True, exist_ok=True)
    (root / "pcb").mkdir(parents=True, exist_ok=True)

    manifest = {
        "name": "FixtureCoreBoard",
        "format": "folder",
        "profile": {"schematics": {}, "pcbs": {}},
    }
    (root / "FixtureCoreBoard.eprj3").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # --- Schematic stream (.esch2) ---
    sch_lines = [
        # SYMBOL for U1 (MCU)
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "SYMBOL", "uuid": "sym_mcu"}),
        _rec({"type": "META", "ticket": 2, "id": "META"}, {"title": "STM32F103C8T6"}),
        _rec({"type": "PIN", "ticket": 3, "id": "p1"}, {"x": 0, "y": 0, "length": 10, "rotation": 0}),
        _rec({"type": "ATTR", "ticket": 4, "id": "a1"}, {"parentId": "p1", "key": "Pin Number", "value": "1"}),
        _rec({"type": "ATTR", "ticket": 5, "id": "a2"}, {"parentId": "p1", "key": "Pin Name", "value": "PA9_TX"}),
        _rec({"type": "ATTR", "ticket": 6, "id": "a3"}, {"parentId": "p1", "key": "Pin Type", "value": "Output"}),
        _rec({"type": "PIN", "ticket": 7, "id": "p2"}, {"x": 0, "y": -10, "length": 10, "rotation": 0}),
        _rec({"type": "ATTR", "ticket": 8, "id": "a4"}, {"parentId": "p2", "key": "Pin Number", "value": "2"}),
        _rec({"type": "ATTR", "ticket": 9, "id": "a5"}, {"parentId": "p2", "key": "Pin Name", "value": "PB6_SCL"}),
        _rec({"type": "ATTR", "ticket": 10, "id": "a6"}, {"parentId": "p2", "key": "Pin Type", "value": "Bidirectional"}),
        # SCH_PAGE
        _rec({"type": "DOCHEAD", "ticket": 20}, {"docType": "SCH_PAGE", "uuid": "page_1"}),
        # Deleted tombstone component (should be ignored)
        _rec({"type": "COMPONENT", "ticket": 21, "id": "c_deleted"}, {"x": 0, "y": 0, "rotation": 0, "isMirror": False, "attrs": {}}),
        _rec({"type": "ATTR", "ticket": 22, "id": "a_del"}, {"parentId": "c_deleted", "key": "Designator", "value": "U99"}),
        _rec({"type": "COMPONENT", "ticket": 23, "id": "c_deleted"}, None),
        # Active MCU U1
        _rec(
            {"type": "COMPONENT", "ticket": 30, "id": "c_u1"},
            {"x": 100, "y": 100, "rotation": 0, "isMirror": False, "attrs": {"DeviceName": json.dumps({"name": "STM32F103C8T6"})}},
        ),
        _rec({"type": "ATTR", "ticket": 31, "id": "au1"}, {"parentId": "c_u1", "key": "Designator", "value": "U1"}),
        _rec({"type": "ATTR", "ticket": 32, "id": "au2"}, {"parentId": "c_u1", "key": "Symbol", "value": "sym_mcu"}),
        # Active Pull-up Resistor R1
        _rec(
            {"type": "COMPONENT", "ticket": 40, "id": "c_r1"},
            {"x": 200, "y": 100, "rotation": 0, "isMirror": False, "attrs": {"DeviceName": json.dumps({"name": "R_4.7K_0603"})}},
        ),
        _rec({"type": "ATTR", "ticket": 41, "id": "ar1"}, {"parentId": "c_r1", "key": "Designator", "value": "R1"}),
        _rec({"type": "ATTR", "ticket": 42, "id": "ar2"}, {"parentId": "c_r1", "key": "Value", "value": "4.7k"}),
        # Active Header J1
        _rec(
            {"type": "COMPONENT", "ticket": 50, "id": "c_j1"},
            {"x": 300, "y": 100, "rotation": 0, "isMirror": False, "attrs": {"DeviceName": json.dumps({"name": "HDR-M-2x2-2.54mm"})}},
        ),
        _rec({"type": "ATTR", "ticket": 51, "id": "aj1"}, {"parentId": "c_j1", "key": "Designator", "value": "J1"}),
        # Unannotated net flag (Designator is null -> must not create component named "None")
        _rec({"type": "COMPONENT", "ticket": 55, "id": "c_gnd"}, {"x": 50, "y": 50, "rotation": 0, "isMirror": False, "attrs": {"DeviceName": json.dumps({"name": "Ground-GND"})}}),
        _rec({"type": "ATTR", "ticket": 56, "id": "ag1"}, {"parentId": "c_gnd", "key": "Designator", "value": None}),
    ]
    (root / "sch" / "Schematic1" / "P1.esch2").write_text("".join(sch_lines), encoding="utf-8")

    # --- PCB stream (.epcb2) ---
    # 2x2 2.54mm (100mil) header footprint
    pcb_lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "FOOTPRINT", "uuid": "fp_hdr2x2"}),
        _rec({"type": "META", "ticket": 2, "id": "META"}, {"title": "HDR-TH_4P-P2.54-R2-C2"}),
        _rec({"type": "PAD", "ticket": 3, "id": "e1"}, {"num": "1", "centerX": -50, "centerY": -50, "layerId": 12}),
        _rec({"type": "PAD", "ticket": 4, "id": "e2"}, {"num": "2", "centerX": 50, "centerY": -50, "layerId": 12}),
        _rec({"type": "PAD", "ticket": 5, "id": "e3"}, {"num": "3", "centerX": -50, "centerY": 50, "layerId": 12}),
        _rec({"type": "PAD", "ticket": 6, "id": "e4"}, {"num": "4", "centerX": 50, "centerY": 50, "layerId": 12}),
        # MCU footprint
        _rec({"type": "DOCHEAD", "ticket": 10}, {"docType": "FOOTPRINT", "uuid": "fp_mcu"}),
        _rec({"type": "META", "ticket": 11, "id": "META"}, {"title": "LQFP-48"}),
        _rec({"type": "PAD", "ticket": 12, "id": "m1"}, {"num": "1", "centerX": 0, "centerY": 0, "layerId": 1}),
        _rec({"type": "PAD", "ticket": 13, "id": "m2"}, {"num": "2", "centerX": 20, "centerY": 0, "layerId": 1}),
        # Resistor footprint
        _rec({"type": "DOCHEAD", "ticket": 20}, {"docType": "FOOTPRINT", "uuid": "fp_r0603"}),
        _rec({"type": "META", "ticket": 21, "id": "META"}, {"title": "R0603"}),
        _rec({"type": "PAD", "ticket": 22, "id": "r1"}, {"num": "1", "centerX": -30, "centerY": 0, "layerId": 1}),
        _rec({"type": "PAD", "ticket": 23, "id": "r2"}, {"num": "2", "centerX": 30, "centerY": 0, "layerId": 1}),
        # Main PCB doc
        _rec({"type": "DOCHEAD", "ticket": 30}, {"docType": "PCB", "uuid": "pcb_1"}),
        # J1 placed on BOTTOM (layerId=2) at (1000, 500) mil, angle=0
        _rec({"type": "COMPONENT", "ticket": 31, "id": "pc_j1"}, {"layerId": 2, "x": 1000, "y": 500, "angle": 0, "attrs": {}}),
        _rec({"type": "ATTR", "ticket": 32, "id": "pa_j1_d"}, {"parentId": "pc_j1", "key": "Designator", "value": "J1"}),
        _rec({"type": "ATTR", "ticket": 33, "id": "pa_j1_f"}, {"parentId": "pc_j1", "key": "Footprint", "value": "fp_hdr2x2"}),
        _rec({"type": "PAD_NET", "ticket": 34, "id": json.dumps(["PAD_NET", "pc_j1", "1", "e1"])}, {"padNet": "3V3"}),
        _rec({"type": "PAD_NET", "ticket": 35, "id": json.dumps(["PAD_NET", "pc_j1", "2", "e2"])}, {"padNet": "GND"}),
        _rec({"type": "PAD_NET", "ticket": 36, "id": json.dumps(["PAD_NET", "pc_j1", "3", "e3"])}, {"padNet": "UART_TX"}),
        _rec({"type": "PAD_NET", "ticket": 37, "id": json.dumps(["PAD_NET", "pc_j1", "4", "e4"])}, {"padNet": "I2C_SCL"}),
        # U1 on TOP
        _rec({"type": "COMPONENT", "ticket": 40, "id": "pc_u1"}, {"layerId": 1, "x": 500, "y": 500, "angle": 0, "attrs": {}}),
        _rec({"type": "ATTR", "ticket": 41, "id": "pa_u1_d"}, {"parentId": "pc_u1", "key": "Designator", "value": "U1"}),
        _rec({"type": "ATTR", "ticket": 42, "id": "pa_u1_f"}, {"parentId": "pc_u1", "key": "Footprint", "value": "fp_mcu"}),
        _rec({"type": "PAD_NET", "ticket": 43, "id": json.dumps(["PAD_NET", "pc_u1", "1", "m1"])}, {"padNet": "UART_TX"}),
        _rec({"type": "PAD_NET", "ticket": 44, "id": json.dumps(["PAD_NET", "pc_u1", "2", "m2"])}, {"padNet": "I2C_SCL"}),
        # R1 on TOP pulling I2C_SCL up to 3V3
        _rec({"type": "COMPONENT", "ticket": 50, "id": "pc_r1"}, {"layerId": 1, "x": 700, "y": 500, "angle": 0, "attrs": {}}),
        _rec({"type": "ATTR", "ticket": 51, "id": "pa_r1_d"}, {"parentId": "pc_r1", "key": "Designator", "value": "R1"}),
        _rec({"type": "ATTR", "ticket": 52, "id": "pa_r1_f"}, {"parentId": "pc_r1", "key": "Footprint", "value": "fp_r0603"}),
        _rec({"type": "PAD_NET", "ticket": 53, "id": json.dumps(["PAD_NET", "pc_r1", "1", "r1"])}, {"padNet": "I2C_SCL"}),
        _rec({"type": "PAD_NET", "ticket": 54, "id": json.dumps(["PAD_NET", "pc_r1", "2", "r2"])}, {"padNet": "3V3"}),
    ]
    (root / "pcb" / "PCB1.epcb2").write_text("".join(pcb_lines), encoding="utf-8")
    return root


class TestStreamAndEprj3Parser(unittest.TestCase):
    def test_pad_transform_top_and_bottom_and_rotation(self) -> None:
        # TOP 0 deg: (100, 0) mil at origin -> (2.54, 0) mm
        x, y = _transform_pad_to_board_mm(100, 0, 0, 0, 0, LayerSide.TOP)
        self.assertAlmostEqual(x, 2.54, places=4)
        self.assertAlmostEqual(y, 0.0, places=4)

        # TOP 90 deg CCW: (100, 0) -> (0, 2.54) mm
        x, y = _transform_pad_to_board_mm(100, 0, 0, 0, 90, LayerSide.TOP)
        self.assertAlmostEqual(x, 0.0, places=4)
        self.assertAlmostEqual(y, 2.54, places=4)

        # BOTTOM 0 deg: mirrors local X -> (-100, 0) -> (-2.54, 0) mm
        x, y = _transform_pad_to_board_mm(100, 0, 0, 0, 0, LayerSide.BOTTOM)
        self.assertAlmostEqual(x, -2.54, places=4)
        self.assertAlmostEqual(y, 0.0, places=4)

        # BOTTOM 90 deg CCW: (-100, 0) rotated +90 deg -> (0, -2.54) mm
        x, y = _transform_pad_to_board_mm(100, 0, 0, 0, 90, LayerSide.BOTTOM)
        self.assertAlmostEqual(x, 0.0, places=4)
        self.assertAlmostEqual(y, -2.54, places=4)

    def test_parse_eprj3_fixture_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = _build_fixture_eprj3(Path(tmp) / "FixtureCoreBoard")
            blocks = parse_record_stream(proj_dir / "sch" / "Schematic1" / "P1.esch2")
            self.assertEqual([b.doc_type for b in blocks], ["SYMBOL", "SCH_PAGE"])

            # Both directory path and manifest path must work identically
            board = parse_eprj3(proj_dir)
            board_from_file = parse_eprj3(proj_dir / "FixtureCoreBoard.eprj3")
            self.assertEqual(board.name, "FixtureCoreBoard")
            self.assertEqual(set(board.components), set(board_from_file.components))

            # Tombstoned U99 and unannotated GND flag must not appear
            self.assertEqual(set(board.components), {"J1", "R1", "U1"})
            self.assertEqual([c.refdes for c in board.connectors()], ["J1"])

            # Verify J1 BOTTOM-layer pad coordinates & pitch
            j1 = board.get_component("J1")
            self.assertEqual(j1.layer, LayerSide.BOTTOM)
            self.assertAlmostEqual(j1.pitch_mm or 0.0, 2.54, places=3)
            # Pin 1 local (-50, -50) mirrored on BOTTOM -> (+50, -50) + (1000, 500) = (1050, 450) mil
            p1 = next(p for p in j1.pads if p.pin_number == "1")
            self.assertAlmostEqual(p1.x_mm, 1050 * MIL_TO_MM, places=4)
            self.assertAlmostEqual(p1.y_mm, 450 * MIL_TO_MM, places=4)
            self.assertEqual(p1.net_name, "3V3")

            # Verify ConnectorSpec conversion
            spec = j1.to_connector_spec(board.name)
            self.assertEqual(spec.pin_count, 4)
            self.assertEqual(spec.layer, LayerSide.BOTTOM)

            # Verify local subcircuit context on I2C_SCL (Pin 4 of J1)
            scl_ctx = board.extract_pin_context("J1", "4")
            self.assertEqual(scl_ctx["net_name"], "I2C_SCL")
            peers = {ep["refdes"]: ep for ep in scl_ctx["peer_endpoints"]}
            self.assertIn("U1", peers)
            self.assertEqual(peers["U1"]["pin_name"], "PB6_SCL")
            self.assertEqual(peers["U1"]["pin_type"], "Bidirectional")
            self.assertIn("R1", peers)
            self.assertEqual(peers["R1"]["other_pin_nets"], ("3V3",))

            # Verify CLI inspect --connectors-only --json
            buf = StringIO()
            with patch("sys.stdout", buf):
                code = cli.main(["inspect", str(proj_dir), "--connectors-only", "--json"])
            self.assertEqual(code, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["board_name"], "FixtureCoreBoard")
            self.assertEqual(len(out["components"]), 1)
            self.assertEqual(out["components"][0]["refdes"], "J1")


            # Verify CLI dump outputs clean JSON matching Board model
            buf_dump = StringIO()
            with patch("sys.stdout", buf_dump):
                code_dump = cli.main(["dump", str(proj_dir)])
            self.assertEqual(code_dump, 0)
            dumped = json.loads(buf_dump.getvalue())
            self.assertEqual(dumped["board_name"], "FixtureCoreBoard")
            self.assertEqual(len(dumped["connectors"]), 1)
            self.assertEqual(dumped["connectors"][0]["designator"], "J1")
            self.assertEqual(dumped["connectors"][0]["layer"], "BOTTOM")
            self.assertEqual(len(dumped["connectors"][0]["pins"]), 4)

    def test_real_sample_eprj3_project(self) -> None:
        sample_dir = Path(__file__).resolve().parent.parent / "samples" / "liion_555_demo"
        self.assertTrue(sample_dir.exists(), f"Real sample project missing: {sample_dir}")

        parsed = parse_eprj3(sample_dir)
        board = parsed.to_board()
        self.assertEqual(board.name, "锂电池555呼吸灯板")
        self.assertEqual(board.component_count, 25)
        self.assertEqual(board.net_count, 19)

        by_ref = {c.refdes: c for c in board.connectors}
        self.assertEqual(set(by_ref.keys()), {"J1", "J2"})

        # Verify J1 (Type-C 10P connector)
        j1 = by_ref["J1"]
        self.assertEqual(j1.device_name, "TYPE-C-31-M-17")
        self.assertEqual(j1.footprint, "USB-C-SMD_10P-P1.00-L6.8-W8.9")
        self.assertEqual(j1.layer, LayerSide.TOP)
        self.assertEqual(j1.rotation_deg, 270.0)
        self.assertAlmostEqual(j1.pitch_mm or 0.0, 1.01, places=2)
        j1_pins = {p.pin_number: p for p in j1.pins}
        self.assertEqual(j1_pins["1"].net_name, "GND")
        self.assertEqual(j1_pins["2"].net_name, "VBUS_5V")
        self.assertEqual(j1_pins["3"].net_name, "CC1")
        self.assertEqual(j1_pins["4"].net_name, "CC2")
        self.assertIsNotNone(j1_pins["2"].x_mm)
        self.assertIsNotNone(j1_pins["2"].y_mm)

        # Verify J2 (2-pin JST-PH 2.0mm connector)
        j2 = by_ref["J2"]
        self.assertEqual(j2.footprint, "CONN-SMD_P2.00_S2B-PH-SM4-TB-LF-SN")
        self.assertEqual(j2.layer, LayerSide.TOP)
        self.assertEqual(j2.rotation_deg, 270.0)
        self.assertAlmostEqual(j2.pitch_mm or 0.0, 2.0, places=3)
        j2_pins = {p.pin_number: p for p in j2.pins}
        self.assertEqual(j2_pins["1"].net_name, "VBAT")
        self.assertEqual(j2_pins["2"].net_name, "GND")

        # Verify `boardlink dump samples/liion_555_demo` outputs valid JSON
        buf = StringIO()
        with patch("sys.stdout", buf):
            code = cli.main(["dump", str(sample_dir)])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["board_name"], "锂电池555呼吸灯板")
        self.assertEqual([c["designator"] for c in payload["connectors"]], ["J1", "J2"])

    def test_single_project_multi_board_extraction_and_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "DualBoardProj"
            (root / "sch" / "Schematic1").mkdir(parents=True, exist_ok=True)
            (root / "sch" / "Schematic2").mkdir(parents=True, exist_ok=True)
            (root / "pcb").mkdir(parents=True, exist_ok=True)

            manifest = {
                "name": "DualBoardProj",
                "format": "folder",
                "profile": {
                    "boards": {
                        "b_uuid_1": {"uuid": "b_uuid_1", "title": "BoardA", "zIndex": 1},
                        "b_uuid_2": {"uuid": "b_uuid_2", "title": "BoardB", "zIndex": 2},
                    },
                    "schematics": {
                        "s_uuid_1": {"uuid": "s_uuid_1", "name": "Schematic1", "board": "b_uuid_1"},
                        "s_uuid_2": {"uuid": "s_uuid_2", "name": "Schematic2", "board": "b_uuid_2"},
                    },
                    "pcbs": {
                        "p_uuid_1": {"uuid": "p_uuid_1", "title": "PCB1", "board": "b_uuid_1"},
                        "p_uuid_2": {"uuid": "p_uuid_2", "title": "PCB2", "board": "b_uuid_2"},
                    },
                },
            }
            (root / "DualBoardProj.eprj3").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            for sch_dir, comp_id, refdes, dev_name in (
                ("Schematic1", "ca1", "J1", "HDR-A"),
                ("Schematic2", "cb1", "J1", "HDR-B"),
            ):
                sch_lines = [
                    _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "SCH_PAGE", "uuid": f"page_{sch_dir}"}),
                    _rec(
                        {"type": "COMPONENT", "ticket": 2, "id": comp_id},
                        {"x": 0, "y": 0, "rotation": 0, "attrs": {"DeviceName": json.dumps({"name": dev_name})}},
                    ),
                    _rec({"type": "ATTR", "ticket": 3, "id": f"a_{comp_id}"}, {"parentId": comp_id, "key": "Designator", "value": refdes}),
                ]
                (root / "sch" / sch_dir / "P1.esch2").write_text("".join(sch_lines), encoding="utf-8")

            for pcb_name, pcb_uuid, board_uuid, net1, net2 in (
                ("PCB1", "p_uuid_1", "b_uuid_1", "3V3", "GND"),
                ("PCB2", "p_uuid_2", "b_uuid_2", "5V", "GND"),
            ):
                pcb_lines = [
                    _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "FOOTPRINT", "uuid": "fp_2p"}),
                    _rec({"type": "META", "ticket": 2, "id": "META"}, {"title": "HDR-1x2-P2.54"}),
                    _rec({"type": "PAD", "ticket": 3, "id": "p1"}, {"num": "1", "centerX": -50, "centerY": 0, "layerId": 12}),
                    _rec({"type": "PAD", "ticket": 4, "id": "p2"}, {"num": "2", "centerX": 50, "centerY": 0, "layerId": 12}),
                    _rec({"type": "DOCHEAD", "ticket": 5}, {"docType": "PCB", "uuid": pcb_uuid}),
                    _rec({"type": "META", "ticket": 6, "id": "META"}, {"title": pcb_name, "board": board_uuid}),
                    _rec({"type": "COMPONENT", "ticket": 7, "id": "pc1"}, {"layerId": 1, "x": 100, "y": 100, "angle": 0, "attrs": {}}),
                    _rec({"type": "ATTR", "ticket": 8, "id": "ad"}, {"parentId": "pc1", "key": "Designator", "value": "J1"}),
                    _rec({"type": "ATTR", "ticket": 9, "id": "af"}, {"parentId": "pc1", "key": "Footprint", "value": "fp_2p"}),
                    _rec({"type": "PAD_NET", "ticket": 10, "id": json.dumps(["PAD_NET", "pc1", "1", "p1"])}, {"padNet": net1}),
                    _rec({"type": "PAD_NET", "ticket": 11, "id": json.dumps(["PAD_NET", "pc1", "2", "p2"])}, {"padNet": net2}),
                ]
                (root / "pcb" / f"{pcb_name}.epcb2").write_text("".join(pcb_lines), encoding="utf-8")

            self.assertEqual(list_eprj3_boards(root), ["BoardA", "BoardB"])

            board_a = parse_eprj3(root, board_name="BoardA", require_pcb=True)
            board_b = parse_eprj3(root, board_name="BoardB", require_pcb=True)
            self.assertEqual(board_a.name, "BoardA")
            self.assertEqual(board_b.name, "BoardB")
            self.assertEqual(board_a.get_component("J1").device_name, "HDR-A")
            self.assertEqual(board_b.get_component("J1").device_name, "HDR-B")
            self.assertEqual(board_a.get_component("J1").pin_nets()["1"], "3V3")
            self.assertEqual(board_b.get_component("J1").pin_nets()["1"], "5V")

            with self.assertRaises(ValueError) as err:
                parse_eprj3(root, board_name="NonExistent")
            self.assertIn("BoardA", str(err.exception))

            # Backward-compatibility: omitting board_name still parses project normally
            legacy = parse_eprj3(root, require_pcb=True)
            self.assertEqual(legacy.name, "DualBoardProj")
            self.assertIn("J1", legacy.components)


if __name__ == "__main__":
    unittest.main()
