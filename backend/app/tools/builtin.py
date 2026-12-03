"""Pure, deterministic helpers shared by tools and workflow nodes (no I/O)."""

from __future__ import annotations

import ast
import csv
import io
import json
import math
import operator
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import regex


class ToolInputError(ValueError):
    """Invalid input for a tool or node; the message is safe to show to users and models."""


# --------------------------------------------------------------------------- safe regex

_NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{]")
MAX_PATTERN = 200
MAX_TEXT = 200_000


REGEX_TIMEOUT_SECONDS = 1.0


class SafePattern:
    """A compiled user/model-supplied pattern whose every match has a hard time limit.

    Uses the ``regex`` engine because Python's ``re`` cannot be interrupted: a pattern such as
    ``(a|aa)*$`` on a long input would otherwise block a worker thread indefinitely.
    """

    def __init__(self, compiled: Any) -> None:
        self._compiled = compiled

    def _run(self, method: str, text: str) -> Any:
        try:
            return getattr(self._compiled, method)(text, timeout=REGEX_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise ToolInputError(
                f"The regular expression took longer than {REGEX_TIMEOUT_SECONDS:g}s and was stopped."
            ) from exc

    def search(self, text: str) -> Any:
        return self._run("search", text)

    def findall(self, text: str) -> list[Any]:
        return list(self._run("findall", text))


def safe_compile(pattern: str, flags: int = 0) -> SafePattern:
    if not isinstance(pattern, str) or not pattern:
        raise ToolInputError("A regular expression pattern is required.")
    if len(pattern) > MAX_PATTERN:
        raise ToolInputError(f"Pattern is too long (max {MAX_PATTERN} characters).")
    if _NESTED_QUANTIFIER.search(pattern) or re.search(r"\\[1-9]", pattern):
        raise ToolInputError(
            "Nested quantifiers and back-references are not allowed (catastrophic backtracking)."
        )
    try:
        return SafePattern(regex.compile(pattern, flags | regex.VERSION0))
    except regex.error as exc:
        raise ToolInputError(f"Invalid regular expression: {exc}") from exc


def _text(value: Any) -> str:
    if value is None:
        return ""
    s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(s) > MAX_TEXT:
        raise ToolInputError(f"Text is too long (max {MAX_TEXT} characters).")
    return s


# --------------------------------------------------------------------------- text operations

TEXT_OPERATIONS = (
    "uppercase",
    "lowercase",
    "trim",
    "truncate",
    "replace",
    "regex_extract",
    "regex_find_all",
    "split",
    "join_lines",
    "word_count",
    "char_count",
    "extract_urls",
    "extract_emails",
    "strip_html",
)


def text_operation(operation: str, text: Any, **opts: Any) -> Any:
    s = _text(text)
    if operation == "uppercase":
        return s.upper()
    if operation == "lowercase":
        return s.lower()
    if operation == "trim":
        return " ".join(s.split()) if opts.get("collapse_whitespace") else s.strip()
    if operation == "truncate":
        length = max(1, min(int(opts.get("length") or 500), MAX_TEXT))
        return s if len(s) <= length else s[:length].rstrip() + "…"
    if operation == "replace":
        find = str(opts.get("find") or "")
        if not find:
            raise ToolInputError("'find' is required for replace.")
        return s.replace(find, str(opts.get("replacement") or ""))
    if operation == "regex_extract":
        m = safe_compile(str(opts.get("pattern") or "")).search(s)
        if not m:
            return None
        return m.groupdict() or (list(m.groups()) if m.groups() else m.group(0))
    if operation == "regex_find_all":
        return safe_compile(str(opts.get("pattern") or "")).findall(s)[:500]
    if operation == "split":
        sep = str(opts.get("separator") or "\n")
        return [p for p in s.split(sep)][:1000]
    if operation == "join_lines":
        items = text if isinstance(text, list) else s.splitlines()
        return str(opts.get("separator") if opts.get("separator") is not None else "\n").join(
            str(i) for i in items
        )
    if operation == "word_count":
        return len(re.findall(r"\b\w+\b", s))
    if operation == "char_count":
        return len(s)
    if operation == "extract_urls":
        return list(dict.fromkeys(re.findall(r"https?://[^\s<>\"')\]]+", s)))[:200]
    if operation == "extract_emails":
        return list(dict.fromkeys(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", s)))[:200]
    if operation == "strip_html":
        s = re.sub(r"(?is)<(script|style)\b[^>]{0,2000}>.*?</\1\s*>", " ", s)
        return re.sub(r"\s+", " ", re.sub(r"<[^>]{0,2000}>", " ", s)).strip()
    raise ToolInputError(f"Unknown text operation '{operation}'. Use one of: {', '.join(TEXT_OPERATIONS)}.")


# --------------------------------------------------------------------------- data parsing


def get_path(data: Any, path: str) -> Any:
    """Dotted path lookup supporting list indexes: 'items.0.name'. Missing -> None."""
    current = data
    for part in [p for p in str(path).split(".") if p != ""]:
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.lstrip("-").isdigit():
            idx = int(part)
            current = current[idx] if -len(current) <= idx < len(current) else None
        else:
            return None
    return current


TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "any": lambda v: True,
}


def validate_fields(data: Any, fields: list[dict[str, Any]]) -> list[str]:
    """Validate required fields/types. ``fields``: [{"path": "a.b", "type": "string", "required": true}]."""
    errors: list[str] = []
    for f in fields or []:
        path = str(f.get("path") or f.get("name") or "")
        if not path:
            continue
        value = get_path(data, path)
        if value is None:
            if f.get("required", True):
                errors.append(f"'{path}' is required")
            continue
        type_name = str(f.get("type") or "any")
        check = TYPE_CHECKS.get(type_name)
        if check is None:
            errors.append(f"'{path}': unknown type '{type_name}'")
        elif not check(value):
            errors.append(f"'{path}' must be {type_name}, got {type(value).__name__}")
    return errors


def parse_data(fmt: str, data: Any, *, fields: list[str] | None = None, delimiter: str = ",") -> Any:
    if fmt == "json":
        if isinstance(data, dict | list):
            parsed: Any = data
        else:
            try:
                parsed = json.loads(_extract_json_text(_text(data)))
            except ValueError as exc:
                raise ToolInputError(f"Invalid JSON: {exc}") from exc
    elif fmt == "csv":
        text = _text(data)
        if len(delimiter) != 1:
            raise ToolInputError("CSV delimiter must be a single character.")
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        parsed = []
        for i, row in enumerate(reader):
            if i >= 5000:
                break
            parsed.append({k: v for k, v in row.items() if k is not None})
    elif fmt == "key_value":
        parsed = {}
        for line in _text(data).splitlines():
            if ":" in line or "=" in line:
                sep = ":" if ":" in line and (line.find(":") < line.find("=") or "=" not in line) else "="
                k, v = line.split(sep, 1)
                if k.strip():
                    parsed[k.strip()] = v.strip()
    else:
        raise ToolInputError("Format must be json, csv or key_value.")
    if fields:
        return {f: get_path(parsed, f) for f in fields[:100]}
    return parsed


def _extract_json_text(text: str) -> str:
    """Accept JSON wrapped in prose or ```json fences (common in model output)."""
    stripped = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", stripped)
    if fence:
        return fence.group(1).strip()
    if stripped[:1] in "{[":
        return stripped
    start = min([i for i in (stripped.find("{"), stripped.find("[")) if i >= 0], default=-1)
    if start >= 0:
        end = max(stripped.rfind("}"), stripped.rfind("]"))
        if end > start:
            return stripped[start : end + 1]
    return stripped


# --------------------------------------------------------------------------- date & calculation


def _parse_dt(value: Any) -> datetime:
    if not value:
        return datetime.now(UTC)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ToolInputError(f"Invalid ISO date/time: {value!r}") from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def date_operation(operation: str, **opts: Any) -> Any:
    tz_name = str(opts.get("timezone") or "UTC")
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ToolInputError(f"Unknown time zone '{tz_name}'.") from exc
    if operation == "now":
        now = datetime.now(tz)
        return {
            "iso": now.isoformat(),
            "date": now.date().isoformat(),
            "weekday": now.strftime("%A"),
            "timezone": tz_name,
        }
    if operation == "add":
        base = _parse_dt(opts.get("date"))
        delta = timedelta(
            days=float(opts.get("days") or 0),
            hours=float(opts.get("hours") or 0),
            minutes=float(opts.get("minutes") or 0),
        )
        if abs(delta.days) > 365 * 200:
            raise ToolInputError("Offset is too large.")
        return (base + delta).astimezone(tz).isoformat()
    if operation == "diff":
        a, b = _parse_dt(opts.get("date")), _parse_dt(opts.get("date2"))
        seconds = (b - a).total_seconds()
        return {"seconds": seconds, "hours": round(seconds / 3600, 4), "days": round(seconds / 86400, 4)}
    if operation == "format":
        fmt = str(opts.get("format") or "%Y-%m-%d")
        if len(fmt) > 50:
            raise ToolInputError("Format string is too long.")
        return _parse_dt(opts.get("date")).astimezone(tz).strftime(fmt)
    raise ToolInputError("Operation must be now, add, diff or format.")


_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY: dict[type, Any] = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS: dict[str, Any] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
    "sum": lambda *a: sum(a),
    "avg": lambda *a: sum(a) / len(a) if a else 0,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def calculate(expression: str) -> float | int:
    """Evaluate an arithmetic expression safely (AST allow-list, no names/attributes/calls beyond math)."""
    if not isinstance(expression, str) or not expression.strip():
        raise ToolInputError("An expression is required.")
    if len(expression) > 500:
        raise ToolInputError("Expression is too long.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ToolInputError("Invalid arithmetic expression.") from exc

    def ev(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, int | float)
            and not isinstance(node.value, bool)
        ):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1e6):
                raise ToolInputError("Exponent too large.")
            result = _BIN[type(node.op)](left, right)
            if isinstance(result, int) and abs(result) > 10**30:
                raise ToolInputError("Result too large.")
            return result
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Name) and node.id in _CONSTS:
            return _CONSTS[node.id]
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCS
            and not node.keywords
            and len(node.args) <= 50
        ):
            return _FUNCS[node.func.id](*[ev(a) for a in node.args])
        raise ToolInputError(
            "Only numbers, + - * / // % **, parentheses and basic math functions are allowed."
        )

    try:
        value = ev(tree)
    except ZeroDivisionError as exc:
        raise ToolInputError("Division by zero.") from exc
    except (ValueError, OverflowError, TypeError) as exc:
        raise ToolInputError(f"Math error: {exc}") from exc
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return int(value)
    return value


# --------------------------------------------------------------------------- lexical knowledge search

_TOKEN = re.compile(r"[a-z0-9]{2,}")
_STOP = {
    "the", "and", "for", "are", "was", "with", "that", "this", "from", "have", "has", "you", "your", "our",
    "but", "not", "what", "which", "who", "how", "why", "when", "where", "into", "about", "is", "of", "to",
    "in", "on", "it", "an", "or", "be", "as", "at", "by", "we", "do", "does",
}  # fmt: skip


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def rank_documents(query: str, docs: list[dict[str, Any]], top_k: int = 5) -> list[dict[str, Any]]:
    """BM25-style ranking over [{"id", "title", "content", ...}]."""
    q = tokenize(query)
    if not q or not docs:
        return []
    tokenized = [tokenize(f"{d.get('title', '')} {d.get('content', '')}") for d in docs]
    n = len(docs)
    avgdl = sum(len(t) for t in tokenized) / n or 1
    df: dict[str, int] = {}
    for toks in tokenized:
        for term in set(toks):
            df[term] = df.get(term, 0) + 1
    scored = []
    for doc, toks in zip(docs, tokenized, strict=True):
        tf: dict[str, int] = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        score = 0.0
        for term in set(q):
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            freq = tf[term]
            score += idf * freq * 2.2 / (freq + 1.2 * (0.25 + 0.75 * len(toks) / avgdl))
        if score > 0:
            scored.append((score, doc))
    scored.sort(key=lambda x: -x[0])
    return [{**d, "score": round(s, 4)} for s, d in scored[: max(1, min(top_k, 20))]]
