"""Unified reviewer output contract and JSON validation helpers."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from boardlink.models import DefectCategory, Finding, Severity, Verdict


class ReviewerSchemaError(ValueError):
    """Raised when a reviewer payload fails strict `ReviewerOutput` schema validation."""


REVIEWER_OUTPUT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["reviewer_id", "model", "findings"],
    "additionalProperties": True,
    "properties": {
        "reviewer_id": {"type": "string", "minLength": 1},
        "model": {"type": "string", "minLength": 1},
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": [
                    "category",
                    "severity",
                    "connection_id",
                    "title",
                    "pin_pairs",
                    "evidence",
                    "recommendation",
                ],
                "properties": {
                    "id": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": [c.value for c in DefectCategory],
                    },
                    "severity": {
                        "type": "string",
                        "enum": [s.value for s in Severity],
                    },
                    "connection_id": {"type": "string", "minLength": 1},
                    "title": {"type": "string", "minLength": 1},
                    "pin_pairs": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string", "minLength": 1},
                    },
                    "evidence": {"type": "string", "minLength": 1},
                    "recommendation": {"type": "string", "minLength": 1},
                },
            },
        },
    },
}

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*\r?\n(.*?)\r?\n```\s*$", re.IGNORECASE | re.DOTALL
)


@dataclass(frozen=True)
class ReviewerOutput:
    """Validated output packet emitted by one independent semantic reviewer."""

    reviewer_id: str
    model: str
    findings: list[Finding] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "reviewer_id": self.reviewer_id,
            "model": self.model,
            "findings": [
                {
                    "id": f.id,
                    "category": f.category.value,
                    "severity": f.severity.value,
                    "connection_id": f.connection_id,
                    "title": f.title,
                    "pin_pairs": list(f.pin_pairs),
                    "evidence": f.evidence,
                    "recommendation": f.recommendation,
                }
                for f in self.findings
            ],
        }
        if self.summary:
            payload["summary"] = self.summary
        return payload


def extract_json_from_llm_text(text: str) -> dict[str, Any]:
    """Extract and parse a JSON object from raw LLM text (handles `<think>` and code fences)."""
    if not isinstance(text, str) or not text.strip():
        raise ReviewerSchemaError("模型输出为空，无法解析 JSON。")

    cleaned = _THINK_BLOCK_RE.sub("", text).strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        first_brace = cleaned.find("{")
        last_brace = cleaned.rfind("}")
        if first_brace == -1 or last_brace <= first_brace:
            raise ReviewerSchemaError("模型输出中未找到有效 JSON 对象。") from None
        snippet = cleaned[first_brace : last_brace + 1]
        try:
            parsed = json.loads(snippet)
        except json.JSONDecodeError as exc:
            raise ReviewerSchemaError(f"模型输出 JSON 解析失败: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ReviewerSchemaError("模型输出顶层必须是 JSON 对象。")
    return parsed


def _require_non_empty_str(
    mapping: dict[str, Any],
    key: str,
    context: str,
    *,
    fallback: str | None = None,
) -> str:
    raw = mapping.get(key)
    text = str(raw).strip() if raw is not None else ""
    if not text and fallback is not None:
        text = fallback.strip()
    if not text:
        raise ReviewerSchemaError(f"{context} 缺少必填非空字符串字段: {key}")
    return text


def validate_reviewer_output(
    data: Any,
    *,
    default_reviewer_id: str | None = None,
    default_model: str | None = None,
) -> ReviewerOutput:
    """Validate and coerce raw dict into a strongly typed `ReviewerOutput`."""
    if not isinstance(data, dict):
        raise ReviewerSchemaError("审委输出顶层必须为 JSON 对象。")

    reviewer_id = _require_non_empty_str(
        data, "reviewer_id", "审委输出", fallback=default_reviewer_id
    )
    model = _require_non_empty_str(
        data, "model", "审委输出", fallback=default_model
    )
    summary = str(data.get("summary") or "").strip()

    raw_findings = data.get("findings")
    if not isinstance(raw_findings, list):
        raise ReviewerSchemaError("审委输出缺少有效的 findings 数组字段。")

    findings: list[Finding] = []
    for idx, item in enumerate(raw_findings, start=1):
        ctx = f"findings[{idx - 1}]"
        if not isinstance(item, dict):
            raise ReviewerSchemaError(f"{ctx} 必须为 JSON 对象。")

        cat_raw = _require_non_empty_str(item, "category", ctx).lower()
        try:
            category = DefectCategory(cat_raw)
        except ValueError as exc:
            valid = ", ".join(c.value for c in DefectCategory)
            raise ReviewerSchemaError(
                f"{ctx}.category 非法值 {cat_raw!r}，允许值为: {valid}"
            ) from exc

        sev_raw = _require_non_empty_str(item, "severity", ctx).upper()
        try:
            severity = Severity(sev_raw)
        except ValueError as exc:
            valid = ", ".join(s.value for s in Severity)
            raise ReviewerSchemaError(
                f"{ctx}.severity 非法值 {sev_raw!r}，允许值为: {valid}"
            ) from exc

        connection_id = _require_non_empty_str(item, "connection_id", ctx)
        title = _require_non_empty_str(item, "title", ctx)
        evidence = _require_non_empty_str(item, "evidence", ctx)
        recommendation = _require_non_empty_str(item, "recommendation", ctx)

        raw_pairs = item.get("pin_pairs")
        if not isinstance(raw_pairs, list) or not raw_pairs:
            raise ReviewerSchemaError(f"{ctx}.pin_pairs 必须是非空字符串列表。")
        pin_pairs = [str(p).strip() for p in raw_pairs if str(p).strip()]
        if not pin_pairs:
            raise ReviewerSchemaError(f"{ctx}.pin_pairs 不能只包含空字符串。")

        finding_id = str(item.get("id") or "").strip()
        if not finding_id:
            finding_id = f"REV-{reviewer_id}-{idx:03d}"

        findings.append(
            Finding(
                id=finding_id,
                category=category,
                severity=severity,
                connection_id=connection_id,
                title=title,
                pin_pairs=pin_pairs,
                evidence=evidence,
                recommendation=recommendation,
                verdict=Verdict.REVIEW_NEEDED,
                sources=[reviewer_id],
            )
        )

    return ReviewerOutput(
        reviewer_id=reviewer_id,
        model=model,
        findings=findings,
        summary=summary,
    )


def load_reviewer_output(path: str | Path) -> ReviewerOutput:
    """Load and validate a `ReviewerOutput` JSON file from disk."""
    file_path = Path(path).resolve()
    if not file_path.is_file():
        raise FileNotFoundError(f"未找到审委报告文件: {file_path}")
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReviewerSchemaError(f"审委报告 JSON 解析失败 ({file_path}): {exc}") from exc
    return validate_reviewer_output(raw)


def save_reviewer_output(output: ReviewerOutput, path: str | Path) -> Path:
    """Write a validated `ReviewerOutput` to disk as formatted UTF-8 JSON."""
    out_path = Path(path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(output.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return out_path


__all__ = [
    "REVIEWER_OUTPUT_JSON_SCHEMA",
    "ReviewerOutput",
    "ReviewerSchemaError",
    "extract_json_from_llm_text",
    "load_reviewer_output",
    "save_reviewer_output",
    "validate_reviewer_output",
]
