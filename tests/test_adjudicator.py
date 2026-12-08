"""Unit tests for multi-model voting adjudicator (`boardlink.adjudicator`)."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from boardlink import cli
from boardlink.adjudicator import (
    adjudicate_reviews,
    canonicalize_pin_pair,
    canonicalize_pin_pairs,
    render_audit_report_markdown,
)
from boardlink.models import DefectCategory, Finding, PinPair, Severity, Verdict
from boardlink.reviewers.schema import (
    ReviewerOutput,
    save_reviewer_output,
    validate_reviewer_output,
)


def _make_review(
    reviewer_id: str,
    model: str,
    findings: list[dict],
) -> ReviewerOutput:
    return validate_reviewer_output(
        {
            "reviewer_id": reviewer_id,
            "model": model,
            "findings": findings,
        }
    )


def _ctrl_sig_finding(pin_pairs: list[str] | None = None) -> dict:
    return {
        "category": "signal_level_dir",
        "severity": "HIGH",
        "connection_id": "conn_mixed_hdr",
        "title": "CTRL_SIG 3.3V 与 +5V 跨压域直连",
        "pin_pairs": pin_pairs or ["H1.5 <-> H2.5"],
        "evidence": "STM32F103C8T6 (3V3) PA0 直连 PCF8574T (+5V) P0",
        "recommendation": "增加双向电平转换器",
    }


def _i2c_finding(pin_pairs: list[str] | None = None) -> dict:
    return {
        "category": "bus_floating",
        "severity": "MEDIUM",
        "connection_id": "conn_mixed_hdr",
        "title": "I2C_SDA / I2C_SCL 双端均漏上拉电阻",
        "pin_pairs": pin_pairs or ["H1.3 <-> H2.3", "H1.4 <-> H2.4"],
        "evidence": "I2C_SDA 与 I2C_SCL 在双端 pull_up_resistors 均为 []",
        "recommendation": "补齐 I2C 上拉电阻至 3.3V",
    }


def _led_hallucination() -> dict:
    return {
        "category": "bus_floating",
        "severity": "MEDIUM",
        "connection_id": "conn_mixed_hdr",
        "title": "误报：LED_DRV 未接上拉电阻",
        "pin_pairs": ["H1.6 <-> H2.6"],
        "evidence": "LED_DRV pull_up_resistors 为 []",
        "recommendation": "增加上拉电阻",
    }


class TestAdjudicator(unittest.TestCase):
    def test_pin_pair_normalization_preserves_direction_and_sorts_lists(self) -> None:
        variants = [
            "H1.5 <-> H2.5",
            "h1.5<->h2.5",
            "H1.5 ↔ H2.5",
            "Board1.H1.5 -> Board2.H2.5",
            "H1:5 (CTRL_SIG) <-> H2:5 (CTRL_SIG)",
            "H1.Pin5 <=> H2-5",
        ]
        for raw in variants:
            self.assertEqual(canonicalize_pin_pair(raw), "H1.5 <-> H2.5", raw)

        # Must preserve left/right direction (H1.1 <-> H1.2 != H1.2 <-> H1.1)
        self.assertNotEqual(
            canonicalize_pin_pair("H1.1 <-> H1.2"),
            canonicalize_pin_pair("H1.2 <-> H1.1"),
        )

        # Order of multiple pin pairs must normalize identically
        self.assertEqual(
            canonicalize_pin_pairs(["H1.4 <-> H2.4", "H1.3 <-> H2.3"]),
            ("H1.3 <-> H2.3", "H1.4 <-> H2.4"),
        )

    def test_deterministic_override_cannot_be_overturned(self) -> None:
        det_finding = Finding(
            id="BL-ELEC-PWRGND-conn_b2b-1_2",
            category=DefectCategory.POWER_CONFLICT,
            severity=Severity.CRITICAL,
            connection_id="conn_b2b",
            title="电源对地直接短路 (3V3 <-> GND)",
            pin_pairs=["H1.1 <-> H1.2"],
            evidence="3V3 直连 GND",
            recommendation="检查镜像",
            verdict=Verdict.DETERMINISTIC,
            sources=["deterministic_rules.electrical"],
        )
        mate_data = {
            "case_name": "case1",
            "board_a": "CASE1_1",
            "board_b": "CASE1_2",
            "pin_pairs": [],
            "deterministic_findings": [det_finding],
        }
        # Even if 3 reviewers report zero findings (0/3 votes), DETERMINISTIC remains authoritative
        empty_reviews = [
            _make_review("gemini", "gemini-2.5-pro", []),
            _make_review("claude", "claude-sonnet", []),
            _make_review("deepseek", "deepseek-chat", []),
        ]
        report = adjudicate_reviews(mate_data, empty_reviews)
        self.assertEqual(len(report.findings), 1)
        f = report.findings[0]
        self.assertEqual(f.verdict, Verdict.DETERMINISTIC)
        self.assertTrue(f.allow_writeback)
        self.assertEqual(report.confirmed_count, 1)
        self.assertEqual(report.metadata["vote_matrix"][0]["vote_ratio"], "0/3")

        # When 2 reviewers also report the same issue with variant formatting, sources merge
        matching_reviews = [
            _make_review(
                "gemini",
                "gemini-2.5-pro",
                [
                    {
                        "category": "power_conflict",
                        "severity": "HIGH",
                        "connection_id": "conn_b2b",
                        "title": "电源短路",
                        "pin_pairs": ["H1:1 (3V3) -> H1:2 (GND)"],
                        "evidence": "3V3 短接 GND",
                        "recommendation": "修正镜像",
                    }
                ],
            ),
            _make_review("claude", "claude-sonnet", []),
            _make_review("deepseek", "deepseek-chat", []),
        ]
        report_merged = adjudicate_reviews(mate_data, matching_reviews)
        self.assertEqual(report_merged.findings[0].verdict, Verdict.DETERMINISTIC)
        self.assertEqual(report_merged.findings[0].severity, Severity.CRITICAL)
        self.assertEqual(
            report_merged.findings[0].sources,
            ["deterministic_rules.electrical", "gemini"],
        )

    def test_three_model_unanimous_majority_single_hallucination_and_zero_fp(self) -> None:
        mate_data = {
            "case_name": "case3",
            "board_a": "Board1",
            "board_b": "Board2",
            "pin_pairs": [
                PinPair("conn_mixed_hdr", "H1", "5", "CTRL_SIG", "H2", "5", "CTRL_SIG")
            ],
            "deterministic_findings": [],
        }
        reviews = [
            _make_review(
                "gemini",
                "gemini-2.5-pro",
                [
                    _ctrl_sig_finding(["H1.5 <-> H2.5"]),
                    _i2c_finding(["H1.3 <-> H2.3", "H1.4 <-> H2.4"]),
                ],
            ),
            _make_review(
                "claude",
                "claude-sonnet",
                [
                    _ctrl_sig_finding(["Board1.H1.5 -> Board2.H2.5"]),
                    _i2c_finding(["H1:4 (I2C_SCL) <-> H2:4 (I2C_SCL)", "H1:3 <-> H2:3"]),
                ],
            ),
            _make_review(
                "deepseek",
                "deepseek-reasoner",
                [
                    _ctrl_sig_finding(["H1.5 (CTRL_SIG) ↔ H2.5 (CTRL_SIG)"]),
                    _led_hallucination(),
                ],
            ),
        ]
        report = adjudicate_reviews(mate_data, reviews)
        self.assertEqual(len(report.findings), 3)
        by_cat_pair = {
            (f.category, tuple(f.pin_pairs)): f for f in report.findings
        }

        # 3/3 unanimous -> CONFIRMED + allow_writeback=True
        f_ctrl = by_cat_pair[(DefectCategory.SIGNAL_LEVEL_DIR, ("H1.5 <-> H2.5",))]
        self.assertEqual(f_ctrl.verdict, Verdict.CONFIRMED)
        self.assertTrue(f_ctrl.allow_writeback)
        self.assertEqual(f_ctrl.sources, ["gemini", "claude", "deepseek"])

        # 2/3 majority (despite reversed pin_pairs and formatting diffs) -> CONFIRMED + allow_writeback=True
        f_i2c = by_cat_pair[
            (DefectCategory.BUS_FLOATING, ("H1.3 <-> H2.3", "H1.4 <-> H2.4"))
        ]
        self.assertEqual(f_i2c.verdict, Verdict.CONFIRMED)
        self.assertTrue(f_i2c.allow_writeback)
        self.assertEqual(f_i2c.sources, ["gemini", "claude"])

        # 1/3 single hallucination -> REVIEW_NEEDED + allow_writeback=False
        f_led = by_cat_pair[(DefectCategory.BUS_FLOATING, ("H1.6 <-> H2.6",))]
        self.assertEqual(f_led.verdict, Verdict.REVIEW_NEEDED)
        self.assertFalse(f_led.allow_writeback)
        self.assertEqual(f_led.sources, ["deepseek"])
        self.assertEqual(report.confirmed_count, 2)

        # 0/3 zero false positives
        zero_report = adjudicate_reviews(
            mate_data,
            [
                _make_review("gemini", "g", []),
                _make_review("claude", "c", []),
                _make_review("deepseek", "d", []),
            ],
        )
        self.assertEqual(zero_report.findings, [])
        self.assertEqual(zero_report.confirmed_count, 0)

    def test_two_model_majority_and_single_model_default_mode(self) -> None:
        mate_data = {
            "case_name": "degrade_test",
            "board_a": "A",
            "board_b": "B",
            "pin_pairs": [],
            "deterministic_findings": [],
        }
        # Multi-model (>=2): 2/2 -> CONFIRMED, 1/2 -> REVIEW_NEEDED
        r2 = adjudicate_reviews(
            mate_data,
            [
                _make_review("gemini", "g", [_ctrl_sig_finding(), _led_hallucination()]),
                _make_review("deepseek", "d", [_ctrl_sig_finding()]),
            ],
        )
        self.assertEqual(r2.metadata["adjudication_mode"], "multi_model_majority")
        self.assertEqual(r2.metadata["reviewer_count"], 2)
        self.assertEqual(r2.findings[0].verdict, Verdict.CONFIRMED)
        self.assertTrue(r2.findings[0].allow_writeback)
        self.assertEqual(r2.findings[1].verdict, Verdict.REVIEW_NEEDED)
        self.assertFalse(r2.findings[1].allow_writeback)

        # Single-model default (1 reviewer): semantic findings confirm directly with allow_writeback=True
        # Duplicate findings from the same reviewer still deduplicate to 1 vote / 1 finding.
        r1 = adjudicate_reviews(
            mate_data,
            [
                _make_review(
                    "gemini",
                    "Gemini 2.5 Pro (Antigravity)",
                    [_ctrl_sig_finding(), _ctrl_sig_finding()],
                ),
            ],
        )
        self.assertEqual(r1.metadata["adjudication_mode"], "single_model")
        self.assertEqual(r1.metadata["reviewer_count"], 1)
        self.assertEqual(len(r1.findings), 1)
        self.assertEqual(r1.findings[0].verdict, Verdict.CONFIRMED)
        self.assertTrue(r1.findings[0].allow_writeback)
        self.assertEqual(r1.confirmed_count, 1)
        self.assertEqual(r1.metadata["vote_matrix"][0]["vote_ratio"], "1/1")
        self.assertEqual(
            r1.metadata["vote_matrix"][0]["supporting_models"],
            ["Gemini 2.5 Pro (Antigravity)"],
        )

        md_single = render_audit_report_markdown(r1)
        self.assertIn("single_model", md_single)
        self.assertIn("Gemini 2.5 Pro (Antigravity)", md_single)
        self.assertIn("允许写回", md_single)

    def test_cli_adjudicate_generates_json_and_markdown_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mate_path = tmp_path / "mate_result.json"
            mate_path.write_text(
                json.dumps(
                    {
                        "case_name": "case3_sim",
                        "board_a": "Board1",
                        "board_b": "Board2",
                        "connections": [
                            {
                                "connection_id": "conn_mixed_hdr",
                                "board_a": {"name": "Board1"},
                                "board_b": {"name": "Board2"},
                                "pin_pairs": [
                                    {
                                        "connection_id": "conn_mixed_hdr",
                                        "board_a_ref": "H1",
                                        "board_a_pin": "5",
                                        "board_a_net": "CTRL_SIG",
                                        "board_b_ref": "H2",
                                        "board_b_pin": "5",
                                        "board_b_net": "CTRL_SIG",
                                        "displacement_mm": 0.0,
                                    }
                                ],
                                "findings": [],
                            }
                        ],
                        "findings": [],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            r1 = save_reviewer_output(
                _make_review("gemini", "gemini-2.5-pro", [_ctrl_sig_finding(), _i2c_finding()]),
                tmp_path / "r1.json",
            )
            r2 = save_reviewer_output(
                _make_review("claude", "claude-sonnet", [_ctrl_sig_finding(), _i2c_finding()]),
                tmp_path / "r2.json",
            )
            r3 = save_reviewer_output(
                _make_review("deepseek", "deepseek-chat", [_ctrl_sig_finding(), _led_hallucination()]),
                tmp_path / "r3.json",
            )
            out_json = tmp_path / "report.json"
            out_md = tmp_path / "report.md"

            buf = StringIO()
            with patch("sys.stdout", buf):
                rc = cli.main(
                    [
                        "adjudicate",
                        "--mate",
                        str(mate_path),
                        "--review",
                        str(r1),
                        "--review",
                        str(r2),
                        "--review",
                        str(r3),
                        "--out-json",
                        str(out_json),
                        "--out-md",
                        str(out_md),
                    ]
                )
            self.assertEqual(rc, 0)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary["confirmed_count"], 2)
            self.assertEqual(summary["finding_count"], 3)

            report_json = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(report_json["confirmed_count"], 2)
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("审委投票汇总矩阵", md_text)
            self.assertIn("3/3", md_text)
            self.assertIn("2/3", md_text)
            self.assertIn("1/3", md_text)
            self.assertIn("否（禁止写回）", md_text)
            self.assertIn("CONFIRMED", md_text)
            self.assertIn("REVIEW_NEEDED", md_text)
            self.assertIn("H1.5", md_text)
            self.assertIn("0 缺陷", render_audit_report_markdown(adjudicate_reviews(
                {
                    "case_name": "x",
                    "board_a": "A",
                    "board_b": "B",
                    "pin_pairs": [],
                    "deterministic_findings": [],
                },
                [],
            )))


if __name__ == "__main__":
    unittest.main()
