"""Pydantic models for step configuration, results, and workflow definitions."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ErrorPolicy(str, Enum):
    fail = "fail"
    continue_ = "continue"
    skip = "skip"


class StepType(str, Enum):
    prompt = "prompt"
    skill = "skill"
    agent = "agent"


class StepConfig(BaseModel):
    """All flags supported by `claude -p`."""

    prompt: str = ""
    model: str | None = None
    allowed_tools: list[str] | None = None
    disallowed_tools: list[str] | None = None
    system_prompt: str | None = None
    append_system_prompt: str | None = None
    max_turns: int | None = None
    max_budget_usd: float | None = None
    mcp_config: str | None = None
    permission_mode: str | None = None
    json_schema: dict[str, Any] | None = None
    output_format: str = "json"
    cwd: str | None = None
    continue_session: bool = False
    resume_session_id: str | None = None
    dangerously_skip_permissions: bool = False
    verbose: bool = False


class StepResult(BaseModel):
    """Parsed result from Claude's JSON output."""

    success: bool = True
    result: str = ""
    session_id: str = ""
    cost_usd: float | None = None
    duration_ms: float | None = None
    num_turns: int | None = None
    is_error: bool = False
    raw: dict[str, Any] = Field(default_factory=dict)


class SkillDef(BaseModel):
    """Reusable skill definition within a workflow."""

    name: str
    description: str = ""
    prompt: str = ""
    model: str | None = None
    allowed_tools: list[str] | None = None
    disallowed_tools: list[str] | None = None
    system_prompt: str | None = None
    max_turns: int | None = None
    cwd: str | None = None


class AgentDef(BaseModel):
    """Reusable agent definition within a workflow."""

    name: str
    description: str = ""
    prompt: str = ""
    agent_type: str = "general-purpose"
    model: str | None = None
    allowed_tools: list[str] | None = None
    disallowed_tools: list[str] | None = None
    system_prompt: str | None = None
    max_turns: int | None = None
    cwd: str | None = None


class StepDef(BaseModel):
    """A single step in a workflow YAML."""

    name: str
    type: StepType = StepType.prompt
    prompt: str = ""
    model: str | None = None
    allowed_tools: list[str] | None = None
    disallowed_tools: list[str] | None = None
    system_prompt: str | None = None
    append_system_prompt: str | None = None
    max_turns: int | None = None
    max_budget_usd: float | None = None
    mcp_config: str | None = None
    permission_mode: str | None = None
    json_schema: dict[str, Any] | None = None
    cwd: str | None = None
    continue_session: bool = False
    dangerously_skip_permissions: bool | None = None
    verbose: bool | None = None
    on_error: ErrorPolicy = ErrorPolicy.fail

    # Skill-specific fields
    skill: str | None = None
    skill_args: str | None = None

    # Agent-specific fields
    agent: str | None = None
    agent_type: str | None = None

    def to_config(self, defaults: dict[str, Any] | None = None) -> StepConfig:
        """Merge step fields with workflow defaults into a StepConfig."""
        merged: dict[str, Any] = {}
        if defaults:
            merged.update(defaults)
        step_data = self.model_dump(
            exclude={"name", "on_error", "type", "skill", "skill_args", "agent", "agent_type"},
            exclude_none=True,
        )
        merged.update(step_data)
        return StepConfig(**merged)


class WorkflowDef(BaseModel):
    """Top-level workflow loaded from YAML."""

    name: str
    description: str = ""
    variables: dict[str, str] = Field(default_factory=dict)
    defaults: dict[str, Any] = Field(default_factory=dict)
    skills: dict[str, SkillDef] = Field(default_factory=dict)
    agents: dict[str, AgentDef] = Field(default_factory=dict)
    steps: list[StepDef]
