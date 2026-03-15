"""Minimal template engine: resolves {{variable}} placeholders in strings."""

from __future__ import annotations

import re

_PATTERN = re.compile(r"\{\{(\s*[\w.]+\s*)\}\}")


def render_template(text: str, variables: dict[str, str]) -> str:
    """Replace all ``{{key}}`` placeholders with values from *variables*.

    Unknown keys are left as-is so the caller can detect unresolved refs.
    """

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        return variables.get(key, match.group(0))

    return _PATTERN.sub(_replace, text)
