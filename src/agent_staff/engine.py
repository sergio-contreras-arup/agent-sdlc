"""ClaudeRunner — executes `claude -p` via subprocess."""

from __future__ import annotations

import json
import subprocess
import time
from typing import Callable, Iterator

from agent_staff.models import AgentDef, SkillDef, StepConfig, StepResult


class ClaudeRunner:
    """Wraps the Claude Code CLI in headless (``-p``) mode."""

    def __init__(self, claude_bin: str = "claude") -> None:
        self.claude_bin = claude_bin

    def build_args(self, config: StepConfig, session_id: str | None = None) -> list[str]:
        """Translate a *StepConfig* into a ``claude`` argument list."""
        args: list[str] = [self.claude_bin, "-p"]

        if config.output_format:
            args += ["--output-format", config.output_format]
        if config.model:
            args += ["--model", config.model]
        if config.system_prompt:
            args += ["--system-prompt", config.system_prompt]
        if config.append_system_prompt:
            args += ["--append-system-prompt", config.append_system_prompt]
        if config.max_turns is not None:
            args += ["--max-turns", str(config.max_turns)]
        if config.permission_mode:
            args += ["--permission-mode", config.permission_mode]
        if config.mcp_config:
            args += ["--mcp-config", config.mcp_config]
        if config.allowed_tools:
            args += ["--allowedTools", ",".join(config.allowed_tools)]
        if config.disallowed_tools:
            args += ["--disallowedTools", ",".join(config.disallowed_tools)]
        if config.dangerously_skip_permissions:
            args.append("--dangerously-skip-permissions")
        if config.verbose:
            args.append("--verbose")

        # Session handling
        if config.resume_session_id:
            args += ["--resume", config.resume_session_id]
        elif session_id and config.continue_session:
            args += ["--resume", session_id]

        # Prompt goes last
        args.append(config.prompt)
        return args

    def build_skill_prompt(
        self,
        skill_name: str,
        skill_args: str | None = None,
        skill_def: SkillDef | None = None,
        user_prompt: str | None = None,
    ) -> str:
        """Build a prompt that invokes a Claude Code skill (slash command).

        If *skill_def* is provided (a workflow-level custom skill), the skill's
        prompt is used as context and the user prompt is appended.
        Otherwise, the skill is invoked as a built-in slash command.
        """
        if skill_def:
            parts = []
            if skill_def.prompt:
                parts.append(skill_def.prompt)
            if user_prompt:
                parts.append(user_prompt)
            return "\n\n".join(parts)

        # Built-in Claude Code skill invocation via slash command
        cmd = f"/{skill_name}"
        if skill_args:
            cmd += f" {skill_args}"
        if user_prompt:
            cmd += f"\n\n{user_prompt}"
        return cmd

    def build_agent_prompt(
        self,
        agent_type: str,
        agent_def: AgentDef | None = None,
        user_prompt: str | None = None,
    ) -> str:
        """Build a prompt that instructs Claude to use the Agent tool.

        The prompt wraps the user's task in agent-specific instructions
        so Claude Code delegates work to the appropriate subagent type.
        """
        effective_type = agent_type
        base_prompt = ""

        if agent_def:
            effective_type = agent_def.agent_type or agent_type
            base_prompt = agent_def.prompt or ""

        task = "\n\n".join(filter(None, [base_prompt, user_prompt or ""]))

        return (
            f"Use the Agent tool to perform the following task. "
            f'Use subagent_type="{effective_type}".\n\n'
            f"Task:\n{task}"
        )

    def run(self, config: StepConfig, session_id: str | None = None) -> StepResult:
        """Run ``claude -p`` synchronously and return parsed result."""
        args = self.build_args(config, session_id)
        cwd = config.cwd or None

        start = time.monotonic()
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            cwd=cwd,
        )
        duration_ms = (time.monotonic() - start) * 1000

        return self._parse_output(proc, duration_ms)

    def stream(self, config: StepConfig, session_id: str | None = None) -> Iterator[dict]:
        """Run ``claude -p`` with streaming, yielding parsed JSON lines."""
        stream_config = config.model_copy(update={
            "output_format": "stream-json",
            "verbose": True,
        })
        args = self.build_args(stream_config, session_id)
        cwd = config.cwd or None

        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
        )

        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                yield {"type": "raw", "content": line}

        proc.wait()

    def run_streaming(
        self,
        config: StepConfig,
        session_id: str | None = None,
        on_event: Callable[[dict], None] | None = None,
    ) -> StepResult:
        """Run ``claude -p`` with streaming, calling *on_event* for each JSON
        line, and return the final parsed :class:`StepResult`.

        Events from ``stream-json`` typically include:

        - ``{"type": "assistant", "message": {...}}`` — assistant turn with text/tool_use
        - ``{"type": "tool_use", ...}`` / ``{"type": "tool_result", ...}``
        - ``{"type": "result", "result": "...", "session_id": "...", ...}`` — final
        """
        stream_config = config.model_copy(update={
            "output_format": "stream-json",
            "verbose": True,
        })
        args = self.build_args(stream_config, session_id)
        cwd = config.cwd or None

        start = time.monotonic()

        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
        )

        final_event: dict | None = None

        assert proc.stdout is not None
        for raw_line in proc.stdout:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                event = json.loads(raw_line)
            except json.JSONDecodeError:
                event = {"type": "raw", "content": raw_line}

            if on_event:
                on_event(event)

            # The last "result" event carries the final data
            if isinstance(event, dict) and event.get("type") == "result":
                final_event = event

        proc.wait()
        duration_ms = (time.monotonic() - start) * 1000

        if final_event:
            return StepResult(
                success=not final_event.get("is_error", False),
                result=final_event.get("result", ""),
                session_id=final_event.get("session_id", ""),
                cost_usd=final_event.get("cost_usd"),
                duration_ms=final_event.get("duration_ms", duration_ms),
                num_turns=final_event.get("num_turns"),
                is_error=final_event.get("is_error", False),
                raw=final_event,
            )

        # Fallback: no result event received
        stderr = proc.stderr.read() if proc.stderr else ""
        return StepResult(
            success=proc.returncode == 0,
            result=stderr.strip() if stderr else "",
            is_error=proc.returncode != 0,
            duration_ms=duration_ms,
            raw={"returncode": proc.returncode, "stderr": stderr},
        )

    def dry_run(self, config: StepConfig, session_id: str | None = None) -> str:
        """Return the command that *would* be executed, without running it."""
        args = self.build_args(config, session_id)
        return " ".join(_shell_quote(a) for a in args)

    def _parse_output(self, proc: subprocess.CompletedProcess[str], duration_ms: float) -> StepResult:
        """Parse Claude's JSON output into a StepResult."""
        raw_text = proc.stdout.strip()

        if proc.returncode != 0 and not raw_text:
            return StepResult(
                success=False,
                result=proc.stderr.strip(),
                is_error=True,
                duration_ms=duration_ms,
                raw={"returncode": proc.returncode, "stderr": proc.stderr},
            )

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            return StepResult(
                success=proc.returncode == 0,
                result=raw_text,
                duration_ms=duration_ms,
                raw={"raw_text": raw_text, "returncode": proc.returncode},
            )

        return StepResult(
            success=not data.get("is_error", False),
            result=data.get("result", ""),
            session_id=data.get("session_id", ""),
            cost_usd=data.get("cost_usd"),
            duration_ms=data.get("duration_ms", duration_ms),
            num_turns=data.get("num_turns"),
            is_error=data.get("is_error", False),
            raw=data,
        )


def _shell_quote(s: str) -> str:
    """Minimal shell quoting for dry-run display."""
    if " " in s or "'" in s or '"' in s or "{" in s:
        return f'"{s}"'
    return s
