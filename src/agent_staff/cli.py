"""Click CLI for agent-staff."""

from __future__ import annotations

import json
import sys

import click

from agent_staff.engine import ClaudeRunner
from agent_staff.models import StepConfig, StepDef, StepResult
from agent_staff.workflow import WorkflowExecutor, load_workflow


@click.group()
def main() -> None:
    """agent-staff — Orquesta Claude Code CLI en modo headless."""


@main.command()
@click.argument("workflow_path")
@click.option("--var", "-v", multiple=True, help="Variable key=value (repeatable)")
@click.option("--dry-run", is_flag=True, help="Show commands without executing")
def run(workflow_path: str, var: tuple[str, ...], dry_run: bool) -> None:
    """Execute a workflow YAML file."""
    workflow = load_workflow(workflow_path)

    variables: dict[str, str] = {}
    for v in var:
        if "=" not in v:
            click.echo(f"Error: variable must be key=value, got: {v}", err=True)
            sys.exit(1)
        key, value = v.split("=", 1)
        variables[key] = value

    def on_start(step: StepDef, idx: int) -> None:
        label = "DRY-RUN" if dry_run else "RUNNING"
        click.echo(f"\n[{label}] Step {idx + 1}/{len(workflow.steps)}: {step.name}")

    def on_end(step: StepDef, result: StepResult, idx: int) -> None:
        status = "OK" if result.success else "FAIL"
        click.echo(f"  [{status}] {step.name}")
        if dry_run:
            click.echo(f"  cmd: {result.result}")
        elif result.cost_usd is not None:
            click.echo(f"  cost=${result.cost_usd:.4f}  turns={result.num_turns}")

    executor = WorkflowExecutor(on_step_start=on_start, on_step_end=on_end)
    results = executor.execute(workflow, variables=variables, dry_run=dry_run)

    # Summary
    click.echo("\n--- Summary ---")
    for step, result in zip(workflow.steps, results):
        icon = "+" if result.success else "x"
        click.echo(f"  [{icon}] {step.name}")

    if not all(r.success for r in results):
        sys.exit(1)


@main.command()
@click.argument("prompt_text")
@click.option("--model", "-m", default=None, help="Model to use (e.g. sonnet, opus)")
@click.option("--cwd", default=None, help="Working directory for Claude")
@click.option("--output-format", "output_format", default="json", help="Output format")
@click.option("--dangerously-skip-permissions", is_flag=True, help="Skip permission checks")
def prompt(
    prompt_text: str,
    model: str | None,
    cwd: str | None,
    output_format: str,
    dangerously_skip_permissions: bool,
) -> None:
    """Run a single prompt against Claude Code."""
    config = StepConfig(
        prompt=prompt_text,
        model=model,
        cwd=cwd,
        output_format=output_format,
        dangerously_skip_permissions=dangerously_skip_permissions,
    )
    runner = ClaudeRunner()
    result = runner.run(config)

    if output_format == "json":
        click.echo(json.dumps(result.model_dump(), indent=2, default=str))
    else:
        click.echo(result.result)

    if not result.success:
        sys.exit(1)


@main.command("list")
@click.argument("workflow_path")
def list_steps(workflow_path: str) -> None:
    """List steps in a workflow YAML file."""
    workflow = load_workflow(workflow_path)

    click.echo(f"Workflow: {workflow.name}")
    if workflow.description:
        click.echo(f"  {workflow.description}")
    click.echo(f"  Variables: {workflow.variables}")
    click.echo(f"  Defaults: {workflow.defaults}")

    if workflow.skills:
        click.echo(f"\nSkills ({len(workflow.skills)}):")
        for name, skill in workflow.skills.items():
            desc = f" — {skill.description}" if skill.description else ""
            click.echo(f"  - {name}{desc}")
            if skill.allowed_tools:
                click.echo(f"    tools: {', '.join(skill.allowed_tools)}")
            if skill.model:
                click.echo(f"    model: {skill.model}")

    if workflow.agents:
        click.echo(f"\nAgents ({len(workflow.agents)}):")
        for name, agent in workflow.agents.items():
            desc = f" — {agent.description}" if agent.description else ""
            click.echo(f"  - {name} [{agent.agent_type}]{desc}")
            if agent.model:
                click.echo(f"    model: {agent.model}")

    click.echo(f"\nSteps ({len(workflow.steps)}):")
    for idx, step in enumerate(workflow.steps, 1):
        type_label = f" [{step.type.value}]" if step.type.value != "prompt" else ""
        click.echo(f"  {idx}. {step.name}{type_label}")
        if step.type.value == "skill" and step.skill:
            click.echo(f"     skill: {step.skill}")
            if step.skill_args:
                click.echo(f"     args: {step.skill_args}")
        elif step.type.value == "agent":
            ref = step.agent or step.agent_type or "general-purpose"
            click.echo(f"     agent: {ref}")
        if step.prompt:
            click.echo(f"     prompt: {step.prompt[:80]}{'...' if len(step.prompt) > 80 else ''}")
        if step.allowed_tools:
            click.echo(f"     tools: {', '.join(step.allowed_tools)}")
        if step.model:
            click.echo(f"     model: {step.model}")
        if step.continue_session:
            click.echo(f"     continue_session: true")
        click.echo(f"     on_error: {step.on_error.value}")
