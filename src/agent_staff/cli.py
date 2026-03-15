"""Click CLI for agent-staff — rich console output with live streaming."""

from __future__ import annotations

import json
import sys
import time

import click
from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.rule import Rule
from rich.padding import Padding
from rich.spinner import Spinner

from agent_staff.engine import ClaudeRunner
from agent_staff.models import StepConfig, StepDef, StepResult, StepType
from agent_staff.workflow import WorkflowExecutor, load_workflow

console = Console()

# ── Styling constants ────────────────────────────────────────────────────────

_TYPE_STYLES = {
    "prompt": ("bold white on blue", "PROMPT"),
    "skill": ("bold white on magenta", "SKILL"),
    "agent": ("bold white on green", "AGENT"),
}

_STATUS_OK = "[bold green]OK[/bold green]"
_STATUS_FAIL = "[bold red]FAIL[/bold red]"
_STATUS_SKIP = "[bold yellow]SKIP[/bold yellow]"
_STATUS_DRY = "[bold cyan]DRY[/bold cyan]"

_TOOL_ICONS = {
    "Read": "\U0001f4c4",
    "Write": "\u270f\ufe0f ",
    "Edit": "\u270f\ufe0f ",
    "Bash": "\U0001f4bb",
    "Glob": "\U0001f50d",
    "Grep": "\U0001f50d",
    "Agent": "\U0001f916",
    "Skill": "\u26a1",
}


# ── Helpers ──────────────────────────────────────────────────────────────────


def _type_badge(step: StepDef) -> Text:
    style, label = _TYPE_STYLES.get(step.type.value, ("bold white on blue", "PROMPT"))
    return Text(f" {label} ", style=style)


def _detail_label(step: StepDef) -> str:
    if step.type == StepType.agent:
        ref = step.agent or step.agent_type or "general-purpose"
        agent_type = step.agent_type or ""
        if step.agent and agent_type:
            return f"{step.agent} ({agent_type})"
        return ref
    if step.type == StepType.skill:
        parts = [step.skill or ""]
        if step.skill_args:
            parts.append(step.skill_args)
        return " ".join(parts)
    return ""


def _format_duration(ms: float | None) -> str:
    if ms is None:
        return "-"
    secs = ms / 1000.0
    if secs < 60:
        return f"{secs:.1f}s"
    mins = int(secs // 60)
    remainder = secs % 60
    return f"{mins}m{remainder:.0f}s"


def _format_cost(cost: float | None) -> str:
    if cost is None:
        return "-"
    return f"${cost:.4f}"


def _summarize_result(text: str, max_lines: int = 6, max_width: int = 90) -> str:
    if not text:
        return "[dim]sin resultado[/dim]"
    lines = text.strip().splitlines()
    truncated = False
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True
    output = []
    for line in lines:
        escaped = escape(line)
        if len(escaped) > max_width:
            escaped = escaped[: max_width - 1] + "\u2026"
        output.append(escaped)
    if truncated:
        output.append("[dim]\u2026 (truncado)[/dim]")
    return "\n".join(output)


def _step_header(step: StepDef, idx: int, total: int) -> Text:
    header = Text()
    header.append(f" STEP {idx + 1}/{total} ", style="bold")
    header.append(" ")
    header.append_text(_type_badge(step))
    header.append(f"  {step.name}", style="bold cyan")
    detail = _detail_label(step)
    if detail:
        header.append(f"  {detail}", style="dim")
    if step.model:
        header.append(f"  model={step.model}", style="dim italic")
    return header


def _workflow_header_panel(workflow, variables: dict[str, str], dry_run: bool):
    lines: list[str] = []
    if workflow.description:
        lines.append(f"[italic]{escape(workflow.description)}[/italic]")
        lines.append("")

    merged_vars = dict(workflow.variables)
    merged_vars.update(variables)
    if merged_vars:
        var_parts = [f"[cyan]{k}[/cyan]={escape(v)}" for k, v in merged_vars.items()]
        lines.append(f"[bold]Variables:[/bold]  {', '.join(var_parts)}")

    defaults_info: list[str] = []
    if workflow.defaults.get("model"):
        defaults_info.append(f"model=[cyan]{workflow.defaults['model']}[/cyan]")
    if workflow.defaults.get("dangerously_skip_permissions"):
        defaults_info.append("skip-permissions=[yellow]on[/yellow]")
    if defaults_info:
        lines.append(f"[bold]Defaults:[/bold]   {', '.join(defaults_info)}")

    counts: list[str] = [f"[bold]{len(workflow.steps)}[/bold] steps"]
    if workflow.skills:
        counts.append(f"[bold]{len(workflow.skills)}[/bold] skills")
    if workflow.agents:
        counts.append(f"[bold]{len(workflow.agents)}[/bold] agents")
    sep = " \u2022 "
    lines.append(f"[bold]Pipeline:[/bold]   {sep.join(counts)}")

    if workflow.defaults.get("cwd"):
        lines.append(f"[bold]Directory:[/bold]  [cyan]{escape(workflow.defaults['cwd'])}[/cyan]")

    mode = "[bold red]DRY RUN[/bold red]" if dry_run else "[bold green]LIVE[/bold green]"
    title = f"[bold]agent-sdlc[/bold]  {escape(workflow.name)}  {mode}"

    return Panel(
        "\n".join(lines),
        title=title,
        border_style="bright_blue",
        padding=(1, 2),
    )


def _result_panel(result: StepResult, step: StepDef, dry_run: bool) -> Panel:
    if dry_run:
        content = f"[dim]$ {escape(result.result)}[/dim]"
        border = "cyan"
    elif result.success:
        content = _summarize_result(result.result)
        border = "green"
    else:
        content = f"[red]{_summarize_result(result.result)}[/red]"
        border = "red"

    metrics: list[str] = []
    if result.duration_ms is not None:
        metrics.append(f"[bold]{_format_duration(result.duration_ms)}[/bold]")
    if result.cost_usd is not None:
        metrics.append(f"[green]{_format_cost(result.cost_usd)}[/green]")
    if result.num_turns is not None:
        metrics.append(f"{result.num_turns} turns")
    if result.session_id:
        sid = result.session_id[:8]
        metrics.append(f"session=[dim]{sid}\u2026[/dim]")

    subtitle = "  \u2502  ".join(metrics) if metrics else None

    return Panel(content, subtitle=subtitle, border_style=border, padding=(0, 2))


def _summary_table(steps: list[StepDef], results: list[StepResult], dry_run: bool) -> Table:
    table = Table(
        title="Summary",
        title_style="bold",
        border_style="bright_blue",
        show_lines=False,
        pad_edge=True,
        expand=True,
    )
    table.add_column("#", style="dim", width=3, justify="right")
    table.add_column("Step", style="bold cyan", min_width=20)
    table.add_column("Type", justify="center", width=8)
    table.add_column("Status", justify="center", width=8)
    table.add_column("Time", justify="right", width=8)
    table.add_column("Cost", justify="right", width=10)
    table.add_column("Turns", justify="right", width=6)

    total_ms = 0.0
    total_cost = 0.0

    for idx, (step, result) in enumerate(zip(steps, results)):
        style, label = _TYPE_STYLES.get(step.type.value, ("bold", "PROMPT"))
        type_text = Text(f" {label} ", style=style)

        if dry_run:
            status = _STATUS_DRY
        elif result.success:
            status = _STATUS_OK
        else:
            status = _STATUS_FAIL

        dur = _format_duration(result.duration_ms)
        cost = _format_cost(result.cost_usd)
        turns = str(result.num_turns) if result.num_turns is not None else "-"

        if result.duration_ms:
            total_ms += result.duration_ms
        if result.cost_usd:
            total_cost += result.cost_usd

        table.add_row(str(idx + 1), step.name, type_text, status, dur, cost, turns)

    table.add_section()
    table.add_row(
        "",
        "[bold]TOTAL[/bold]",
        "",
        "",
        f"[bold]{_format_duration(total_ms)}[/bold]",
        f"[bold green]{_format_cost(total_cost)}[/bold green]",
        "",
    )

    return table


# ── Stream event rendering ───────────────────────────────────────────────────


class StreamRenderer:
    """Accumulates streaming events and renders a live-updating panel."""

    MAX_ACTIVITY_LINES = 12

    def __init__(self, step: StepDef, idx: int, total: int) -> None:
        self.step = step
        self.idx = idx
        self.total = total
        self.start_time = time.monotonic()
        self.activity: list[str] = []
        self.current_text: str = ""
        self.tool_calls: list[str] = []
        self.turns = 0

    def elapsed(self) -> str:
        ms = (time.monotonic() - self.start_time) * 1000
        return _format_duration(ms)

    def handle_event(self, event: dict) -> None:
        etype = event.get("type", "")

        if etype == "assistant":
            self.turns += 1
            message = event.get("message", {})
            content_blocks = message.get("content", [])
            for block in content_blocks:
                if block.get("type") == "text":
                    text = block.get("text", "")
                    if text.strip():
                        # Keep last few lines of assistant text
                        lines = text.strip().splitlines()
                        self.current_text = "\n".join(lines[-4:])
                elif block.get("type") == "tool_use":
                    tool_name = block.get("name", "?")
                    tool_input = block.get("input", {})
                    icon = _TOOL_ICONS.get(tool_name, "\u2022")
                    detail = self._tool_detail(tool_name, tool_input)
                    entry = f"{icon} [bold yellow]{tool_name}[/bold yellow]  [dim]{detail}[/dim]"
                    self.tool_calls.append(entry)
                    self.activity.append(entry)

        elif etype == "tool_use":
            tool_name = event.get("name", event.get("tool", {}).get("name", "?"))
            icon = _TOOL_ICONS.get(tool_name, "\u2022")
            tool_input = event.get("input", event.get("tool", {}).get("input", {}))
            detail = self._tool_detail(tool_name, tool_input)
            entry = f"{icon} [bold yellow]{tool_name}[/bold yellow]  [dim]{detail}[/dim]"
            self.tool_calls.append(entry)
            self.activity.append(entry)

        elif etype == "tool_result":
            pass  # We don't show raw tool results

        elif etype == "result":
            pass  # Final event, handled by the executor

    def _tool_detail(self, name: str, tool_input: dict) -> str:
        """Extract a short human-readable detail from tool input."""
        if name in ("Read", "Write", "Edit"):
            path = tool_input.get("file_path", "")
            if path:
                parts = path.rsplit("/", 2)
                short = "/".join(parts[-2:]) if len(parts) > 1 else path
                return escape(short)
        elif name in ("Glob",):
            return escape(tool_input.get("pattern", ""))
        elif name in ("Grep",):
            return escape(tool_input.get("pattern", "")[:50])
        elif name == "Bash":
            cmd = tool_input.get("command", "")
            return escape(cmd[:60])
        elif name == "Agent":
            desc = tool_input.get("description", "")
            return escape(desc[:50])
        return ""

    def build_panel(self) -> Panel:
        """Build the live-updating panel for this step."""
        parts: list[str] = []

        # Spinner line with elapsed time
        elapsed = self.elapsed()
        parts.append(
            f"[bold bright_blue]\u25b6[/bold bright_blue] Running\u2026  "
            f"[dim]{elapsed}[/dim]  "
            f"[dim]turn {self.turns}[/dim]"
        )
        parts.append("")

        # Tool activity log (last N entries)
        if self.activity:
            visible = self.activity[-self.MAX_ACTIVITY_LINES :]
            if len(self.activity) > self.MAX_ACTIVITY_LINES:
                hidden = len(self.activity) - self.MAX_ACTIVITY_LINES
                parts.append(f"  [dim]\u2026 {hidden} more actions above[/dim]")
            for line in visible:
                parts.append(f"  {line}")
            parts.append("")

        # Current assistant text
        if self.current_text:
            lines = self.current_text.strip().splitlines()
            for line in lines[-3:]:
                escaped = escape(line)
                if len(escaped) > 85:
                    escaped = escaped[:84] + "\u2026"
                parts.append(f"  [italic]{escaped}[/italic]")

        header = _step_header(self.step, self.idx, self.total)
        header_str = header.plain
        style, label = _TYPE_STYLES.get(self.step.type.value, ("bold white on blue", "PROMPT"))

        return Panel(
            "\n".join(parts),
            title=f"STEP {self.idx + 1}/{self.total}  {self.step.name}",
            title_align="left",
            border_style="bright_yellow",
            padding=(0, 2),
        )


# ── CLI Commands ─────────────────────────────────────────────────────────────


@click.group()
def main() -> None:
    """agent-sdlc \u2014 Orquesta Claude Code CLI en modo headless."""


@main.command()
@click.argument("workflow_path")
@click.option("--var", "-v", multiple=True, help="Variable key=value (repeatable)")
@click.option("--cwd", "-C", default=None, help="Working directory for all steps")
@click.option("--dry-run", is_flag=True, help="Show commands without executing")
@click.option("--no-stream", is_flag=True, help="Disable live streaming output")
def run(workflow_path: str, var: tuple[str, ...], cwd: str | None, dry_run: bool, no_stream: bool) -> None:
    """Execute a workflow YAML file."""
    workflow = load_workflow(workflow_path)
    use_streaming = not dry_run and not no_stream

    # Inject --cwd into workflow defaults (step-level cwd still takes precedence)
    if cwd:
        workflow.defaults.setdefault("cwd", cwd)

    variables: dict[str, str] = {}
    for v in var:
        if "=" not in v:
            console.print(f"[bold red]Error:[/bold red] variable must be key=value, got: {v}")
            sys.exit(1)
        key, value = v.split("=", 1)
        variables[key] = value

    # Header
    console.print()
    console.print(_workflow_header_panel(workflow, variables, dry_run))

    step_start_times: dict[int, float] = {}
    stream_renderers: dict[int, StreamRenderer] = {}
    live_handle: Live | None = None

    def on_start(step: StepDef, idx: int) -> None:
        nonlocal live_handle
        step_start_times[idx] = time.monotonic()

        console.print()
        console.print(Rule(style="bright_blue"))
        console.print(_step_header(step, idx, len(workflow.steps)))

        if use_streaming:
            renderer = StreamRenderer(step, idx, len(workflow.steps))
            stream_renderers[idx] = renderer
            live_handle = Live(
                renderer.build_panel(),
                console=console,
                refresh_per_second=4,
                transient=True,
            )
            live_handle.start()
        elif not dry_run:
            console.print(f"  [dim]running\u2026[/dim]")

    def on_stream(event: dict, step: StepDef, idx: int) -> None:
        renderer = stream_renderers.get(idx)
        if renderer and live_handle:
            renderer.handle_event(event)
            live_handle.update(renderer.build_panel())

    def on_end(step: StepDef, result: StepResult, idx: int) -> None:
        nonlocal live_handle

        # Stop the live display
        if live_handle is not None:
            live_handle.stop()
            live_handle = None

        # Calculate wall-clock time if duration_ms is missing
        elapsed_ms = result.duration_ms
        if elapsed_ms is None and idx in step_start_times:
            elapsed_ms = (time.monotonic() - step_start_times[idx]) * 1000
            result = result.model_copy(update={"duration_ms": elapsed_ms})

        # Status line
        if dry_run:
            status_text = "[bold cyan]DRY[/bold cyan]"
        elif result.success:
            status_text = "[bold green]\u2713 OK[/bold green]"
        else:
            status_text = "[bold red]\u2717 FAIL[/bold red]"

        metrics: list[str] = [status_text]
        if elapsed_ms is not None:
            metrics.append(f"[bold]{_format_duration(elapsed_ms)}[/bold]")
        if result.cost_usd is not None:
            metrics.append(f"[green]{_format_cost(result.cost_usd)}[/green]")
        if result.num_turns is not None:
            metrics.append(f"{result.num_turns} turns")

        # Show tool summary from streaming
        renderer = stream_renderers.get(idx)
        if renderer and renderer.tool_calls:
            num_tools = len(renderer.tool_calls)
            metrics.append(f"{num_tools} tool calls")

        metrics_line = "  \u2502  ".join(metrics)
        console.print(f"  {metrics_line}")

        # Show last tool calls as a recap
        if renderer and renderer.tool_calls:
            console.print()
            shown = renderer.tool_calls[-6:]
            if len(renderer.tool_calls) > 6:
                hidden = len(renderer.tool_calls) - 6
                console.print(f"  [dim]\u2026 {hidden} more tool calls[/dim]")
            for tc in shown:
                console.print(f"  {tc}")

        console.print()
        console.print(_result_panel(result, step, dry_run))

    executor = WorkflowExecutor(
        on_step_start=on_start,
        on_step_end=on_end,
        on_stream_event=on_stream if use_streaming else None,
        streaming=use_streaming,
    )
    results = executor.execute(workflow, variables=variables, dry_run=dry_run)

    # Final summary
    console.print()
    console.print(Rule(style="bright_blue"))
    console.print()
    console.print(_summary_table(workflow.steps, results, dry_run))
    console.print()

    all_ok = all(r.success for r in results)
    if all_ok:
        console.print(
            Panel(
                "[bold green]\u2713 Workflow completed successfully[/bold green]",
                border_style="green",
                padding=(0, 2),
            )
        )
    else:
        failed = [s.name for s, r in zip(workflow.steps, results) if not r.success]
        console.print(
            Panel(
                f"[bold red]\u2717 Workflow finished with errors[/bold red]\n"
                f"[red]Failed steps: {', '.join(failed)}[/red]",
                border_style="red",
                padding=(0, 2),
            )
        )

    console.print()

    if not all_ok:
        sys.exit(1)


@main.command()
@click.argument("prompt_text")
@click.option("--model", "-m", default=None, help="Model to use (e.g. sonnet, opus)")
@click.option("--cwd", default=None, help="Working directory for Claude")
@click.option("--output-format", "output_format", default="json", help="Output format")
@click.option("--dangerously-skip-permissions", is_flag=True, help="Skip permission checks")
@click.option("--no-stream", is_flag=True, help="Disable live streaming output")
def prompt(
    prompt_text: str,
    model: str | None,
    cwd: str | None,
    output_format: str,
    dangerously_skip_permissions: bool,
    no_stream: bool,
) -> None:
    """Run a single prompt against Claude Code."""
    config = StepConfig(
        prompt=prompt_text,
        model=model,
        cwd=cwd,
        output_format=output_format,
        dangerously_skip_permissions=dangerously_skip_permissions,
    )

    console.print()
    prompt_preview = escape(prompt_text[:120])
    ellipsis = "\u2026" if len(prompt_text) > 120 else ""
    console.print(
        Panel(
            f"[bold]Prompt:[/bold] {prompt_preview}{ellipsis}",
            title="[bold]agent-sdlc[/bold]  prompt",
            border_style="bright_blue",
            padding=(0, 2),
        )
    )

    runner = ClaudeRunner()

    if no_stream:
        console.print(f"  [dim]running\u2026[/dim]")
        start = time.monotonic()
        result = runner.run(config)
        elapsed = (time.monotonic() - start) * 1000
    else:
        # Streaming mode for single prompt
        step_def = StepDef(name="prompt")
        renderer = StreamRenderer(step_def, 0, 1)

        def _on_event(event: dict) -> None:
            renderer.handle_event(event)
            live.update(renderer.build_panel())

        live = Live(
            renderer.build_panel(),
            console=console,
            refresh_per_second=4,
            transient=True,
        )
        live.start()
        result = runner.run_streaming(config, on_event=_on_event)
        live.stop()
        elapsed = result.duration_ms

    status = "[bold green]\u2713 OK[/bold green]" if result.success else "[bold red]\u2717 FAIL[/bold red]"
    console.print(f"  {status}  [bold]{_format_duration(elapsed)}[/bold]")
    console.print()

    if output_format == "json":
        console.print_json(json.dumps(result.model_dump(), default=str))
    else:
        console.print(
            Panel(
                _summarize_result(result.result, max_lines=20),
                border_style="green" if result.success else "red",
                padding=(0, 2),
            )
        )

    console.print()
    if not result.success:
        sys.exit(1)


@main.command("list")
@click.argument("workflow_path")
def list_steps(workflow_path: str) -> None:
    """List steps in a workflow YAML file."""
    workflow = load_workflow(workflow_path)

    lines: list[str] = []
    if workflow.description:
        lines.append(f"[italic]{escape(workflow.description)}[/italic]")

    console.print()
    console.print(
        Panel(
            "\n".join(lines) if lines else "[dim]sin descripcion[/dim]",
            title=f"[bold]agent-sdlc[/bold]  {escape(workflow.name)}",
            border_style="bright_blue",
            padding=(0, 2),
        )
    )

    if workflow.variables:
        console.print()
        console.print("[bold]Variables:[/bold]")
        for k, v in workflow.variables.items():
            display_val = escape(v) if v else '[dim]""[/dim]'
            console.print(f"  [cyan]{k}[/cyan] = {display_val}")

    if workflow.defaults:
        console.print()
        console.print("[bold]Defaults:[/bold]")
        for k, v in workflow.defaults.items():
            console.print(f"  [cyan]{k}[/cyan] = {escape(str(v))}")

    if workflow.skills:
        console.print()
        skill_table = Table(
            title="Skills",
            title_style="bold magenta",
            border_style="magenta",
            show_lines=False,
            expand=True,
        )
        skill_table.add_column("Name", style="bold magenta")
        skill_table.add_column("Description")
        skill_table.add_column("Tools", style="dim")
        skill_table.add_column("Model", style="cyan", justify="center")
        for name, skill in workflow.skills.items():
            tools = ", ".join(skill.allowed_tools) if skill.allowed_tools else "-"
            skill_table.add_row(name, skill.description or "-", tools, skill.model or "-")
        console.print(skill_table)

    if workflow.agents:
        console.print()
        agent_table = Table(
            title="Agents",
            title_style="bold green",
            border_style="green",
            show_lines=False,
            expand=True,
        )
        agent_table.add_column("Name", style="bold green")
        agent_table.add_column("Type", style="cyan")
        agent_table.add_column("Description")
        agent_table.add_column("Model", style="cyan", justify="center")
        for name, agent in workflow.agents.items():
            agent_table.add_row(name, agent.agent_type, agent.description or "-", agent.model or "-")
        console.print(agent_table)

    console.print()
    step_table = Table(
        title=f"Pipeline ({len(workflow.steps)} steps)",
        title_style="bold",
        border_style="bright_blue",
        show_lines=True,
        expand=True,
    )
    step_table.add_column("#", style="dim", width=3, justify="right")
    step_table.add_column("Name", style="bold cyan", min_width=16)
    step_table.add_column("Type", justify="center", width=10)
    step_table.add_column("Ref", style="dim", min_width=14)
    step_table.add_column("Prompt", ratio=1)
    step_table.add_column("Opts", style="dim", width=20)

    for idx, step in enumerate(workflow.steps, 1):
        style, label = _TYPE_STYLES.get(step.type.value, ("bold", "PROMPT"))
        type_text = Text(f" {label} ", style=style)

        ref = _detail_label(step) or "-"

        prompt_preview = step.prompt.strip().replace("\n", " ")[:60]
        if len(step.prompt.strip()) > 60:
            prompt_preview += "\u2026"
        prompt_preview = escape(prompt_preview) if prompt_preview else "[dim]-[/dim]"

        opts: list[str] = []
        if step.model:
            opts.append(f"model={step.model}")
        if step.max_turns is not None:
            opts.append(f"turns={step.max_turns}")
        if step.continue_session:
            opts.append("session")
        if step.on_error.value != "fail":
            opts.append(f"err={step.on_error.value}")
        opts_text = ", ".join(opts) if opts else "-"

        step_table.add_row(str(idx), step.name, type_text, ref, prompt_preview, opts_text)

    console.print(step_table)
    console.print()
