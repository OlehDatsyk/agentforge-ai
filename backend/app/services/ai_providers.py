"""Provider-independent model adapters (OpenAI, Anthropic, Google Gemini) plus a deterministic
"simulated" provider for keyless testing.

Adapters call the providers' REST APIs with httpx (no vendor SDKs): one neutral request/response shape,
native tool calling for each provider, small dependencies, and every call is easy to mock in tests.
Secrets are never logged or echoed back.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Credential
from app.security import decrypt_secret

log = logging.getLogger(__name__)

# Estimated list prices in USD per 1M tokens (input, output). These are ESTIMATES for budgeting only;
# provider billing is authoritative. Unknown models fall back to DEFAULT_PRICE.
MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "openai": {
        "label": "OpenAI",
        "models": {
            "gpt-5": (1.25, 10.0),
            "gpt-5-mini": (0.25, 2.0),
            "gpt-4.1": (2.0, 8.0),
            "gpt-4.1-mini": (0.40, 1.60),
        },
        "pattern": r"^(gpt-|o\d|chatgpt-)",
        "temperature": True,
        "setup": "Create a key at https://platform.openai.com/api-keys and add it under AI providers.",
    },
    "anthropic": {
        "label": "Anthropic",
        "models": {
            "claude-opus-5-5": (4.0, 20.0),
            "claude-sonnet-5-5": (2.0, 10.0),
            "claude-haiku-5-5": (0.10, 0.50),
        },
        "pattern": r"^claude-",
        "temperature": False,  # current Claude models reject sampling parameters
        "setup": "Create a key at https://console.anthropic.com/settings/keys and add it under AI providers.",
    },
    "gemini": {
        "label": "Google Gemini",
        "models": {"gemini-2.5-pro": (1.25, 10.0), "gemini-2.5-flash": (0.30, 2.50)},
        "pattern": r"^gemini-",
        "temperature": True,
        "setup": "Create a key at https://aistudio.google.com/app/apikey and add it under AI providers.",
    },
    "simulated": {
        "label": "Simulated (offline, deterministic - not a real AI model)",
        "models": {"simulated-echo": (0.0, 0.0)},
        "pattern": r"^simulated-",
        "temperature": False,
        "setup": "Built in. Produces deterministic placeholder output for testing workflows without API keys.",
    },
}
DEFAULT_PRICE = (5.0, 15.0)
_MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{1,119}$")
PROVIDERS = ("openai", "anthropic", "gemini", "simulated")


class ProviderError(Exception):
    def __init__(self, message: str, *, transient: bool = False, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.transient = transient
        self.status_code = status_code


class ProviderNotConfiguredError(ProviderError):
    pass


def validate_model(provider: str, model: str) -> None:
    spec = MODEL_CATALOG.get(provider)
    if spec is None:
        raise ValueError(f"Unknown AI provider {provider!r}")
    if provider == "simulated" and not get_settings().simulated_provider_enabled:
        raise ValueError("The simulated provider is disabled on this server.")
    if not _MODEL_NAME.match(model) or not re.match(spec["pattern"], model):
        raise ValueError(f"Model {model!r} does not look like a {spec['label']} model")


def supports_temperature(provider: str) -> bool:
    return bool(MODEL_CATALOG.get(provider, {}).get("temperature"))


def estimate_cost(provider: str, model: str, input_tokens: int, output_tokens: int) -> tuple[float, bool]:
    """Return (estimated USD, price_known)."""
    models = MODEL_CATALOG.get(provider, {}).get("models", {})
    price = models.get(model)
    known = price is not None
    if price is None:
        # Match dated/variant names such as "gpt-5-mini-2025-08-07".
        for name, p in sorted(models.items(), key=lambda kv: -len(kv[0])):
            if model.startswith(name):
                price, known = p, True
                break
    pin, pout = price or DEFAULT_PRICE
    return round((input_tokens * pin + output_tokens * pout) / 1_000_000, 6), known


# --------------------------------------------------------------------------- neutral types


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Message:
    role: str  # user | assistant | tool
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None
    is_error: bool = False
    raw: Any = None  # provider-native assistant content, replayed unchanged to the same provider


@dataclass
class LLMRequest:
    system: str
    messages: list[Message]
    tools: list[ToolSpec] = field(default_factory=list)
    max_tokens: int = 1024
    temperature: float | None = None
    json_mode: bool = False
    output_schema: dict[str, Any] | None = None  # used by the simulated provider to shape placeholders


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str = ""
    raw_assistant: Any = None


class ChatModel(Protocol):
    provider: str
    model: str

    def complete(self, request: LLMRequest, timeout: float | None = None) -> LLMResponse: ...


# --------------------------------------------------------------------------- HTTP helpers

_transport: httpx.BaseTransport | None = None  # tests inject httpx.MockTransport here
_sleep: Callable[[float], None] = time.sleep


def set_transport(transport: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = transport


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "[REDACTED]") if secret else text


def _post_json(
    provider: str, url: str, headers: dict[str, str], body: dict[str, Any], secret: str, timeout: float | None
) -> dict[str, Any]:
    limit = min(timeout or get_settings().provider_timeout_seconds, get_settings().provider_timeout_seconds)
    attempts = 2
    last: ProviderError | None = None
    for attempt in range(attempts):
        try:
            with httpx.Client(timeout=limit, transport=_transport) as client:
                response = client.post(url, headers=headers, json=body)
        except httpx.TimeoutException:
            last = ProviderError(f"{provider} request timed out", transient=True)
        except httpx.HTTPError as exc:
            last = ProviderError(f"{provider} connection error: {type(exc).__name__}", transient=True)
        else:
            if response.status_code < 400:
                try:
                    data: dict[str, Any] = response.json()
                except ValueError as exc:
                    raise ProviderError(f"{provider} returned invalid JSON") from exc
                return data
            detail = _redact(_error_detail(response), secret)
            transient = response.status_code in (408, 409, 429) or response.status_code >= 500
            last = ProviderError(
                f"{provider} API error {response.status_code}: {detail}",
                transient=transient,
                status_code=response.status_code,
            )
            if not transient:
                raise last
        if attempt < attempts - 1:
            _sleep(1.0)
    assert last is not None
    raise last


def _error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:200]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message", ""))[:300]
    if isinstance(err, str):
        return err[:300]
    return str(data)[:200]


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {"__invalid_json__": str(raw)[:500]}
    return value if isinstance(value, dict) else {"value": value}


# --------------------------------------------------------------------------- adapters


class OpenAIChat:
    provider = "openai"
    url = "https://api.openai.com/v1/chat/completions"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model = api_key, model

    def _messages(self, request: LLMRequest) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": request.system}]
        for m in request.messages:
            if m.role == "tool":
                out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
            elif m.role == "assistant" and m.tool_calls:
                out.append(
                    {
                        "role": "assistant",
                        "content": m.content or None,
                        "tool_calls": [
                            {
                                "id": c.id,
                                "type": "function",
                                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                            }
                            for c in m.tool_calls
                        ],
                    }
                )
            else:
                out.append({"role": m.role, "content": m.content})
        return out

    def complete(self, request: LLMRequest, timeout: float | None = None) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages(request),
            "max_completion_tokens": request.max_tokens,
        }
        reasoning = bool(re.match(r"^(o\d|gpt-5)", self.model))
        if reasoning:
            body["max_completion_tokens"] = request.max_tokens + 4000  # room for hidden reasoning
        if request.temperature is not None and not reasoning:
            body["temperature"] = request.temperature
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
                }
                for t in request.tools
            ]
        elif request.json_mode:
            body["response_format"] = {"type": "json_object"}
        data = _post_json(
            "OpenAI", self.url, {"Authorization": f"Bearer {self.api_key}"}, body, self.api_key, timeout
        )
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("OpenAI returned no choices")
        msg = choices[0].get("message") or {}
        calls = [
            ToolCall(
                id=str(c.get("id") or uuid.uuid4().hex),
                name=str((c.get("function") or {}).get("name", "")),
                arguments=_parse_args((c.get("function") or {}).get("arguments")),
            )
            for c in msg.get("tool_calls") or []
        ]
        usage = data.get("usage") or {}
        return LLMResponse(
            text=msg.get("content") or "",
            tool_calls=calls,
            provider=self.provider,
            model=str(data.get("model") or self.model),
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            stop_reason=str(choices[0].get("finish_reason") or ""),
        )


class AnthropicChat:
    provider = "anthropic"
    url = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model = api_key, model

    def _messages(self, request: LLMRequest) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        pending_results: list[dict[str, Any]] = []
        for m in request.messages:
            if m.role == "tool":
                pending_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": m.tool_call_id,
                        "content": m.content,
                        "is_error": m.is_error,
                    }
                )
                continue
            if pending_results:  # all results for one assistant turn go in a single user message
                out.append({"role": "user", "content": pending_results})
                pending_results = []
            if m.role == "assistant":
                if m.raw is not None:
                    out.append({"role": "assistant", "content": m.raw})  # replay blocks unchanged
                else:
                    blocks: list[dict[str, Any]] = []
                    if m.content:
                        blocks.append({"type": "text", "text": m.content})
                    blocks.extend(
                        {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                        for c in m.tool_calls
                    )
                    out.append({"role": "assistant", "content": blocks or m.content})
            else:
                out.append({"role": "user", "content": m.content})
        if pending_results:
            out.append({"role": "user", "content": pending_results})
        return out

    def complete(self, request: LLMRequest, timeout: float | None = None) -> LLMResponse:
        system = request.system
        if request.json_mode:
            system += "\n\nRespond with a single valid JSON object and nothing else."
        body: dict[str, Any] = {
            "model": self.model,
            # Current Claude models think adaptively; leave room for that on top of the visible answer.
            "max_tokens": request.max_tokens + 4000,
            "system": system,
            "messages": self._messages(request),
        }
        if request.tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in request.tools
            ]
            body["tool_choice"] = {"type": "auto"}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        data = _post_json("Anthropic", self.url, headers, body, self.api_key, timeout)
        stop = str(data.get("stop_reason") or "")
        content = data.get("content") or []
        if stop == "refusal":
            raise ProviderError("Anthropic declined this request (refusal).")
        text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
        calls = [
            ToolCall(id=str(b.get("id")), name=str(b.get("name", "")), arguments=_parse_args(b.get("input")))
            for b in content
            if b.get("type") == "tool_use"
        ]
        usage = data.get("usage") or {}
        return LLMResponse(
            text=text,
            tool_calls=calls,
            provider=self.provider,
            model=str(data.get("model") or self.model),
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            stop_reason=stop,
            raw_assistant=content,
        )


class GeminiChat:
    provider = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model = api_key, model

    def _contents(self, request: LLMRequest) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        for m in request.messages:
            if m.role == "tool":
                pending.append(
                    {"functionResponse": {"name": m.tool_name or "tool", "response": {"result": m.content}}}
                )
                continue
            if pending:
                out.append({"role": "user", "parts": pending})
                pending = []
            if m.role == "assistant":
                if m.raw is not None:
                    out.append({"role": "model", "parts": m.raw})
                    continue
                parts: list[dict[str, Any]] = [{"text": m.content}] if m.content else []
                parts.extend({"functionCall": {"name": c.name, "args": c.arguments}} for c in m.tool_calls)
                out.append({"role": "model", "parts": parts or [{"text": ""}]})
            else:
                out.append({"role": "user", "parts": [{"text": m.content}]})
        if pending:
            out.append({"role": "user", "parts": pending})
        return out

    def complete(self, request: LLMRequest, timeout: float | None = None) -> LLMResponse:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        config: dict[str, Any] = {"maxOutputTokens": request.max_tokens + 2000}
        if request.temperature is not None:
            config["temperature"] = request.temperature
        if request.json_mode and not request.tools:
            config["responseMimeType"] = "application/json"
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": request.system}]},
            "contents": self._contents(request),
            "generationConfig": config,
        }
        if request.tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {"name": t.name, "description": t.description, "parameters": t.parameters}
                        for t in request.tools
                    ]
                }
            ]
        data = _post_json("Gemini", url, {"x-goog-api-key": self.api_key}, body, self.api_key, timeout)
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise ProviderError(f"Gemini returned no answer ({reason})")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        calls = [
            ToolCall(
                id=uuid.uuid4().hex,
                name=str(p["functionCall"].get("name", "")),
                arguments=_parse_args(p["functionCall"].get("args")),
            )
            for p in parts
            if "functionCall" in p
        ]
        usage = data.get("usageMetadata") or {}
        return LLMResponse(
            text=text,
            tool_calls=calls,
            provider=self.provider,
            model=self.model,
            input_tokens=int(usage.get("promptTokenCount") or 0),
            output_tokens=int(usage.get("candidatesTokenCount") or 0)
            + int(usage.get("thoughtsTokenCount") or 0),
            stop_reason=str(candidates[0].get("finishReason") or ""),
            raw_assistant=parts,
        )


def _placeholder_for(spec: Any, digest: str) -> Any:
    kind = spec.get("type") if isinstance(spec, dict) else None
    if kind in ("number", "integer"):
        return 0
    if kind == "boolean":
        return False
    if kind == "array":
        return []
    if kind == "object":
        return {}
    return f"[simulated {digest}]"


class SimulatedChat:
    """Deterministic offline provider. It does NOT reason; it produces a labelled placeholder derived
    from the input so workflows can be built and tested without paid API calls."""

    provider = "simulated"

    def __init__(self, model: str = "simulated-echo") -> None:
        self.model = model

    def complete(self, request: LLMRequest, timeout: float | None = None) -> LLMResponse:
        last_user = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        digest = hashlib.sha256(last_user.encode("utf-8")).hexdigest()[:8]
        words = re.findall(r"[A-Za-z][A-Za-z'-]{3,}", last_user)
        keywords = list(dict.fromkeys(w.lower() for w in words))[:8]
        preview = " ".join(last_user.split())[:280]
        if request.json_mode:
            placeholder: dict[str, Any] = {
                "simulated": True,
                "summary": f"[simulated output {digest}] {preview[:160]}",
                "keywords": keywords,
                "notes": "Deterministic placeholder from the simulated provider; no AI model was called.",
            }
            props = (request.output_schema or {}).get("properties")
            if isinstance(props, dict):
                for name, spec in props.items():
                    placeholder.setdefault(str(name), _placeholder_for(spec, digest))
            text = json.dumps(placeholder)
        else:
            text = (
                f"[Simulated output {digest} - no AI model was called]\n"
                f"Input preview: {preview}\nKeywords: {', '.join(keywords) or 'none'}"
            )
        tokens_in = sum(len(m.content) for m in request.messages) // 4 + len(request.system) // 4
        return LLMResponse(
            text=text,
            tool_calls=[],
            provider=self.provider,
            model=self.model,
            input_tokens=tokens_in,
            output_tokens=len(text) // 4,
            stop_reason="end_turn",
        )


# --------------------------------------------------------------------------- credential resolution

PROVIDER_CREDENTIAL_KIND = {"openai": "openai", "anthropic": "anthropic", "gemini": "gemini"}


def _env_key(provider: str) -> str | None:
    s = get_settings()
    return {"openai": s.openai_api_key, "anthropic": s.anthropic_api_key, "gemini": s.gemini_api_key}.get(
        provider
    )


def resolve_api_key(db: Session, workspace_id: uuid.UUID, provider: str) -> tuple[str | None, str | None]:
    """Return (key, source) where source is 'workspace', 'platform' or None. Workspace-scoped only."""
    kind = PROVIDER_CREDENTIAL_KIND.get(provider)
    if kind is None:
        return None, None
    cred = db.scalar(
        select(Credential)
        .where(Credential.workspace_id == workspace_id, Credential.kind == kind)
        .order_by(Credential.updated_at.desc())
        .limit(1)
    )
    if cred is not None:
        key = decrypt_secret(cred.encrypted_value)
        if key:
            return key, "workspace"
        log.warning("Stored %s credential for workspace %s cannot be decrypted", provider, workspace_id)
    if get_settings().platform_ai_keys_enabled:
        key = _env_key(provider)
        if key:
            return key, "platform"
    return None, None


# Tests replace this factory to inject scripted fake models.
ModelFactory = Callable[[str, str, str | None], ChatModel]


def _default_factory(provider: str, model: str, key: str | None) -> ChatModel:
    if provider == "simulated":
        return SimulatedChat(model)
    assert key is not None
    if provider == "openai":
        return OpenAIChat(key, model)
    if provider == "anthropic":
        return AnthropicChat(key, model)
    return GeminiChat(key, model)


model_factory: ModelFactory = _default_factory


def build_model(
    db: Session, workspace_id: uuid.UUID, provider: str, model: str
) -> tuple[ChatModel, str | None]:
    """Return (model, secret_used). The secret is returned only so callers can register it for redaction."""
    validate_model(provider, model)
    if provider == "simulated":
        if not get_settings().simulated_provider_enabled:
            raise ProviderNotConfiguredError("The simulated provider is disabled on this server.")
        return model_factory(provider, model, None), None
    key, _ = resolve_api_key(db, workspace_id, provider)
    if not key:
        raise ProviderNotConfiguredError(
            f"AI provider '{MODEL_CATALOG[provider]['label']}' is not configured for this workspace. "
            f"{MODEL_CATALOG[provider]['setup']}"
        )
    return model_factory(provider, model, key), key


def provider_status(db: Session, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    out = []
    source: str | None
    for name in PROVIDERS:
        spec = MODEL_CATALOG[name]
        if name == "simulated":
            available, source = get_settings().simulated_provider_enabled, "built-in"
        else:
            key, source = resolve_api_key(db, workspace_id, name)
            available = bool(key)
        out.append(
            {
                "provider": name,
                "label": spec["label"],
                "available": available,
                "source": source,
                "models": [
                    {"id": m, "input_per_million": p[0], "output_per_million": p[1]}
                    for m, p in spec["models"].items()
                ],
                "supports_temperature": spec["temperature"],
                "setup": spec["setup"],
            }
        )
    return out
