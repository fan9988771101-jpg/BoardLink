"""Unit tests for reviewer schema validation and `boardlink prepare` blind isolation."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from boardlink import cli
from boardlink.models import DefectCategory, Severity, Verdict
from boardlink.reviewers.dsh import (
    ReviewerNotConfiguredError,
    load_env_file,
    probe_blind_review_backends,
    resolve_runtime_env,
    run_blind_review,
    run_dsh_cli_review,
    run_openai_compat_review,
)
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


class TestBlindReviewAdapter(unittest.TestCase):
    def _sample_blind_packet(self) -> dict:
        return {
            "schema_version": "1.0",
            "packet_type": "blind_review_input",
            "packet_id": "blind_audit_packet",
            "connections": [
                {
                    "connection_id": "conn_mixed_hdr",
                    "pin_pairs": [
                        {
                            "board_a_ref": "H1",
                            "board_a_pin": "5",
                            "board_a_net": "CTRL_SIG",
                            "board_b_ref": "H2",
                            "board_b_pin": "5",
                            "board_b_net": "CTRL_SIG",
                        }
                    ],
                }
            ],
        }

    def _valid_llm_json_text(self, reviewer_id: str = "deepseek", model: str = "deepseek-reasoner") -> str:
        payload = {
            "reviewer_id": reviewer_id,
            "model": model,
            "findings": [
                {
                    "category": "signal_level_dir",
                    "severity": "HIGH",
                    "connection_id": "conn_mixed_hdr",
                    "title": "3.3V 与 +5V 跨压域直连",
                    "pin_pairs": ["H1.5 <-> H2.5"],
                    "evidence": "STM32F103C8T6 (3V3) 直连 PCF8574T (+5V)",
                    "recommendation": "增加电平转换器件",
                }
            ],
        }
        return f"<think>reasoning...</think>\n```json\n{json.dumps(payload, ensure_ascii=False)}\n```"

    def test_env_file_loading_and_real_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "# comment\n"
                "DEEPSEEK_API_KEY='from_dotenv'\n"
                'DEEPSEEK_MODEL="deepseek-reasoner"\n',
                encoding="utf-8",
            )
            parsed = load_env_file(env_path)
            self.assertEqual(parsed["DEEPSEEK_API_KEY"], "from_dotenv")
            self.assertEqual(parsed["DEEPSEEK_MODEL"], "deepseek-reasoner")

            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "from_os_env"}, clear=True):
                merged = resolve_runtime_env(env_path)
                self.assertEqual(merged["DEEPSEEK_API_KEY"], "from_os_env")
                self.assertEqual(merged["DEEPSEEK_MODEL"], "deepseek-reasoner")

    def test_dsh_cli_review_stdin_and_file_template_modes(self) -> None:
        packet = self._sample_blind_packet()
        llm_text = self._valid_llm_json_text(reviewer_id="deepseek", model="deepseek-chat")

        # 1. Stdin mode via BOARDLINK_DSH_CMD
        with (
            patch.dict(os.environ, {"BOARDLINK_DSH_CMD": "dsh run --silent"}, clear=True),
            patch("boardlink.reviewers.dsh.shutil.which", return_value=None),
            patch("boardlink.reviewers.dsh.subprocess.run") as mock_run,
        ):
            mock_run.return_value = subprocess.CompletedProcess(
                args=["dsh", "run", "--silent"],
                returncode=0,
                stdout=llm_text,
                stderr="",
            )
            out = run_dsh_cli_review(packet, reviewer_id="deepseek", model="deepseek-chat")
            self.assertEqual(out.reviewer_id, "deepseek")
            self.assertEqual(len(out.findings), 1)
            self.assertIsNotNone(mock_run.call_args.kwargs["input"])

        # 2. {prompt_file} + {output_file} template mode
        def _fake_file_cmd(cmd_args, **kwargs):
            out_idx = cmd_args.index("--out") + 1
            Path(cmd_args[out_idx]).write_text(llm_text, encoding="utf-8")
            return subprocess.CompletedProcess(args=cmd_args, returncode=0, stdout="", stderr="")

        with (
            patch.dict(os.environ, {}, clear=True),
            patch("boardlink.reviewers.dsh.subprocess.run", side_effect=_fake_file_cmd) as mock_run2,
        ):
            out2 = run_dsh_cli_review(
                packet,
                dsh_cmd="dsh exec --prompt {prompt_file} --out {output_file} --model {model}",
                reviewer_id="deepseek",
                model="deepseek-reasoner",
            )
            self.assertEqual(out2.findings[0].category, DefectCategory.SIGNAL_LEVEL_DIR)
            self.assertIsNone(mock_run2.call_args.kwargs["input"])

    def test_openai_compat_review_with_mocked_urlopen(self) -> None:
        packet = self._sample_blind_packet()
        llm_text = self._valid_llm_json_text(reviewer_id="deepseek", model="deepseek-reasoner")
        api_resp_bytes = json.dumps(
            {"choices": [{"message": {"content": llm_text}}]}
        ).encode("utf-8")

        fake_cm = MagicMock()
        fake_cm.__enter__.return_value = BytesIO(api_resp_bytes)
        fake_cm.__exit__.return_value = False

        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-123"}, clear=True),
            patch("boardlink.reviewers.dsh.urllib.request.urlopen", return_value=fake_cm) as mock_open,
        ):
            out = run_openai_compat_review(
                packet, reviewer_id="deepseek", model="deepseek-reasoner"
            )
            self.assertEqual(out.reviewer_id, "deepseek")
            self.assertEqual(out.model, "deepseek-reasoner")
            self.assertEqual(len(out.findings), 1)
            req = mock_open.call_args.args[0]
            self.assertEqual(req.full_url, "https://api.deepseek.com/v1/chat/completions")
            self.assertEqual(req.headers["Authorization"], "Bearer sk-test-123")

    def test_auto_priority_and_unconfigured_graceful_error(self) -> None:
        packet = self._sample_blind_packet()
        llm_text = self._valid_llm_json_text(reviewer_id="deepseek", model="deepseek-chat")

        # When both DSH and API key exist, auto prefers DSH
        with (
            patch.dict(
                os.environ,
                {"BOARDLINK_DSH_CMD": "dsh run", "DEEPSEEK_API_KEY": "sk-abc"},
                clear=True,
            ),
            patch("boardlink.reviewers.dsh.shutil.which", return_value=None),
            patch(
                "boardlink.reviewers.dsh.subprocess.run",
                return_value=subprocess.CompletedProcess(["dsh"], 0, stdout=llm_text, stderr=""),
            ),
        ):
            out, used = run_blind_review(packet)
            self.assertEqual(used, "dsh")
            self.assertEqual(len(out.findings), 1)

        # When neither DSH nor API key is configured, raises ReviewerNotConfiguredError & CLI exits 2 cleanly
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            in_file = tmp_path / "blind_input.json"
            out_file = tmp_path / "review_deepseek.json"
            in_file.write_text(json.dumps(packet), encoding="utf-8")

            with (
                patch.dict(os.environ, {}, clear=True),
                patch("boardlink.reviewers.dsh.shutil.which", return_value=None),
                patch("pathlib.Path.cwd", return_value=tmp_path),
            ):
                probe = probe_blind_review_backends()
                self.assertIsNone(probe["recommended_backend"])
                with self.assertRaises(ReviewerNotConfiguredError) as ctx:
                    run_blind_review(packet)
                self.assertIn("DEEPSEEK_API_KEY", str(ctx.exception))

                err_buf = StringIO()
                with patch("sys.stderr", err_buf):
                    rc = cli.main(
                        ["review", "--input", str(in_file), "--out", str(out_file)]
                    )
                self.assertEqual(rc, 2)
                self.assertIn("DEEPSEEK_API_KEY", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
