"""Workflow loader and executor."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import yaml

from agent_staff.engine import ClaudeRunner
from agent_staff.models import (
    AgentDef,
    ErrorPolicy,
    SkillDef,
    StepConfig,
    StepDef,
    StepResult,
    StepType,
    WorkflowDef,
)
from agent_staff.template import render_template


def load_workflow(path: str | Path) -> WorkflowDef:
    """Load a workflow definition from a YAML file."""
    raw = Path(path).read_text(encoding="utf-8")
    data = yaml.safe_load(raw)

    # Normalise skills/agents dicts: keys become the ``name`` field
    for section in ("skills", "agents"):
        if section in data and isinstance(data[section], dict):
            normalised: dict[str, Any] = {}
            for key, body in data[section].items():
                if isinstance(body, dict):
                    body.setdefault("name", key)
                    normalised[key] = body
                else:
                    normalised[key] = {"name": key}
            data[section] = normalised

    return WorkflowDef(**data)


class WorkflowExecutor:
    """Executes a workflow step-by-step, chaining results."""

    def __init__(
        self,
        runner: ClaudeRunner | None = None,
        on_step_start: Callable[[StepDef, int], None] | None = None,
        on_step_end: Callable[[StepDef, StepResult, int], None] | None = None,
        on_stream_event: Callable[[dict, StepDef, int], None] | None = None,
        streaming: bool = False,
    ) -> None:
        self.runner = runner or ClaudeRunner()
        self.on_step_start = on_step_start
        self.on_step_end = on_step_end
        self.on_stream_event = on_stream_event
        self.streaming = streaming

    def _resolve_prompt(
        self,
        step: StepDef,
        workflow: WorkflowDef,
        tpl_vars: dict[str, str],
    ) -> str:
        """Build the final prompt for any step type."""
        resolved_user_prompt = render_template(step.prompt, tpl_vars) if step.prompt else None

        if step.type == StepType.skill:
            skill_name = step.skill or ""
            skill_def: SkillDef | None = workflow.skills.get(skill_name)
            skill_args = render_template(step.skill_args, tpl_vars) if step.skill_args else None

            # If skill_def exists, also resolve templates inside its prompt
            if skill_def and skill_def.prompt:
                resolved_skill_prompt = render_template(skill_def.prompt, tpl_vars)
                skill_def = skill_def.model_copy(update={"prompt": resolved_skill_prompt})

            return self.runner.build_skill_prompt(
                skill_name=skill_name,
                skill_args=skill_args,
                skill_def=skill_def,
                user_prompt=resolved_user_prompt,
            )

        if step.type == StepType.agent:
            agent_name = step.agent or ""
            agent_type = step.agent_type or "general-purpose"
            agent_def: AgentDef | None = workflow.agents.get(agent_name)

            if agent_def and agent_def.prompt:
                resolved_agent_prompt = render_template(agent_def.prompt, tpl_vars)
                agent_def = agent_def.model_copy(update={"prompt": resolved_agent_prompt})

            if agent_def:
                agent_type = agent_def.agent_type or agent_type

            return self.runner.build_agent_prompt(
                agent_type=agent_type,
                agent_def=agent_def,
                user_prompt=resolved_user_prompt,
            )

        # Default: plain prompt step
        return resolved_user_prompt or ""

    def _apply_def_overrides(
        self,
        config: StepConfig,
        step: StepDef,
        workflow: WorkflowDef,
    ) -> StepConfig:
        """Override StepConfig fields from a referenced skill/agent def."""
        ref_def: SkillDef | AgentDef | None = None
        if step.type == StepType.skill and step.skill:
            ref_def = workflow.skills.get(step.skill)
        elif step.type == StepType.agent and step.agent:
            ref_def = workflow.agents.get(step.agent)

        if ref_def is None:
            return config

        overrides: dict[str, Any] = {}
        if ref_def.model and not step.model:
            overrides["model"] = ref_def.model
        if ref_def.allowed_tools and not step.allowed_tools:
            overrides["allowed_tools"] = ref_def.allowed_tools
        if ref_def.disallowed_tools and not step.disallowed_tools:
            overrides["disallowed_tools"] = ref_def.disallowed_tools
        if ref_def.system_prompt and not step.system_prompt:
            overrides["system_prompt"] = ref_def.system_prompt
        if ref_def.max_turns is not None and step.max_turns is None:
            overrides["max_turns"] = ref_def.max_turns
        if ref_def.cwd and not step.cwd:
            overrides["cwd"] = ref_def.cwd

        if overrides:
            config = config.model_copy(update=overrides)
        return config

    def execute(
        self,
        workflow: WorkflowDef,
        variables: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> list[StepResult]:
        """Run all steps in *workflow* sequentially.

        Returns a list of StepResult, one per step.
        """
        # Merge user-provided variables over workflow defaults
        ctx = dict(workflow.variables)
        if variables:
            ctx.update(variables)

        results: list[StepResult] = []
        session_id: str | None = None
        step_results: dict[str, str] = {}

        for idx, step in enumerate(workflow.steps):
            if self.on_step_start:
                self.on_step_start(step, idx)

            # Build template variables for this step
            tpl_vars = dict(ctx)
            if results:
                tpl_vars["previous_result"] = results[-1].result
            tpl_vars.update(step_results)

            # Resolve the prompt based on step type
            resolved_prompt = self._resolve_prompt(step, workflow, tpl_vars)

            # Merge step config with workflow defaults
            config = step.to_config(workflow.defaults)
            config.prompt = resolved_prompt

            # Apply overrides from referenced skill/agent definitions
            config = self._apply_def_overrides(config, step, workflow)

            if dry_run:
                cmd = self.runner.dry_run(config, session_id)
                result = StepResult(success=True, result=cmd)
            elif self.streaming:
                _step = step
                _idx = idx
                _cb = self.on_stream_event

                def _on_event(event: dict) -> None:
                    if _cb:
                        _cb(event, _step, _idx)

                result = self.runner.run_streaming(config, session_id, on_event=_on_event)
            else:
                result = self.runner.run(config, session_id)

            results.append(result)
            step_results[f"step_{step.name}_result"] = result.result

            # Track session for continue_session
            if result.session_id:
                session_id = result.session_id

            if self.on_step_end:
                self.on_step_end(step, result, idx)

            # Handle error policy
            if not result.success and not dry_run:
                if step.on_error == ErrorPolicy.fail:
                    break
                elif step.on_error == ErrorPolicy.skip:
                    continue

        return results
