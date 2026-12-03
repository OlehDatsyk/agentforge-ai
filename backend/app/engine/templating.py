"""Safe template rendering: ``{{ path }}`` substitution only - no expressions, no code, no filters.

Paths: ``input.<field>``, ``nodes.<node_id>.output[.<field>...]``, ``upstream[.<field>]``,
``execution.id``, ``approval.<field>``.

* A template that is exactly one placeholder returns the raw value (dicts/lists keep their structure).
* Otherwise values are interpolated as text (JSON for non-strings).
* ``untrusted=True`` wraps every substituted value in ``<untrusted_data>`` tags for model prompts, so
  data produced by users, tools, web pages or other agents is never presented as instructions.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.tools.builtin import get_path

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_\-]*(?:\.[A-Za-z0-9_\-]+)*)\s*\}\}")
MAX_RENDERED = 200_000
ROOTS = ("input", "nodes", "upstream", "execution", "approval")


def to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str, indent=None)


def neutralize(text: str) -> str:
    """Stop data from closing or forging the untrusted-data wrapper."""
    return re.sub(r"(?i)<\s*/?\s*untrusted_data", "<​untrusted_data", text)


def wrap_untrusted(value: Any, source: str) -> str:
    safe_source = re.sub(r"[^A-Za-z0-9_.\-:]", "", source)[:80]
    return f'<untrusted_data source="{safe_source}">\n{neutralize(to_text(value))}\n</untrusted_data>'


def resolve(path: str, context: dict[str, Any]) -> Any:
    return get_path(context, path)


def references(template: Any) -> set[str]:
    """Node ids referenced as ``nodes.<id>`` anywhere in a template (string, dict or list)."""
    found: set[str] = set()
    if isinstance(template, str):
        for m in PLACEHOLDER.finditer(template):
            parts = m.group(1).split(".")
            if parts[0] == "nodes" and len(parts) > 1:
                found.add(parts[1])
    elif isinstance(template, dict):
        for v in template.values():
            found |= references(v)
    elif isinstance(template, list):
        for v in template:
            found |= references(v)
    return found


def invalid_roots(template: Any) -> set[str]:
    bad: set[str] = set()
    if isinstance(template, str):
        for m in PLACEHOLDER.finditer(template):
            root = m.group(1).split(".")[0]
            if root not in ROOTS:
                bad.add(root)
    elif isinstance(template, dict):
        for v in template.values():
            bad |= invalid_roots(v)
    elif isinstance(template, list):
        for v in template:
            bad |= invalid_roots(v)
    return bad


def render(template: Any, context: dict[str, Any], *, untrusted: bool = False) -> Any:
    if isinstance(template, dict):
        return {k: render(v, context, untrusted=untrusted) for k, v in template.items()}
    if isinstance(template, list):
        return [render(v, context, untrusted=untrusted) for v in template]
    if not isinstance(template, str):
        return template
    whole = PLACEHOLDER.fullmatch(template.strip())
    if whole and not untrusted:
        return resolve(whole.group(1), context)

    def sub(m: re.Match[str]) -> str:
        value = resolve(m.group(1), context)
        return wrap_untrusted(value, m.group(1)) if untrusted else to_text(value)

    out = PLACEHOLDER.sub(sub, template)
    return out[:MAX_RENDERED]
