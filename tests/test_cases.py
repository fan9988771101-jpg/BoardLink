"""End-to-end regression tests for the 3 archived real `.eprj3` dual-board cases."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from boardlink import cli
from boardlink.parser import list_eprj3_boards, parse_eprj3

CASES_DIR = Path(__file__).resolve().parent.parent / "cases"


def _run_cli_json(argv: list[str]) -> dict:
    buf = StringIO()
    with patch("sys.stdout", buf):
        rc = cli.main(argv)
    if rc != 0:
        raise AssertionError(f"CLI {argv!r} exited with code {rc}")
    return json.loads(buf.getvalue())


def _assert_matches_deterministic_expected(
    findings: list[dict], expected_entries: list[dict]
) -> None:
    assert len(findings) == len(expected_entries), (
        f"Expected {len(expected_entries)} deterministic findings, got {len(findings)}: {findings}"
    )
    for exp in expected_entries:
        matches = [
            f
            for f in findings
            if f["id"].startswith(exp["rule_prefix"])
            and f["category"] == exp["category"]
            and f["severity"] == exp["severity"]
            and f["verdict"] == exp["verdict"]
            and f["connection_id"] == exp["connection_id"]
            and exp["pin_pair"] in f["pin_pairs"]
        ]
        assert len(matches) == 1, f"Missing or duplicate finding for {exp}: {findings}"


class TestRealArchivedCasesEndToEnd(unittest.TestCase):
    def test_case1_b2b_mirror_end_to_end(self) -> None:
        case_dir = CASES_DIR / "case1_b2b_mirror"
        proj_dir = case_dir / "project"
        expected = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))

        self.assertEqual(list_eprj3_boards(proj_dir), ["CASE1_1", "CASE1_2"])

        payload = _run_cli_json(["mate", "--mating", str(case_dir / "mating.json")])
        self.assertEqual(payload["case_name"], "case1_b2b_mirror")
        self.assertEqual(payload["connection_count"], 1)

        conn = payload["connections"][0]
        self.assertEqual(conn["board_a"]["name"], "CASE1_1")
        self.assertEqual(conn["board_a"]["refdes"], "H1")
        self.assertEqual(conn["board_a"]["signal_pin_count"], 10)
        self.assertEqual(conn["board_a"]["filtered_pad_count"], 0)
        self.assertAlmostEqual(conn["board_a"]["pitch_mm"], 2.54, places=2)

        self.assertEqual(conn["board_b"]["name"], "CASE1_2")
        self.assertEqual(conn["board_b"]["refdes"], "H1")
        self.assertEqual(conn["board_b"]["signal_pin_count"], 10)
        self.assertEqual(conn["board_b"]["filtered_pad_count"], 0)
        self.assertAlmostEqual(conn["board_b"]["pitch_mm"], 2.54, places=2)

        self.assertIsNone(conn["fpc_reversed"])
        self.assertEqual(conn["max_displacement_mm"], 0.0)
        self.assertEqual(conn["unmatched_a"], [])
        self.assertEqual(conn["unmatched_b"], [])

        # Complete odd/even mirror swap mapping: 1<->2, 2<->1, ..., 9<->10, 10<->9
        pin_pairs = conn["pin_pairs"]
        self.assertEqual(
            [(p["board_a_pin"], p["board_b_pin"]) for p in pin_pairs],
            [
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
            ],
        )
        self.assertEqual(
            [(p["board_a_net"], p["board_b_net"]) for p in pin_pairs[:2]],
            [("3V3", "GND"), ("GND", "3V3")],
        )

        _assert_matches_deterministic_expected(
            payload["findings"], expected["deterministic_expected"]
        )

        # Direct CLI invocation using single-project multi-board flags (--board-a only + sub-board names)
        direct = _run_cli_json(
            [
                "mate",
                "--board-a",
                str(proj_dir),
                "--board-a-name",
                "CASE1_1",
                "--board-b-name",
                "CASE1_2",
                "--ref-a",
                "H1",
                "--ref-b",
                "H1",
                "--mode",
                "b2b_face_to_face",
                "--rotation-offset",
                "180",
                "--connection-id",
                "conn_b2b_main",
            ]
        )
        self.assertEqual(direct["pin_pairs"], pin_pairs)
        _assert_matches_deterministic_expected(
            direct["findings"], expected["deterministic_expected"]
        )

    def test_case2_fpc_reverse_end_to_end(self) -> None:
        case_dir = CASES_DIR / "case2_fpc_reverse"
        proj_dir = case_dir / "project"
        expected = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))

        self.assertEqual(list_eprj3_boards(proj_dir), ["Board1", "Board2"])

        payload = _run_cli_json(["mate", "--mating", str(case_dir / "mating.json")])
        self.assertEqual(payload["case_name"], "case2_fpc_reverse")
        self.assertEqual(payload["connection_count"], 1)

        conn = payload["connections"][0]
        self.assertEqual(conn["board_a"]["name"], "Board1")
        self.assertEqual(conn["board_a"]["refdes"], "FPC1")
        self.assertEqual(conn["board_a"]["signal_pin_count"], 10)
        self.assertEqual(conn["board_a"]["filtered_pad_count"], 2)
        self.assertAlmostEqual(conn["board_a"]["pitch_mm"], 0.5, places=2)

        self.assertEqual(conn["board_b"]["name"], "Board2")
        self.assertEqual(conn["board_b"]["refdes"], "FPC1")
        self.assertEqual(conn["board_b"]["signal_pin_count"], 10)
        self.assertEqual(conn["board_b"]["filtered_pad_count"], 2)
        self.assertAlmostEqual(conn["board_b"]["pitch_mm"], 0.5, places=2)

        self.assertTrue(conn["fpc_reversed"])
        self.assertEqual(conn["unmatched_a"], [])
        self.assertEqual(conn["unmatched_b"], [])

        pin_pairs = conn["pin_pairs"]
        self.assertEqual(
            [(p["board_a_pin"], p["board_b_pin"]) for p in pin_pairs],
            [(str(i), str(11 - i)) for i in range(1, 11)],
        )
        _assert_matches_deterministic_expected(
            payload["findings"], expected["deterministic_expected"]
        )

    def test_case3_mixed_signal_zero_false_positives_and_context(self) -> None:
        case_dir = CASES_DIR / "case3_mixed_signal"
        proj_dir = case_dir / "project"
        expected = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))

        self.assertEqual(list_eprj3_boards(proj_dir), ["Board1", "Board2"])

        payload = _run_cli_json(
            ["mate", "--mating", str(case_dir / "mating.json"), "--include-context"]
        )
        self.assertEqual(payload["case_name"], "case3_mixed_signal")
        self.assertEqual(payload["connection_count"], 1)

        conn = payload["connections"][0]
        self.assertEqual(conn["board_a"]["name"], "Board1")
        self.assertEqual(conn["board_a"]["refdes"], "H1")
        self.assertEqual(conn["board_a"]["signal_pin_count"], 6)
        self.assertEqual(conn["board_a"]["filtered_pad_count"], 0)

        self.assertEqual(conn["board_b"]["name"], "Board2")
        self.assertEqual(conn["board_b"]["refdes"], "H2")
        self.assertEqual(conn["board_b"]["signal_pin_count"], 6)
        self.assertEqual(conn["board_b"]["filtered_pad_count"], 0)

        self.assertIsNone(conn["fpc_reversed"])
        self.assertEqual(conn["max_displacement_mm"], 0.0)

        pin_pairs = conn["pin_pairs"]
        self.assertEqual(
            [
                (p["board_a_pin"], p["board_b_pin"], p["board_a_net"], p["board_b_net"])
                for p in pin_pairs
            ],
            [
                ("1", "1", "GND", "GND"),
                ("2", "2", "3V3", "3V3"),
                ("3", "3", "I2C_SDA", "I2C_SDA"),
                ("4", "4", "I2C_SCL", "I2C_SCL"),
                ("5", "5", "CTRL_SIG", "CTRL_SIG"),
                ("6", "6", "LED_DRV", "LED_DRV"),
            ],
        )

        # Deterministic stage must emit 0 defects (0 false positives)
        self.assertEqual(expected["deterministic_expected"], [])
        self.assertEqual(payload["findings"], [])
        self.assertEqual(conn["findings"], [])

        # Subcircuit context preserved for M4 semantic review
        by_pin = {p["board_a_pin"]: p for p in pin_pairs}
        ctrl_a_devs = {ep["device_name"] for ep in by_pin["5"]["board_a_context"]["peer_endpoints"]}
        ctrl_b_devs = {ep["device_name"] for ep in by_pin["5"]["board_b_context"]["peer_endpoints"]}
        self.assertIn("STM32F103C8T6", ctrl_a_devs)
        self.assertIn("PCF8574T/3,518", ctrl_b_devs)

        sda_a_devs = {ep["device_name"] for ep in by_pin["3"]["board_a_context"]["peer_endpoints"]}
        sda_b_devs = {ep["device_name"] for ep in by_pin["3"]["board_b_context"]["peer_endpoints"]}
        self.assertEqual(sda_a_devs, {"STM32F103C8T6"})
        self.assertEqual(sda_b_devs, {"PCF8574T/3,518"})

    def test_two_separate_projects_mode_remains_compatible(self) -> None:
        from shutil import copytree

        case3_proj = CASES_DIR / "case3_mixed_signal" / "project"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_a = tmp_path / "board_a"
            proj_b = tmp_path / "board_b"
            copytree(case3_proj, proj_a)
            copytree(case3_proj, proj_b)

            # Separate `.eprj3` calls without board_name continue to work seamlessly
            parsed_a = parse_eprj3(proj_a, require_pcb=True)
            parsed_b = parse_eprj3(proj_b, require_pcb=True)
            self.assertEqual(parsed_a.name, "case3")
            self.assertEqual(parsed_b.name, "case3")

            payload = _run_cli_json(
                [
                    "mate",
                    "--board-a",
                    str(proj_a),
                    "--board-a-name",
                    "Board1",
                    "--ref-a",
                    "H1",
                    "--board-b",
                    str(proj_b),
                    "--board-b-name",
                    "Board2",
                    "--ref-b",
                    "H2",
                    "--mode",
                    "b2b_same_orientation",
                ]
            )
            self.assertEqual(len(payload["pin_pairs"]), 6)
            self.assertEqual(payload["findings"], [])


if __name__ == "__main__":
    unittest.main()
