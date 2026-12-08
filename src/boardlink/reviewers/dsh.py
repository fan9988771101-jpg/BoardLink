"""Automatic isolated blind review adapter (DSH CLI + OpenAI-compatible API)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from boardlink.reviewers.schema import (
    ReviewerOutput,
    ReviewerSchemaError,
    extract_json_from_llm_text,
    validate_reviewer_output,
)

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"
DEFAULT_REVIEWER_ID = "deepseek"


class BlindReviewError(RuntimeError):
    """Base error raised when an automatic blind review backend fails."""


class ReviewerNotConfiguredError(BlindReviewError):
    """Raised when neither DSH CLI nor an API key is configured locally."""


def load_env_file(path: Path) -> dict[str, str]:
    """Parse a simple `.env` file without mutating `os.environ`."""
    env_map: dict[str, str] = {}
    if not path.is_file():
        return env_map
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        env_map[key] = val
    return env_map


def resolve_runtime_env(env_file: str | Path | None = None) -> dict[str, str]:
    """Merge `.env` (if present) with `os.environ` (`os.environ` takes precedence)."""
    merged: dict[str, str] = {}
    if env_file is not None:
        merged.update(load_env_file(Path(env_file).resolve()))
    else:
        default_env = Path.cwd() / ".env"
        if default_env.is_file():
            merged.update(load_env_file(default_env))
    merged.update(os.environ)
    return merged


def _resolve_dsh_command_template(
    dsh_cmd: str | None,
    env: dict[str, str],
) -> tuple[str | None, str | None]:
    """Return `(command_template, source_desc)` for DSH CLI if available."""
    if dsh_cmd and dsh_cmd.strip():
        return dsh_cmd.strip(), "--dsh-cmd"
    for var in ("BOARDLINK_DSH_CMD", "DSH_CMD"):
        val = (env.get(var) or "").strip()
        if val:
            return val, f"env:{var}"
    dsh_bin = shutil.which("dsh")
    if dsh_bin:
        return f'"{dsh_bin}" run --non-interactive', "PATH:dsh"
    return None, None


def _resolve_api_key(env: dict[str, str], api_key_env: str) -> tuple[str | None, str | None]:
    primary = (env.get(api_key_env) or "").strip()
    if primary:
        return primary, api_key_env
    if api_key_env == "DEEPSEEK_API_KEY":
        for fallback in ("BOARDLINK_API_KEY", "OPENAI_API_KEY"):
            val = (env.get(fallback) or "").strip()
            if val:
                return val, fallback
    return None, None


def probe_blind_review_backends(
    env_file: str | Path | None = None,
    *,
    dsh_cmd: str | None = None,
    api_key_env: str = "DEEPSEEK_API_KEY",
) -> dict[str, Any]:
    """Safely probe local DSH CLI and API env status without exposing secret values."""
    env = resolve_runtime_env(env_file)
    dsh_tpl, dsh_src = _resolve_dsh_command_template(dsh_cmd, env)
    api_key, key_src = _resolve_api_key(env, api_key_env)
    base_url = (env.get("DEEPSEEK_BASE_URL") or env.get("OPENAI_BASE_URL") or DEFAULT_DEEPSEEK_BASE_URL).strip()
    model = (env.get("DEEPSEEK_MODEL") or env.get("BOARDLINK_REVIEW_MODEL") or DEFAULT_DEEPSEEK_MODEL).strip()

    recommended: str | None = None
    if dsh_tpl:
        recommended = "dsh"
    elif api_key:
        recommended = "api"

    return {
        "dsh_in_path": shutil.which("dsh"),
        "dsh_cmd_env_set": bool((env.get("BOARDLINK_DSH_CMD") or env.get("DSH_CMD") or "").strip()),
        "dsh_available": bool(dsh_tpl),
        "dsh_source": dsh_src,
        "deepseek_api_key_set": bool((env.get("DEEPSEEK_API_KEY") or "").strip()),
        "openai_api_key_set": bool((env.get("OPENAI_API_KEY") or "").strip()),
        "api_key_available": bool(api_key),
        "api_key_source": key_src,
        "deepseek_base_url": base_url,
        "deepseek_model": model,
        "recommended_backend": recommended,
    }


def _not_configured_guidance(api_key_env: str) -> str:
    return (
        "未检测到可用的盲审后端（既无可用 DSH CLI，也未配置 API Key）。\n"
        "请任选以下方式之一完成配置后再重试（严禁将密钥写入代码或提交至 Git）：\n"
        "  方式 A（DeepSeek / OpenAI 兼容 API）：\n"
        f"    1. 在环境变量或 .env 中设置 {api_key_env}=<your_key>（可选 DEEPSEEK_BASE_URL / DEEPSEEK_MODEL）\n"
        "    2. 运行: boardlink review --input blind_input.json --out review_deepseek.json --backend api\n"
        "  方式 B（本地 DSH CLI 子进程）：\n"
        "    1. 确保 `dsh` 在 PATH 中，或设置环境变量 BOARDLINK_DSH_CMD='dsh -p {prompt_file}'\n"
        "    2. 运行: boardlink review --input blind_input.json --out review_deepseek.json --backend dsh"
    )


def build_blind_review_prompts(
    blind_packet: dict[str, Any],
    *,
    reviewer_id: str,
    model: str,
) -> tuple[str, str]:
    """Construct isolated `(system_prompt, user_prompt)` strictly from `blind_packet`."""
    system_prompt = (
        "You are an independent hardware interconnect blind reviewer for BoardLink. "
        "Analyze ONLY the provided physical pin mappings and extracted local subcircuit contexts. "
        "Do NOT invent components, resistors, or voltages not present in the packet. "
        "Return ONLY one valid JSON object conforming strictly to the `output_schema` in the packet, "
        f'with `"reviewer_id": "{reviewer_id}"` and `"model": "{model}"`.'
    )
    user_prompt = (
        "请严格按照以下隔离盲审包（`blind_input.json`）中的数据执行跨板电气与拓扑审查，"
        "并仅输出符合 `output_schema` 的 JSON 结果：\n\n"
        + json.dumps(blind_packet, ensure_ascii=False, indent=2)
    )
    return system_prompt, user_prompt


def run_dsh_cli_review(
    blind_packet: dict[str, Any],
    *,
    input_path: Path | None = None,
    reviewer_id: str = DEFAULT_REVIEWER_ID,
    model: str | None = None,
    dsh_cmd: str | None = None,
    env_file: str | Path | None = None,
    timeout_sec: int = 180,
) -> ReviewerOutput:
    """Invoke a local non-interactive DSH CLI command and parse `ReviewerOutput`."""
    env = resolve_runtime_env(env_file)
    tpl, _src = _resolve_dsh_command_template(dsh_cmd, env)
    if not tpl:
        raise ReviewerNotConfiguredError(_not_configured_guidance("DEEPSEEK_API_KEY"))

    eff_model = (
        model
        or env.get("DEEPSEEK_MODEL")
        or env.get("BOARDLINK_REVIEW_MODEL")
        or DEFAULT_DEEPSEEK_MODEL
    ).strip()
    sys_prompt, usr_prompt = build_blind_review_prompts(
        blind_packet, reviewer_id=reviewer_id, model=eff_model
    )
    combined_prompt = f"{sys_prompt}\n\n{usr_prompt}"

    with tempfile.TemporaryDirectory(prefix="boardlink_dsh_") as tmp:
        tmp_dir = Path(tmp)
        prompt_file = tmp_dir / "prompt.txt"
        prompt_file.write_text(combined_prompt, encoding="utf-8")

        if input_path is not None:
            resolved_input = Path(input_path).resolve()
        else:
            resolved_input = tmp_dir / "blind_input.json"
            resolved_input.write_text(
                json.dumps(blind_packet, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        output_file = tmp_dir / "review_output.json"

        uses_prompt_file = "{prompt_file}" in tpl
        uses_output_file = "{output_file}" in tpl

        try:
            rendered = tpl.format(
                prompt_file=str(prompt_file),
                input_file=str(resolved_input),
                output_file=str(output_file),
                model=eff_model,
            )
        except KeyError as exc:
            raise BlindReviewError(
                f"DSH 命令模板包含未知占位符 {exc}；仅支持 {{prompt_file}}、{{input_file}}、{{output_file}}、{{model}}。"
            ) from exc

        cmd_args = shlex.split(rendered, posix=(os.name != "nt"))
        if not cmd_args:
            raise BlindReviewError("DSH 命令模板为空。")
        # Strip wrapping quotes on Windows if shlex preserved them
        cmd_args = [
            arg[1:-1] if len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in ('"', "'") else arg
            for arg in cmd_args
        ]

        try:
            proc = subprocess.run(
                cmd_args,
                check=False,
                input=None if uses_prompt_file else combined_prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=timeout_sec,
            )
        except FileNotFoundError as exc:
            raise ReviewerNotConfiguredError(
                f"未找到 DSH 可执行命令 ({cmd_args[0]!r}): {exc}\n"
                + _not_configured_guidance("DEEPSEEK_API_KEY")
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise BlindReviewError(f"DSH CLI 执行超时（>{timeout_sec}s）") from exc

        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "").strip()
            raise BlindReviewError(
                f"DSH CLI 返回非零退出码 {proc.returncode}: {err_msg[:500]}"
            )

        if uses_output_file and output_file.is_file():
            raw_text = output_file.read_text(encoding="utf-8")
        else:
            raw_text = proc.stdout or ""

    parsed = extract_json_from_llm_text(raw_text)
    return validate_reviewer_output(
        parsed, default_reviewer_id=reviewer_id, default_model=eff_model
    )


def run_openai_compat_review(
    blind_packet: dict[str, Any],
    *,
    reviewer_id: str = DEFAULT_REVIEWER_ID,
    model: str | None = None,
    base_url: str | None = None,
    api_key_env: str = "DEEPSEEK_API_KEY",
    env_file: str | Path | None = None,
    timeout_sec: int = 180,
) -> ReviewerOutput:
    """Call an OpenAI-compatible `/chat/completions` endpoint using stdlib `urllib`."""
    env = resolve_runtime_env(env_file)
    api_key, _key_src = _resolve_api_key(env, api_key_env)
    if not api_key:
        raise ReviewerNotConfiguredError(_not_configured_guidance(api_key_env))

    eff_base_url = (
        base_url
        or env.get("DEEPSEEK_BASE_URL")
        or env.get("OPENAI_BASE_URL")
        or DEFAULT_DEEPSEEK_BASE_URL
    ).strip().rstrip("/")
    eff_model = (
        model
        or env.get("DEEPSEEK_MODEL")
        or env.get("BOARDLINK_REVIEW_MODEL")
        or DEFAULT_DEEPSEEK_MODEL
    ).strip()

    sys_prompt, usr_prompt = build_blind_review_prompts(
        blind_packet, reviewer_id=reviewer_id, model=eff_model
    )

    body: dict[str, Any] = {
        "model": eff_model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": usr_prompt},
        ],
    }
    lower_model = eff_model.lower()
    if "reasoner" not in lower_model and "-r1" not in lower_model:
        body["temperature"] = 0.0
        body["response_format"] = {"type": "json_object"}

    endpoint = f"{eff_base_url}/chat/completions"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            resp_raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except OSError:
            pass
        raise BlindReviewError(
            f"盲审 API 请求失败 (HTTP {exc.code} at {endpoint}): {err_body}"
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BlindReviewError(f"盲审 API 网络错误 ({endpoint}): {exc}") from exc

    try:
        resp_json = json.loads(resp_raw)
        choices = resp_json.get("choices") or []
        content = choices[0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ReviewerSchemaError(f"API 响应结构不符合 OpenAI Chat Completions 格式: {exc}") from exc

    parsed = extract_json_from_llm_text(content)
    return validate_reviewer_output(
        parsed, default_reviewer_id=reviewer_id, default_model=eff_model
    )


def run_blind_review(
    blind_packet: dict[str, Any],
    *,
    input_path: Path | None = None,
    backend: str = "auto",
    reviewer_id: str = DEFAULT_REVIEWER_ID,
    model: str | None = None,
    base_url: str | None = None,
    api_key_env: str = "DEEPSEEK_API_KEY",
    dsh_cmd: str | None = None,
    env_file: str | Path | None = None,
    timeout_sec: int = 180,
) -> tuple[ReviewerOutput, str]:
    """Execute blind review via `dsh`, `api`, or `auto` (`dsh` preferred, fallback to `api`)."""
    mode = backend.strip().lower()
    if mode not in ("auto", "dsh", "api"):
        raise ValueError(f"不支持的盲审后端 {backend!r}，可选: auto | dsh | api")

    if mode == "dsh":
        out = run_dsh_cli_review(
            blind_packet,
            input_path=input_path,
            reviewer_id=reviewer_id,
            model=model,
            dsh_cmd=dsh_cmd,
            env_file=env_file,
            timeout_sec=timeout_sec,
        )
        return out, "dsh"

    if mode == "api":
        out = run_openai_compat_review(
            blind_packet,
            reviewer_id=reviewer_id,
            model=model,
            base_url=base_url,
            api_key_env=api_key_env,
            env_file=env_file,
            timeout_sec=timeout_sec,
        )
        return out, "api"

    probe = probe_blind_review_backends(
        env_file, dsh_cmd=dsh_cmd, api_key_env=api_key_env
    )
    if probe["dsh_available"]:
        out = run_dsh_cli_review(
            blind_packet,
            input_path=input_path,
            reviewer_id=reviewer_id,
            model=model,
            dsh_cmd=dsh_cmd,
            env_file=env_file,
            timeout_sec=timeout_sec,
        )
        return out, "dsh"
    if probe["api_key_available"]:
        out = run_openai_compat_review(
            blind_packet,
            reviewer_id=reviewer_id,
            model=model,
            base_url=base_url,
            api_key_env=api_key_env,
            env_file=env_file,
            timeout_sec=timeout_sec,
        )
        return out, "api"

    raise ReviewerNotConfiguredError(_not_configured_guidance(api_key_env))


__all__ = [
    "DEFAULT_DEEPSEEK_BASE_URL",
    "DEFAULT_DEEPSEEK_MODEL",
    "DEFAULT_REVIEWER_ID",
    "BlindReviewError",
    "ReviewerNotConfiguredError",
    "build_blind_review_prompts",
    "load_env_file",
    "probe_blind_review_backends",
    "resolve_runtime_env",
    "run_blind_review",
    "run_dsh_cli_review",
    "run_openai_compat_review",
]
