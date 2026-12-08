"""Unit tests for reviewer schema validation and `boardlink prepare` blind isolation."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from boardlink import cli
from boardlink.models import DefectCategory, Severity, Verdict
from boardlink.reviewers.schema import (
    ReviewerSchemaError,
    extract_json_from_llm_text,
    load_reviewer_output,
    save_reviewer_output,
    validate_reviewer_output,
)

CASES_DIR = Path(__file__).resolve().parent.parent / "cases"


class TestReviewerSchemaAndPrepare(unittest.TestCase):
    def test_extract_json_with_think_block_and_code_fence(self) -> None:
        raw = """<think>
Checking CTRL_SIG voltage domains: STM32 3V3 vs PCF8574T +5V.
</think>
```json
{
  "reviewer_id": "deepseek",
  "model": "deepseek-reasoner",
  "findings": [
    {
      "category": "signal_level_dir",
      "severity": "high",
      "connection_id": "conn_mixed_hdr",
      "title": "3.3V 与 5V 跨压域直连",
      "pin_pairs": ["H1.5 <-> H2.5"],
      "evidence": "STM32F103C8T6 (3V3) 直连 PCF8574T (+5V)",
      "recommendation": "增加双向电平转换器"
    }
  ]
}
```"""
        parsed = extract_json_from_llm_text(raw)
        out = validate_reviewer_output(parsed)
        self.assertEqual(out.reviewer_id, "deepseek")
        self.assertEqual(out.model, "deepseek-reasoner")
        self.assertEqual(len(out.findings), 1)
        f = out.findings[0]
        self.assertEqual(f.id, "REV-deepseek-001")
        self.assertEqual(f.category, DefectCategory.SIGNAL_LEVEL_DIR)
        self.assertEqual(f.severity, Severity.HIGH)
        self.assertEqual(f.verdict, Verdict.REVIEW_NEEDED)
        self.assertEqual(f.sources, ["deepseek"])

    def test_validate_reviewer_output_rejects_invalid_fields(self) -> None:
        bad_payloads = [
            "not-a-dict",
            {"reviewer_id": "r1", "model": "m1"},  # missing findings
            {
                "reviewer_id": "r1",
                "model": "m1",
                "findings": [
                    {
                        "category": "unknown_cat",
                        "severity": "HIGH",
                        "connection_id": "c1",
                        "title": "t",
                        "pin_pairs": ["H1.1 <-> H2.1"],
                        "evidence": "e",
                        "recommendation": "r",
                    }
                ],
            },
            {
                "reviewer_id": "r1",
                "model": "m1",
                "findings": [
                    {
                        "category": "bus_floating",
                        "severity": "HIGH",
                        "connection_id": "c1",
                        "title": "t",
                        "pin_pairs": [],
                        "evidence": "e",
                        "recommendation": "r",
                    }
                ],
            },
        ]
        for payload in bad_payloads:
            with self.assertRaises(ReviewerSchemaError):
                validate_reviewer_output(payload)

    def test_save_and_load_reviewer_output_roundtrip(self) -> None:
        raw = {
            "reviewer_id": "claude",
            "model": "claude-sonnet",
            "summary": "Found 1 issue",
            "findings": [
                {
                    "id": "CL-01",
                    "category": "bus_floating",
                    "severity": "MEDIUM",
                    "connection_id": "conn_mixed_hdr",
                    "title": "I2C 漏上拉",
                    "pin_pairs": ["H1.3 <-> H2.3", "H1.4 <-> H2.4"],
                    "evidence": "I2C_SDA/I2C_SCL 双端 pull_up_resistors 均为 []",
                    "recommendation": "在 3V3 侧增加 4.7k 上拉电阻",
                }
            ],
        }
        out = validate_reviewer_output(raw)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review_claude.json"
            save_reviewer_output(out, path)
            reloaded = load_reviewer_output(path)
            self.assertEqual(reloaded.reviewer_id, "claude")
            self.assertEqual(reloaded.model, "claude-sonnet")
            self.assertEqual(reloaded.summary, "Found 1 issue")
            self.assertEqual(len(reloaded.findings), 1)
            self.assertEqual(reloaded.findings[0].id, "CL-01")

    def test_cli_prepare_case3_generates_isolated_blind_packet(self) -> None:
        mating_path = CASES_DIR / "case3_mixed_signal" / "mating.json"
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "prepared_case3"
            stdout_buf = StringIO()
            with patch("sys.stdout", stdout_buf):
                rc = cli.main(
                    ["prepare", "--mating", str(mating_path), "--out-dir", str(out_dir)]
                )
            self.assertEqual(rc, 0)
            summary = json.loads(stdout_buf.getvalue())
            self.assertEqual(summary["connection_count"], 1)
            self.assertEqual(summary["pin_pair_count"], 6)
            self.assertEqual(summary["deterministic_finding_count"], 0)

            mate_data = json.loads((out_dir / "mate_result.json").read_text(encoding="utf-8"))
            primary_data = json.loads((out_dir / "primary_input.json").read_text(encoding="utf-8"))
            blind_text = (out_dir / "blind_input.json").read_text(encoding="utf-8")
            blind_data = json.loads(blind_text)

            self.assertEqual(mate_data["case_name"], "case3_mixed_signal")
            self.assertEqual(primary_data["packet_type"], "primary_review_input")
            self.assertEqual(blind_data["packet_type"], "blind_review_input")
            self.assertIn("output_schema", blind_data)

            # Blind packet must NOT leak case name, mating description, or primary/deterministic fields
            self.assertNotIn("deterministic_findings", blind_data)
            self.assertNotIn("mate_result", blind_data)
            self.assertNotIn("case3_mixed_signal", blind_text)
            self.assertNotIn("隐性", blind_text)
            self.assertNotIn("expected", blind_text)

            pairs = {p["board_a_pin"]: p for p in blind_data["connections"][0]["pin_pairs"]}
            self.assertEqual(
                pairs["5"]["board_a_context"]["connected_components"][0]["power_rails"],
                ["3V3", "GND"],
            )
            self.assertEqual(
                pairs["5"]["board_b_context"]["connected_components"][0]["power_rails"],
                ["+5V", "GND"],
            )
            self.assertEqual(pairs["3"]["board_a_context"]["pull_up_resistors"], [])
            self.assertEqual(pairs["3"]["board_b_context"]["pull_up_resistors"], [])
            self.assertEqual(
                pairs["6"]["board_b_context"]["passive_components"][0]["role"],
                "series",
            )


if __name__ == "__main__":
    unittest.main()
