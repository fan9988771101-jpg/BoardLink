"""Smoke tests for BoardLink core data models and CLI."""

from __future__ import annotations

import json
import unittest
from io import StringIO
from unittest.mock import patch

from boardlink import cli
from boardlink.models import (
    AuditReport,
    ConnectorSpec,
    DefectCategory,
    Finding,
    LayerSide,
    PadGeometry,
    PinPair,
    Severity,
    Verdict,
)


class TestModelsAndCli(unittest.TestCase):
    def test_connector_and_audit_report_serialization(self) -> None:
        conn = ConnectorSpec(
            board_name="CoreBoard",
            refdes="J1",
            footprint="HDR-TH_20P-P2.54-V-M-R2-C10",
            layer=LayerSide.BOTTOM,
            rotation_deg=0.0,
            pitch_mm=2.54,
            pads=[
                PadGeometry("1", 0.0, 0.0, LayerSide.BOTTOM, "3V3"),
                PadGeometry("2", 2.54, 0.0, LayerSide.BOTTOM, "GND"),
            ],
        )
        self.assertEqual(conn.pin_count, 2)

        pair = PinPair(
            connection_id="conn_main",
            board_a_ref="J1",
            board_a_pin="1",
            board_a_net="3V3",
            board_b_ref="J2",
            board_b_pin="2",
            board_b_net="GND",
        )
        finding = Finding(
            id="BL-PWR-001",
            category=DefectCategory.POWER_CONFLICT,
            severity=Severity.CRITICAL,
            connection_id="conn_main",
            title="3.3V shorted to GND due to unmirrored header",
            pin_pairs=["J1.1 <-> J2.2"],
            evidence="CoreBoard J1.1 (3V3) mates with BaseBoard J2.2 (GND)",
            recommendation="Mirror J1 footprint or swap odd/even pin assignments",
            verdict=Verdict.CONFIRMED,
            sources=["deterministic_rules", "google/gemini", "deepseek/dsh"],
        )
        report = AuditReport(
            case_name="case1",
            board_a="CoreBoard",
            board_b="BaseBoard",
            pin_pairs=[pair],
            findings=[finding],
        )
        self.assertEqual(report.confirmed_count, 1)
        payload = report.to_dict()
        self.assertEqual(payload["findings"][0]["category"], "power_conflict")
        self.assertEqual(payload["findings"][0]["verdict"], "CONFIRMED")

    def test_cli_doctor_outputs_valid_json(self) -> None:
        buf = StringIO()
        with patch("sys.stdout", buf):
            code = cli.main(["doctor"])
        self.assertEqual(code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertIn("boardlink_version", parsed)
        self.assertIn("python", parsed)


if __name__ == "__main__":
    unittest.main()
