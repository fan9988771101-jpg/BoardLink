"""Subprocess bridge to the local JLCEDA Pro / EasyEDA Pro CLI (`lceda-pro` / `easyeda-pro`).

Enforces Windows CLI safety invariants verified in M1 (`docs/CLI_CAPABILITIES.md`):
- Always invoke via `subprocess.run(..., capture_output=True, text=True, encoding="utf-8")`.
- Normalize all project, script, and source paths to forward slashes (`/`).
- Track CLI-opened sessions (`origin: "cli"`) and only close/destroy those sessions.
- Validate modified `.esch2` streams with `format validate`, checking both top-level `ok`
  and nested `value.ok`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any


class EdaCliError(RuntimeError):
    """Raised when an `lceda-pro` / `easyeda-pro` CLI invocation fails or violates safety gates."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        command: Sequence[str] = (),
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.command = list(command)
        self.stdout = stdout
        self.stderr = stderr


def to_posix_path(path: str | Path) -> str:
    """Resolve `path` and convert backslashes to forward slashes for JLCEDA CLI / JS APIs."""
    return Path(path).resolve().as_posix()


def find_eda_cli(executable: str | None = None) -> str:
    """Locate the `lceda-pro` or `easyeda-pro` CLI executable."""
    if executable:
        candidate = Path(executable)
        if candidate.is_file():
            return to_posix_path(candidate)
        resolved = shutil.which(executable)
        if resolved:
            return Path(resolved).as_posix()
        raise FileNotFoundError(f"指定的 EDA CLI 可执行文件不存在或不可执行: {executable}")

    for name in ("lceda-pro", "easyeda-pro"):
        resolved = shutil.which(name)
        if resolved:
            return Path(resolved).as_posix()

    raise FileNotFoundError(
        "未在 PATH 中检测到 `lceda-pro` 或 `easyeda-pro`，请先安装嘉立创 EDA 专业版 v4.1.70+ 并配置 PATH，或通过 --cli-exe 指定路径。"
    )


def _resolve_eprj3_manifest(project_path: str | Path) -> Path:
    """Resolve a project directory or `.eprj3` file to the `.eprj3` manifest path."""
    p = Path(project_path).resolve()
    if p.is_file() and p.suffix.lower() in (".eprj3", ".eprj2", ".eprj", ".elib"):
        return p
    if p.is_dir():
        manifests = sorted(p.glob("*.eprj3"))
        if manifests:
            return manifests[0]
        raise FileNotFoundError(f"工程目录中未找到 .eprj3 清单文件: {p}")
    raise FileNotFoundError(f"无效的工程路径（需为 .eprj3 文件或工程目录）: {p}")


def _parse_json_envelope(stdout: str, stderr: str, command: list[str]) -> dict[str, Any]:
    text = stdout.strip()
    if not text:
        raise EdaCliError(
            f"EDA CLI 未返回 JSON 输出: {' '.join(command)}",
            code="EMPTY_OUTPUT",
            command=command,
            stdout=stdout,
            stderr=stderr,
        )
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # Some builds may emit diagnostic lines before the final JSON line; scan lines in reverse.
        parsed = None
        for line in reversed(text.splitlines()):
            candidate = line.strip()
            if not candidate.startswith("{"):
                continue
            try:
                parsed = json.loads(candidate)
                break
            except json.JSONDecodeError:
                continue
        if parsed is None:
            raise EdaCliError(
                f"EDA CLI 输出不是合法 JSON: {text[:300]}",
                code="INVALID_JSON",
                command=command,
                stdout=stdout,
                stderr=stderr,
            )

    if not isinstance(parsed, dict):
        raise EdaCliError(
            "EDA CLI 返回的 JSON 顶层不是对象。",
            code="INVALID_JSON_SHAPE",
            command=command,
            stdout=stdout,
            stderr=stderr,
        )
    return parsed


class EdaCliBridge:
    """Safe wrapper around the JLCEDA Pro / EasyEDA Pro CLI."""

    def __init__(
        self,
        executable: str | None = None,
        *,
        default_timeout_sec: int = 120,
    ) -> None:
        self.executable = find_eda_cli(executable)
        self.default_timeout_sec = default_timeout_sec
        self._owned_sessions: set[str] = set()

    @property
    def owned_sessions(self) -> frozenset[str]:
        return frozenset(self._owned_sessions)

    def run_json(
        self,
        args: Sequence[str],
        *,
        timeout_sec: int | None = None,
        allow_error_envelope: bool = False,
    ) -> dict[str, Any]:
        """Execute a CLI subcommand via `subprocess.run` and parse its JSON response envelope."""
        cmd = [self.executable, *[str(a) for a in args]]
        effective_timeout = timeout_sec if timeout_sec is not None else self.default_timeout_sec
        try:
            proc = subprocess.run(
                cmd,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=effective_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise EdaCliError(
                f"EDA CLI 执行超时（{effective_timeout}s）: {' '.join(cmd)}",
                code="CLI_TIMEOUT",
                command=cmd,
                stdout=str(exc.stdout or ""),
                stderr=str(exc.stderr or ""),
            ) from exc
        except OSError as exc:
            raise EdaCliError(
                f"无法启动 EDA CLI ({self.executable}): {exc}",
                code="SPAWN_FAILED",
                command=cmd,
            ) from exc

        envelope = _parse_json_envelope(proc.stdout, proc.stderr, cmd)
        if not allow_error_envelope and envelope.get("ok") is not True:
            err = envelope.get("error") or {}
            err_code = str(err.get("code") or f"EXIT_{proc.returncode}")
            err_msg = str(err.get("message") or proc.stderr or "EDA CLI returned ok=false")
            raise EdaCliError(
                f"EDA CLI 命令失败 [{err_code}]: {err_msg}",
                code=err_code,
                command=cmd,
                stdout=proc.stdout,
                stderr=proc.stderr,
            )
        if not allow_error_envelope and proc.returncode != 0:
            raise EdaCliError(
                f"EDA CLI 退出码非零 ({proc.returncode}): {proc.stderr or proc.stdout}",
                code=f"EXIT_{proc.returncode}",
                command=cmd,
                stdout=proc.stdout,
                stderr=proc.stderr,
            )
        return envelope

    def doctor(self) -> dict[str, Any]:
        """Probe the local editor bridge and version match status."""
        env = self.run_json(["doctor"])
        return dict(env.get("value") or {})

    def mode_query(self) -> dict[str, Any]:
        """Query the current editor run mode (`ONLINE` / `HALF_OFFLINE` / `OFFLINE`)."""
        env = self.run_json(["mode", "query"])
        return dict(env.get("value") or {})

    def list_sessions(self) -> list[dict[str, Any]]:
        """List all active/known editor sessions."""
        env = self.run_json(["session", "list"])
        val = env.get("value")
        return list(val) if isinstance(val, list) else []

    def invoke_code(
        self,
        session_id: str,
        code: str,
        *,
        args: dict[str, Any] | None = None,
        timeout_ms: int = 15000,
    ) -> dict[str, Any]:
        """Execute a short async JS snippet inside `session_id` via `invoke --code`."""
        cli_args: list[str] = [
            "invoke",
            "--session",
            str(session_id),
            "--code",
            code,
            "--timeout",
            str(int(timeout_ms)),
        ]
        if args is not None:
            cli_args.extend(["--args", json.dumps(args, ensure_ascii=False)])
        timeout_sec = max(15, int(timeout_ms / 1000) + 10)
        return self.run_json(cli_args, timeout_sec=timeout_sec)

    def find_active_project_session(
        self,
        project_path: str | Path,
        *,
        prefer_origin: str = "user",
    ) -> dict[str, Any] | None:
        """Locate an alive editor session currently hosting `project_path`, if any."""
        manifest = _resolve_eprj3_manifest(project_path)
        project_root = manifest.parent
        manifest_norm = manifest.resolve().as_posix().rstrip("/").lower()
        root_norm = project_root.resolve().as_posix().rstrip("/").lower()

        target_hashes = {
            hashlib.sha256(str(project_root.resolve()).encode("utf-8")).hexdigest(),
            hashlib.sha256(project_root.resolve().as_posix().encode("utf-8")).hexdigest(),
            hashlib.sha256(str(manifest.resolve()).encode("utf-8")).hexdigest(),
            hashlib.sha256(manifest.resolve().as_posix().encode("utf-8")).hexdigest(),
        }

        try:
            sessions = self.list_sessions()
        except EdaCliError:
            return None

        alive = [s for s in sessions if str(s.get("status") or "").lower() == "alive"]
        if not alive:
            return None

        # Sort so preferred origin (default "user") is inspected first
        alive.sort(key=lambda s: (0 if s.get("origin") == prefer_origin else 1))

        # Pass 1: direct path match from `session list`
        for sess in alive:
            raw_path = sess.get("path")
            if not raw_path:
                continue
            try:
                p_norm = Path(str(raw_path)).resolve().as_posix().rstrip("/").lower()
            except OSError:
                p_norm = str(raw_path).replace("\\", "/").rstrip("/").lower()
            if p_norm in (manifest_norm, root_norm):
                return dict(sess)

        # Pass 2: query alive user sessions (which often report `path: null`) via `getCurrentProjectInfo`
        probe_js = (
            "const info = await eda.dmt_Project.getCurrentProjectInfo();"
            "return info ? { uuid: info.uuid || null, friendlyName: info.friendlyName || null, "
            "name: info.name || null, teamUuid: info.teamUuid || null } : null;"
        )
        for sess in alive:
            if sess.get("path"):
                continue
            sid = str(sess.get("sessionId") or "").strip()
            if not sid:
                continue
            try:
                env = self.invoke_code(sid, probe_js, timeout_ms=10000)
            except EdaCliError:
                continue
            info = env.get("value")
            if not isinstance(info, dict):
                continue
            proj_uuid = str(info.get("uuid") or "").strip().lower()
            team_uuid = str(info.get("teamUuid") or "").strip()
            name = str(info.get("name") or "").strip().lstrip("/")
            matched = proj_uuid in target_hashes
            if not matched and team_uuid and name:
                try:
                    joined = (Path(team_uuid) / name).resolve().as_posix().rstrip("/").lower()
                    matched = joined == root_norm
                except OSError:
                    matched = False
            if matched:
                enriched = dict(sess)
                enriched["project_info"] = info
                return enriched

        return None

    def open_project(
        self,
        eprj3_path: str | Path,
        *,
        headless: bool = True,
        timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        """Open a `.eprj3` project in a CLI session and record ownership for safe cleanup."""
        manifest = _resolve_eprj3_manifest(eprj3_path)
        posix_manifest = to_posix_path(manifest)
        env = self.run_json(
            [
                "open",
                "--path",
                posix_manifest,
                "--headless",
                "true" if headless else "false",
            ],
            timeout_sec=timeout_sec,
        )
        value = dict(env.get("value") or {})
        session_id = str(value.get("sessionId") or "").strip()
        if not session_id:
            raise EdaCliError(
                "EDA CLI `open` 未返回 sessionId。",
                code="MISSING_SESSION_ID",
                command=[self.executable, "open", "--path", posix_manifest],
                stdout=json.dumps(env, ensure_ascii=False),
            )
        self._owned_sessions.add(session_id)
        return value

    def invoke_code_file(
        self,
        session_id: str,
        code_file: str | Path,
        *,
        args: dict[str, Any] | None = None,
        timeout_ms: int = 60000,
    ) -> dict[str, Any]:
        """Execute an async JS file inside `session_id` via `invoke --code-file`."""
        js_path = Path(code_file).resolve()
        if not js_path.is_file():
            raise FileNotFoundError(f"未找到 invoke 脚本文件: {js_path}")

        cli_args: list[str] = [
            "invoke",
            "--session",
            str(session_id),
            "--code-file",
            to_posix_path(js_path),
            "--timeout",
            str(int(timeout_ms)),
        ]
        if args is not None:
            cli_args.extend(["--args", json.dumps(args, ensure_ascii=False)])

        timeout_sec = max(self.default_timeout_sec, int(timeout_ms / 1000) + 30)
        return self.run_json(cli_args, timeout_sec=timeout_sec)

    def close_session(
        self,
        session_id: str,
        *,
        destroy: bool = True,
        verify_cli_origin: bool = True,
    ) -> dict[str, Any]:
        """Safely close a CLI-created session (`origin: "cli"`). Never closes user sessions."""
        sid = str(session_id).strip()
        if not sid:
            raise ValueError("session_id 不能为空。")

        if sid not in self._owned_sessions and verify_cli_origin:
            sessions = self.list_sessions()
            matched = [s for s in sessions if str(s.get("sessionId") or "") == sid]
            if not matched:
                raise EdaCliError(
                    f"拒绝关闭未登记且未在会话列表中找到的会话: {sid}",
                    code="UNKNOWN_SESSION",
                )
            origin = str(matched[0].get("origin") or "")
            if origin != "cli":
                raise EdaCliError(
                    f"安全门禁拦截：禁止关闭用户桌面会话 {sid} (origin={origin!r})。",
                    code="PROTECTED_USER_SESSION",
                )

        cmd_args = ["session", "close", "--session", sid]
        if destroy:
            cmd_args.append("--destroy")
        env = self.run_json(cmd_args)
        self._owned_sessions.discard(sid)
        return env

    def validate_format(
        self,
        file_path: str | Path,
        *,
        lenient: bool = False,
        max_problems: int = 50,
    ) -> dict[str, Any]:
        """Run `format validate --file <esch2>` and inspect both outer and inner `ok` flags."""
        posix_file = to_posix_path(file_path)
        args = [
            "format",
            "validate",
            "--file",
            posix_file,
            "--max-problems",
            str(int(max_problems)),
        ]
        if lenient:
            args.extend(["--lenient", "true"])

        env = self.run_json(args, allow_error_envelope=True)
        cli_ok = env.get("ok") is True
        value = env.get("value")
        val_dict = value if isinstance(value, dict) else {}
        inner_ok = val_dict.get("ok") is True
        return {
            "file": posix_file,
            "cli_ok": cli_ok,
            "ok": bool(cli_ok and inner_ok),
            "summary": val_dict.get("summary") or {},
            "problems": val_dict.get("problems") or [],
            "error": env.get("error") if not cli_ok else None,
        }


__all__ = [
    "EdaCliBridge",
    "EdaCliError",
    "find_eda_cli",
    "to_posix_path",
]
