"""Unit tests for local subcircuit context extraction (`boardlink.context`)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from boardlink.context import (
    classify_component_kind,
    enrich_pin_pairs_context,
    extract_component_power_rails,
    extract_pin_subcircuit_context,
)
from boardlink.geometry import load_mating_config, mate_boards
from boardlink.parser import parse_eprj3

CASES_DIR = Path(__file__).resolve().parent.parent / "cases"


def _rec(header: dict, data: dict | None = None) -> str:
    h = json.dumps(header, separators=(",", ":"), ensure_ascii=False)
    if data is None:
        return f"{h}|||\n"
    d = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return f"{h}||{d}|\n"


def _build_pull_fixture(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "sch" / "Schematic1").mkdir(parents=True, exist_ok=True)
    (root / "pcb").mkdir(parents=True, exist_ok=True)
    manifest = {"name": "PullFixture", "format": "folder", "profile": {"schematics": {}, "pcbs": {}}}
    (root / "PullFixture.eprj3").write_text(json.dumps(manifest), encoding="utf-8")

    sch_lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "SCH_PAGE", "uuid": "page_1"}),
        _rec({"type": "COMPONENT", "ticket": 2, "id": "c_j1"}, {"attrs": {"DeviceName": json.dumps({"name": "HDR-1x3"})}}),
        _rec({"type": "ATTR", "ticket": 3, "id": "a_j1"}, {"parentId": "c_j1", "key": "Designator", "value": "J1"}),
        _rec({"type": "COMPONENT", "ticket": 4, "id": "c_r1"}, {"attrs": {"DeviceName": json.dumps({"name": "R_4.7K"})}}),
        _rec({"type": "ATTR", "ticket": 5, "id": "a_r1d"}, {"parentId": "c_r1", "key": "Designator", "value": "R1"}),
        _rec({"type": "ATTR", "ticket": 6, "id": "a_r1v"}, {"parentId": "c_r1", "key": "Value", "value": "4.7k"}),
        _rec({"type": "COMPONENT", "ticket": 7, "id": "c_r2"}, {"attrs": {"DeviceName": json.dumps({"name": "R_10K"})}}),
        _rec({"type": "ATTR", "ticket": 8, "id": "a_r2d"}, {"parentId": "c_r2", "key": "Designator", "value": "R2"}),
        _rec({"type": "ATTR", "ticket": 9, "id": "a_r2v"}, {"parentId": "c_r2", "key": "Value", "value": "10k"}),
    ]
    (root / "sch" / "Schematic1" / "P1.esch2").write_text("".join(sch_lines), encoding="utf-8")

    pcb_lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "FOOTPRINT", "uuid": "fp_hdr"}),
        _rec({"type": "META", "ticket": 2, "id": "META"}, {"title": "HDR-1x3"}),
        _rec({"type": "PAD", "ticket": 3, "id": "j_1"}, {"num": "1", "centerX": 0, "centerY": 0, "layerId": 1}),
        _rec({"type": "PAD", "ticket": 4, "id": "j_2"}, {"num": "2", "centerX": 100, "centerY": 0, "layerId": 1}),
        _rec({"type": "PAD", "ticket": 5, "id": "j_3"}, {"num": "3", "centerX": 200, "centerY": 0, "layerId": 1}),
        _rec({"type": "DOCHEAD", "ticket": 10}, {"docType": "FOOTPRINT", "uuid": "fp_r"}),
        _rec({"type": "META", "ticket": 11, "id": "META"}, {"title": "R0603"}),
        _rec({"type": "PAD", "ticket": 12, "id": "r_1"}, {"num": "1", "centerX": -30, "centerY": 0, "layerId": 1}),
        _rec({"type": "PAD", "ticket": 13, "id": "r_2"}, {"num": "2", "centerX": 30, "centerY": 0, "layerId": 1}),
        _rec({"type": "DOCHEAD", "ticket": 20}, {"docType": "PCB", "uuid": "pcb_1"}),
        _rec({"type": "COMPONENT", "ticket": 21, "id": "pc_j1"}, {"layerId": 1, "x": 100, "y": 100, "angle": 0, "attrs": {}}),
        _rec({"type": "ATTR", "ticket": 22, "id": "aj1d"}, {"parentId": "pc_j1", "key": "Designator", "value": "J1"}),
        _rec({"type": "ATTR", "ticket": 23, "id": "aj1f"}, {"parentId": "pc_j1", "key": "Footprint", "value": "fp_hdr"}),
        _rec({"type": "PAD_NET", "ticket": 24, "id": json.dumps(["PAD_NET", "pc_j1", "1", "j_1"])}, {"padNet": "3V3"}),
        _rec({"type": "PAD_NET", "ticket": 25, "id": json.dumps(["PAD_NET", "pc_j1", "2", "j_2"])}, {"padNet": "GND"}),
        _rec({"type": "PAD_NET", "ticket": 26, "id": json.dumps(["PAD_NET", "pc_j1", "3", "j_3"])}, {"padNet": "SIG_BUS"}),
        _rec({"type": "COMPONENT", "ticket": 30, "id": "pc_r1"}, {"layerId": 1, "x": 300, "y": 100, "angle": 0, "attrs": {}}),
        _rec({"type": "ATTR", "ticket": 31, "id": "ar1d"}, {"parentId": "pc_r1", "key": "Designator", "value": "R1"}),
        _rec({"type": "ATTR", "ticket": 32, "id": "ar1f"}, {"parentId": "pc_r1", "key": "Footprint", "value": "fp_r"}),
        _rec({"type": "PAD_NET", "ticket": 33, "id": json.dumps(["PAD_NET", "pc_r1", "1", "r_1"])}, {"padNet": "SIG_BUS"}),
        _rec({"type": "PAD_NET", "ticket": 34, "id": json.dumps(["PAD_NET", "pc_r1", "2", "r_2"])}, {"padNet": "3V3"}),
        _rec({"type": "COMPONENT", "ticket": 40, "id": "pc_r2"}, {"layerId": 1, "x": 400, "y": 100, "angle": 0, "attrs": {}}),
        _rec({"type": "ATTR", "ticket": 41, "id": "ar2d"}, {"parentId": "pc_r2", "key": "Designator", "value": "R2"}),
        _rec({"type": "ATTR", "ticket": 42, "id": "ar2f"}, {"parentId": "pc_r2", "key": "Footprint", "value": "fp_r"}),
        _rec({"type": "PAD_NET", "ticket": 43, "id": json.dumps(["PAD_NET", "pc_r2", "1", "r_1"])}, {"padNet": "SIG_BUS"}),
        _rec({"type": "PAD_NET", "ticket": 44, "id": json.dumps(["PAD_NET", "pc_r2", "2", "r_2"])}, {"padNet": "GND"}),
    ]
    (root / "pcb" / "PCB1.epcb2").write_text("".join(pcb_lines), encoding="utf-8")
    return root


class TestSubcircuitContextExtractor(unittest.TestCase):
    def test_real_case3_power_rails_missing_i2c_pullups_and_led_chain(self) -> None:
        case_dir = CASES_DIR / "case3_mixed_signal"
        cfg = load_mating_config(case_dir / "mating.json")
        entry = cfg.entries[0]
        board1 = parse_eprj3(entry.board_a, board_name=entry.board_a_name, require_pcb=True)
        board2 = parse_eprj3(entry.board_b, board_name=entry.board_b_name, require_pcb=True)

        # Direct component power rail extraction on STM32F103C8T6 and PCF8574T
        mcu = board1.get_component("U1")
        io_exp = board2.get_component("U1")
        self.assertEqual(classify_component_kind(mcu), "ic")
        self.assertEqual(classify_component_kind(io_exp), "ic")
        self.assertEqual(extract_component_power_rails(mcu), (["3V3", "GND"], [3.3]))
        self.assertEqual(extract_component_power_rails(io_exp), (["+5V", "GND"], [5.0]))

        mating = mate_boards(board1, board2, entry.spec, include_context=False)
        enriched_pairs = enrich_pin_pairs_context(mating.pin_pairs, board1, board2)
        by_pin = {p.board_a_pin: p for p in enriched_pairs}

        # H1.5 <-> H2.5 (CTRL_SIG): 3.3V STM32 vs +5V PCF8574T
        ctrl = by_pin["5"]
        self.assertEqual(ctrl.board_a_net, "CTRL_SIG")
        self.assertEqual(ctrl.board_b_net, "CTRL_SIG")
        self.assertEqual(len(ctrl.board_a_context["connected_components"]), 1)
        self.assertEqual(len(ctrl.board_b_context["connected_components"]), 1)
        ctrl_a_ic = ctrl.board_a_context["connected_components"][0]
        ctrl_b_ic = ctrl.board_b_context["connected_components"][0]
        self.assertEqual(ctrl_a_ic["designator"], "U1")
        self.assertEqual(ctrl_a_ic["device_name"], "STM32F103C8T6")
        self.assertEqual(ctrl_a_ic["pin_name"], "PA0-WKUP")
        self.assertEqual(ctrl_a_ic["power_rails"], ["3V3", "GND"])
        self.assertEqual(ctrl_a_ic["supply_voltages_v"], [3.3])

        self.assertEqual(ctrl_b_ic["designator"], "U1")
        self.assertEqual(ctrl_b_ic["device_name"], "PCF8574T/3,518")
        self.assertEqual(ctrl_b_ic["pin_name"], "P0")
        self.assertEqual(ctrl_b_ic["power_rails"], ["+5V", "GND"])
        self.assertEqual(ctrl_b_ic["supply_voltages_v"], [5.0])

        # H1.3/H1.4 (I2C_SDA / I2C_SCL): zero pull-ups on both boards
        for pin_num, net_name, pin_a_name, pin_b_name in (
            ("3", "I2C_SDA", "PB7", "SDA"),
            ("4", "I2C_SCL", "PB6", "SCL"),
        ):
            pair = by_pin[pin_num]
            self.assertEqual(pair.board_a_net, net_name)
            self.assertEqual(pair.board_b_net, net_name)
            self.assertEqual(pair.board_a_context["pull_up_resistors"], [])
            self.assertEqual(pair.board_a_context["pull_down_resistors"], [])
            self.assertEqual(pair.board_b_context["pull_up_resistors"], [])
            self.assertEqual(pair.board_b_context["pull_down_resistors"], [])
            self.assertEqual(pair.board_a_context["connected_components"][0]["power_rails"], ["3V3", "GND"])
            self.assertEqual(pair.board_a_context["connected_components"][0]["pin_name"], pin_a_name)
            self.assertEqual(pair.board_b_context["connected_components"][0]["power_rails"], ["+5V", "GND"])
            self.assertEqual(pair.board_b_context["connected_components"][0]["pin_name"], pin_b_name)

        # H1.6 <-> H2.6 (LED_DRV): Board1 PA1 -> Board2 R1 (1kΩ) -> $1N18 -> LED1 -> GND
        led_drv = by_pin["6"]
        self.assertEqual(led_drv.board_a_net, "LED_DRV")
        self.assertEqual(led_drv.board_a_context["connected_components"][0]["pin_name"], "PA1")
        self.assertEqual(led_drv.board_b_context["pull_up_resistors"], [])
        self.assertEqual(led_drv.board_b_context["pull_down_resistors"], [])
        passives = led_drv.board_b_context["passive_components"]
        self.assertEqual(len(passives), 1)
        r1 = passives[0]
        self.assertEqual(r1["designator"], "R1")
        self.assertEqual(r1["kind"], "resistor")
        self.assertEqual(r1["value"], "1kΩ")
        self.assertEqual(r1["role"], "series")
        self.assertEqual(r1["terminated_net"], "GND")
        self.assertEqual(len(r1["series_chain"]), 1)
        self.assertEqual(r1["series_chain"][0]["designator"], "LED1")
        self.assertEqual(r1["series_chain"][0]["device_name"], "GL0603UR01")
        self.assertEqual(r1["series_chain"][0]["kind"], "led")
        self.assertTrue(
            any("R1" in s and "LED1" in s and "GND" in s for s in led_drv.board_b_context["series_paths"])
        )

        # Connectors themselves must NOT appear in connected_components
        for pair in enriched_pairs:
            for ctx in (pair.board_a_context, pair.board_b_context):
                refs = {c["designator"] for c in ctx["connected_components"]}
                self.assertNotIn("H1", refs)
                self.assertNotIn("H2", refs)

    def test_pull_up_and_pull_down_detection_and_power_net_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = _build_pull_fixture(Path(tmp) / "PullFixture")
            board = parse_eprj3(proj, require_pcb=True)

            sig_ctx = extract_pin_subcircuit_context(board, "J1", "3")
            self.assertEqual(sig_ctx["net_name"], "SIG_BUS")
            self.assertEqual(len(sig_ctx["pull_up_resistors"]), 1)
            self.assertEqual(sig_ctx["pull_up_resistors"][0]["designator"], "R1")
            self.assertEqual(sig_ctx["pull_up_resistors"][0]["value"], "4.7k")
            self.assertEqual(sig_ctx["pull_up_resistors"][0]["to_net"], "3V3")
            self.assertEqual(sig_ctx["pull_up_resistors"][0]["voltage_v"], 3.3)

            self.assertEqual(len(sig_ctx["pull_down_resistors"]), 1)
            self.assertEqual(sig_ctx["pull_down_resistors"][0]["designator"], "R2")
            self.assertEqual(sig_ctx["pull_down_resistors"][0]["value"], "10k")
            self.assertEqual(sig_ctx["pull_down_resistors"][0]["to_net"], "GND")

            # Power rail pin itself must NOT report R1 as a pull-up resistor
            pwr_ctx = extract_pin_subcircuit_context(board, "J1", "1")
            self.assertEqual(pwr_ctx["net_name"], "3V3")
            self.assertEqual(pwr_ctx["pull_up_resistors"], [])
            self.assertEqual(pwr_ctx["pull_down_resistors"], [])


if __name__ == "__main__":
    unittest.main()
