"""Unit tests for deterministic electrical rules (`check_electrical_mating`)."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from boardlink import cli
from boardlink.geometry import load_mating_config
from boardlink.models import DefectCategory, PinPair, Severity, Verdict
from boardlink.rules import (
    check_electrical_mating,
    classify_uart_direction,
    extract_voltage_v,
    is_ground_net,
    is_power_rail,
)


def _pair(
    net_a: str,
    net_b: str,
    *,
    pin_a: str = "1",
    pin_b: str = "1",
    conn_id: str = "conn_test",
) -> PinPair:
    return PinPair(
        connection_id=conn_id,
        board_a_ref="J1",
        board_a_pin=pin_a,
        board_a_net=net_a,
        board_b_ref="J2",
        board_b_pin=pin_b,
        board_b_net=net_b,
    )


class TestDeterministicElectricalRules(unittest.TestCase):
    def test_power_to_ground_short_positive_and_negative(self) -> None:
        grounds = ["GND", "AGND", "DGND", "PGND", "VSS", "AVSS", "/PWR/GND"]
        rails = ["3V3", "3.3V", "5V", "1V8", "12V", "VBAT", "VBUS", "VCC", "VDD", "VCC_3V3"]

        for gnd in grounds:
            for rail in rails:
                findings_ab = check_electrical_mating([_pair(rail, gnd, pin_a="1", pin_b="2")])
                self.assertEqual(len(findings_ab), 1, f"Expected short for {rail} <-> {gnd}")
                f = findings_ab[0]
                self.assertEqual(f.category, DefectCategory.POWER_CONFLICT)
                self.assertEqual(f.severity, Severity.CRITICAL)
                self.assertEqual(f.verdict, Verdict.DETERMINISTIC)
                self.assertEqual(f.pin_pairs, ["J1.1 <-> J2.2"])

                findings_ba = check_electrical_mating([_pair(gnd, rail, pin_a="2", pin_b="1")])
                self.assertEqual(len(findings_ba), 1, f"Expected short for {gnd} <-> {rail}")
                self.assertEqual(findings_ba[0].category, DefectCategory.POWER_CONFLICT)

        # Negative cases: GND-to-GND and control/sense/signal pins must NOT trigger power-ground short
        safe_pairs = [
            _pair("GND", "AGND"),
            _pair("DGND", "VSS"),
            _pair("5V_EN", "GND"),
            _pair("VBUS_DET", "GND"),
            _pair("VBAT_ADC", "AGND"),
            _pair("I2C_SDA_3V3", "GND"),
            _pair("GND_DETECT", "3V3"),
            _pair("VCC_PG", "GND"),
            _pair("", "GND"),
        ]
        self.assertEqual(check_electrical_mating(safe_pairs), [])
        self.assertTrue(is_ground_net("GND_5V"))
        self.assertFalse(is_power_rail("GND_5V")[0])

    def test_nominal_voltage_rail_conflicts(self) -> None:
        conflict_pairs = [
            ("5V", "3V3"),
            ("3.3V", "1V8"),
            ("12V", "5V"),
            ("+5V_USB", "VCC_3V3"),
            ("+5V", "-5V"),
            ("/PWR/VDD_3V3", "VBUS_5V"),
        ]
        for net_a, net_b in conflict_pairs:
            findings = check_electrical_mating([_pair(net_a, net_b)])
            self.assertEqual(len(findings), 1, f"Expected voltage conflict for {net_a} <-> {net_b}")
            f = findings[0]
            self.assertTrue(f.id.startswith("BL-ELEC-VOLT-"))
            self.assertEqual(f.category, DefectCategory.POWER_CONFLICT)
            self.assertEqual(f.severity, Severity.CRITICAL)
            self.assertEqual(f.verdict, Verdict.DETERMINISTIC)

        # Safe same-voltage, unannotated generic rail, or signal/enable nets
        safe_pairs = [
            _pair("3V3", "3.3V"),
            _pair("5V", "5V0"),
            _pair("VCC_3V3", "VDD_3V3"),
            _pair("5V", "VCC"),
            _pair("3V3", "VDD"),
            _pair("5V_EN", "3V3_EN"),
            _pair("UART_TX_3V3", "UART_RX_5V"),
        ]
        self.assertEqual(check_electrical_mating(safe_pairs), [])
        self.assertEqual(extract_voltage_v("-12V"), -12.0)
        self.assertEqual(extract_voltage_v("VDD1V8"), 1.8)
        self.assertEqual(extract_voltage_v("DC5V"), 5.0)
        self.assertIsNone(extract_voltage_v("0V"))

    def test_uart_direction_collision_and_token_guards(self) -> None:
        collision_pairs = [
            ("UART_TX", "UART_TX"),
            ("UART1_TX", "DBG_TX"),
            ("TXD", "TX"),
            ("UART_RX", "UART_RX"),
            ("RXD0", "RX1"),
            ("/COMM/UART_TX", "MCU_TXD"),
        ]
        for net_a, net_b in collision_pairs:
            findings = check_electrical_mating([_pair(net_a, net_b, pin_a="3", pin_b="4")])
            self.assertEqual(len(findings), 1, f"Expected UART dir conflict for {net_a} <-> {net_b}")
            f = findings[0]
            self.assertTrue(f.id.startswith("BL-ELEC-UARTDIR-"))
            self.assertEqual(f.category, DefectCategory.SIGNAL_LEVEL_DIR)
            self.assertEqual(f.severity, Severity.HIGH)
            self.assertEqual(f.verdict, Verdict.DETERMINISTIC)

        # Proper crossover and non-UART / enable tokens must NOT false-positive
        safe_pairs = [
            _pair("UART_TX", "UART_RX"),
            _pair("UART_RX", "UART_TX"),
            _pair("TX_EN", "TX_EN"),
            _pair("RS485_TX_EN", "TX_ENABLE"),
            _pair("TXEN", "TXEN"),
            _pair("TX_LED", "TX_LED"),
            _pair("TX_CLK", "TX_CLK"),
            _pair("CAN_TX", "CAN_TX"),
            _pair("RMII_TXD0", "RMII_TXD0"),
            _pair("EXT_INT", "EXT_INT"),
            _pair("UART_TX_RX", "UART_TX_RX"),
        ]
        self.assertEqual(check_electrical_mating(safe_pairs), [])
        self.assertEqual(classify_uart_direction("TX_EN"), None)
        self.assertEqual(classify_uart_direction("UART2_TXD"), "TX")
        self.assertEqual(classify_uart_direction("DEBUG_RX"), "RX")


def _rec(header: dict, data: dict | None = None) -> str:
    h = json.dumps(header, separators=(",", ":"), ensure_ascii=False)
    if data is None:
        return f"{h}|||\n"
    d = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return f"{h}||{d}|\n"


def _make_demo_eprj3(
    root: Path,
    *,
    name: str,
    refdes: str,
    nets: dict[str, str],
    pitch_mil: float = 100.0,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "sch" / "Schematic1").mkdir(parents=True, exist_ok=True)
    (root / "pcb").mkdir(parents=True, exist_ok=True)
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

    pin_count = len(nets)
    rows = pin_count // 2
    half_x = pitch_mil / 2.0
    pcb_lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "FOOTPRINT", "uuid": "fp_hdr"}),
        _rec({"type": "META", "ticket": 2, "id": "META"}, {"title": f"HDR-2x{rows}-P{pitch_mil}mil"}),
    ]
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
                {"layerId": 1, "x": 1000, "y": 1000, "angle": 0, "attrs": {}},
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


class TestCliMateWithConfigAndElectricalRules(unittest.TestCase):
    def test_cli_mate_single_and_multi_mating_json(self) -> None:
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
        # Deliberately swap TX/RX order vs board_a on pins 3/4 to verify both PWRGND and UARTDIR
        nets_b = {
            "1": "3V3",
            "2": "GND",
            "3": "UART_RX",
            "4": "UART_TX",
            "5": "SPI_SCK",
            "6": "SPI_MOSI",
            "7": "SPI_MISO",
            "8": "SPI_CS",
            "9": "I2C_SCL",
            "10": "I2C_SDA",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_demo_eprj3(root / "board_a_core", name="CoreBoard", refdes="J1", nets=nets_a)
            _make_demo_eprj3(root / "board_b_base", name="BaseBoard", refdes="J2", nets=nets_b)
            _make_demo_eprj3(
                root / "board_b_2mm",
                name="BaseBoard2mm",
                refdes="J2",
                nets=nets_b,
                pitch_mil=2.0 / 0.0254,
            )

            single_cfg = root / "mating_single.json"
            single_cfg.write_text(
                json.dumps(
                    {
                        "connection_id": "conn_b2b",
                        "board_a": "./board_a_core",
                        "board_b": "./board_b_base",
                        "board_a_ref": "J1",
                        "board_b_ref": "J2",
                        "mode": "b2b_face_to_face",
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            out1 = StringIO()
            with patch("sys.stdout", out1):
                rc1 = cli.main(["mate", "--mating", str(single_cfg)])
            self.assertEqual(rc1, 0)
            payload1 = json.loads(out1.getvalue())
            self.assertEqual(payload1["connection_id"], "conn_b2b")
            ids1 = {f["id"] for f in payload1["findings"]}
            self.assertEqual(
                ids1,
                {
                    "BL-ELEC-PWRGND-conn_b2b-1_2",
                    "BL-ELEC-PWRGND-conn_b2b-2_1",
                    "BL-ELEC-UARTDIR-conn_b2b-3_4",
                    "BL-ELEC-UARTDIR-conn_b2b-4_3",
                },
            )
            for f in payload1["findings"]:
                self.assertEqual(f["verdict"], "DETERMINISTIC")

            multi_cfg = root / "mating_multi.json"
            multi_cfg.write_text(
                json.dumps(
                    {
                        "case_name": "multi_case",
                        "board_a": "./board_a_core",
                        "board_b": "./board_b_base",
                        "connections": [
                            {
                                "connection_id": "conn_1",
                                "board_a_ref": "J1",
                                "board_b_ref": "J2",
                                "mode": "b2b_face_to_face",
                            },
                            {
                                "connection_id": "conn_2",
                                "board_b": "./board_b_2mm",
                                "board_a_ref": "J1",
                                "board_b_ref": "J2",
                                "mode": "b2b_face_to_face",
                            },
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            out2 = StringIO()
            with patch("sys.stdout", out2):
                rc2 = cli.main(["mate", "--mating", str(multi_cfg)])
            self.assertEqual(rc2, 0)
            payload2 = json.loads(out2.getvalue())
            self.assertEqual(payload2["case_name"], "multi_case")
            self.assertEqual(payload2["connection_count"], 2)
            self.assertEqual(len(payload2["connections"]), 2)
            all_ids = {f["id"] for f in payload2["findings"]}
            self.assertIn("BL-ELEC-PWRGND-conn_1-1_2", all_ids)
            self.assertIn("BL-PHYS-PITCH-conn_2", all_ids)

    def test_cli_mate_missing_args_or_invalid_config_returns_2(self) -> None:
        err1 = StringIO()
        with patch("sys.stderr", err1):
            rc1 = cli.main(["mate"])
        self.assertEqual(rc1, 2)
        self.assertIn("--mating", err1.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            bad_cfg = Path(tmp) / "bad.json"
            bad_cfg.write_text('{"connections": []}', encoding="utf-8")
            err2 = StringIO()
            with patch("sys.stderr", err2):
                rc2 = cli.main(["mate", "--mating", str(bad_cfg)])
            self.assertEqual(rc2, 2)
            self.assertIn("connections", err2.getvalue())

    def test_standard_case_skeletons_are_valid(self) -> None:
        cases_dir = Path(__file__).resolve().parent.parent / "cases"
        expected_cases = [
            "case1_b2b_mirror",
            "case2_fpc_reverse",
            "case3_mixed_signal",
        ]
        for case_name in expected_cases:
            case_dir = cases_dir / case_name
            mating_path = case_dir / "mating.json"
            expected_path = case_dir / "expected.json"
            self.assertTrue(mating_path.is_file(), f"Missing {mating_path}")
            self.assertTrue(expected_path.is_file(), f"Missing {expected_path}")

            cfg = load_mating_config(mating_path)
            self.assertEqual(cfg.case_name, case_name)
            self.assertGreaterEqual(len(cfg.entries), 1)
            for entry in cfg.entries:
                self.assertAlmostEqual(entry.spec.pitch_tolerance_mm, 0.03)
                self.assertAlmostEqual(entry.spec.pad_tolerance_mm, 0.15)

            expected = json.loads(expected_path.read_text(encoding="utf-8"))
            self.assertEqual(expected["case_name"], case_name)
            self.assertIsInstance(expected["deterministic_expected"], list)
            self.assertIsInstance(expected["llm_semantic_expected"], list)
            self.assertIn("zero_false_positive_pins", expected)


if __name__ == "__main__":
    unittest.main()
