"""Editable agent templates and example workflows.

Example workflows are clearly marked (``template_key``) and are copied into the workspace on use, so
users can freely duplicate and customise them. Templates reference agents by template key; missing
agents are created from the agent templates when a workflow template is used.
"""

from __future__ import annotations

import copy
from typing import Any

from app.config import get_settings

DEFAULT_MODELS = {
    "openai": "gpt-5-mini",
    "anthropic": "claude-opus-5-5",
    "gemini": "gemini-2.5-flash",
    "simulated": "simulated-echo",
}

AGENT_TEMPLATES: dict[str, dict[str, Any]] = {
    "research": {
        "name": "Research Agent",
        "description": "Collects information through approved tools and returns structured findings.",
        "role": "Researcher",
        "instructions": "Research the question using only the tools available to you. Return JSON with "
        "'findings' (list of {claim, source}), 'open_questions' (list) and 'confidence' (low|medium|high). "
        "Never invent sources; if you could not verify something, say so.",
        "tools": ["knowledge_search", "web_search", "http_get"],
        "memory_mode": "run",
        "output_format": "json",
        "output_schema": {
            "type": "object",
            "required": ["findings"],
            "properties": {
                "findings": {"type": "array"},
                "open_questions": {"type": "array"},
                "confidence": {"type": "string"},
            },
        },
        "max_iterations": 6,
    },
    "analyst": {
        "name": "Data Analyst",
        "description": "Identifies key points, patterns and contradictions in structured input.",
        "role": "Analyst",
        "instructions": "Analyse the provided data. Return JSON with 'key_points' (list), 'contradictions' (list), "
        "'metrics' (object) and 'summary' (string). Use the calculator for arithmetic.",
        "tools": ["calculator", "data_parser"],
        "memory_mode": "run",
        "output_format": "json",
        "output_schema": {
            "type": "object",
            "required": ["key_points", "summary"],
            "properties": {
                "key_points": {"type": "array"},
                "contradictions": {"type": "array"},
                "summary": {"type": "string"},
            },
        },
        "max_iterations": 4,
    },
    "writer": {
        "name": "Writing Agent",
        "description": "Turns analysis into a clear, well-structured report.",
        "role": "Technical writer",
        "instructions": "Write a concise report in Markdown from the analysis you are given. Use headings, "
        "short paragraphs and bullet points. Only state claims that are supported by the input.",
        "tools": [],
        "memory_mode": "run",
        "output_format": "text",
        "max_iterations": 2,
    },
    "code_review": {
        "name": "Code Review Agent",
        "description": "Reviews code for bugs, security issues and readability.",
        "role": "Senior code reviewer",
        "instructions": "Review the code you are given. Return JSON with 'issues' (list of {severity, line, "
        "description, suggestion}) and 'summary'. Severity is one of critical, major, minor. Do not execute code.",
        "tools": ["text_tools"],
        "memory_mode": "none",
        "output_format": "json",
        "output_schema": {
            "type": "object",
            "required": ["issues", "summary"],
            "properties": {"issues": {"type": "array"}, "summary": {"type": "string"}},
        },
        "max_iterations": 3,
    },
    "support": {
        "name": "Customer Support Agent",
        "description": "Drafts accurate, polite replies grounded in saved workspace knowledge.",
        "role": "Customer support specialist",
        "instructions": "Draft a reply to the customer using saved workspace knowledge. If the knowledge does not "
        "cover the question, say that a human will follow up. Never promise refunds or make commitments.",
        "tools": ["knowledge_search"],
        "memory_mode": "conversation",
        "output_format": "text",
        "max_iterations": 4,
    },
    "planner": {
        "name": "Planning Agent",
        "description": "Breaks a goal into an ordered, checkable plan.",
        "role": "Planner",
        "instructions": "Produce a plan as JSON: 'goal', 'steps' (list of {step, owner, done_when}) and 'risks'. "
        "Keep steps concrete and verifiable.",
        "tools": ["datetime"],
        "memory_mode": "none",
        "output_format": "json",
        "output_schema": {
            "type": "object",
            "required": ["steps"],
            "properties": {
                "goal": {"type": "string"},
                "steps": {"type": "array"},
                "risks": {"type": "array"},
            },
        },
        "max_iterations": 3,
    },
    "summariser": {
        "name": "Summarisation Agent",
        "description": "Summarises long documents into key points.",
        "role": "Summariser",
        "instructions": "Summarise the document in at most 8 bullet points followed by a one-sentence takeaway. "
        "Preserve numbers and names exactly.",
        "tools": ["text_tools"],
        "memory_mode": "none",
        "output_format": "text",
        "max_iterations": 2,
    },
    "reviewer": {
        "name": "Review Agent",
        "description": "Checks completeness, formatting and unsupported claims.",
        "role": "Editor and fact checker",
        "instructions": "Review the report against the source analysis. Return JSON with 'ready' (boolean), "
        "'issues' (list of strings) and 'unsupported_claims' (list). 'ready' is true only if there are no "
        "unsupported claims and the report is complete.",
        "tools": [],
        "memory_mode": "run",
        "output_format": "json",
        "output_schema": {
            "type": "object",
            "required": ["ready", "issues"],
            "properties": {
                "ready": {"type": "boolean"},
                "issues": {"type": "array"},
                "unsupported_claims": {"type": "array"},
            },
        },
        "max_iterations": 3,
    },
}

# The 7 templates the product lists, plus the reviewer used by example workflows.
PUBLIC_AGENT_TEMPLATES = [
    "research",
    "analyst",
    "writer",
    "code_review",
    "support",
    "planner",
    "summariser",
    "reviewer",
]


def agent_template_payload(key: str, provider: str | None = None) -> dict[str, Any]:
    t = copy.deepcopy(AGENT_TEMPLATES[key])
    provider = provider or get_settings().default_ai_provider
    if provider == "simulated" and not get_settings().simulated_provider_enabled:
        provider = "openai"
    return {
        "name": t["name"],
        "description": t["description"],
        "role": t["role"],
        "instructions": t["instructions"],
        "provider": provider,
        "model": DEFAULT_MODELS[provider],
        "temperature": None,
        "max_output_tokens": 1500,
        "max_execution_seconds": 180,
        "max_iterations": t.get("max_iterations", 4),
        "tools": t["tools"],
        "memory_mode": t["memory_mode"],
        "memory_settings": {},
        "output_format": t["output_format"],
        "output_schema": t.get("output_schema", {}),
        "template_key": key,
    }


# --------------------------------------------------------------------------- workflow templates


def _n(nid: str, ntype: str, label: str, x: float, y: float, **config: Any) -> dict[str, Any]:
    # Templates are laid out on a 120px grid; spread it so nodes with summaries never overlap.
    position = {"x": round(250 + (x - 250) * 1.4), "y": round(y * 1.3)}
    return {"id": nid, "type": ntype, "label": label, "position": position, "config": config}


def _e(src: str, tgt: str, handle: str | None = None) -> dict[str, Any]:
    edge: dict[str, Any] = {"id": f"{src}-{tgt}", "source": src, "target": tgt}
    if handle:
        edge["sourceHandle"] = handle
    return edge


def _agent(nid: str, label: str, key: str, prompt: str, x: float, y: float) -> dict[str, Any]:
    return _n(nid, "agent", label, x, y, agent_id=f"@agent:{key}", prompt=prompt, retries=1)


WORKFLOW_TEMPLATES: dict[str, dict[str, Any]] = {
    "research_report": {
        "name": "Research and report generation",
        "description": "Research -> analysis -> writing -> review, with a quality gate before the final report.",
        "agents": ["research", "analyst", "writer", "reviewer"],
        "sample_input": {
            "question": "What are the main trade-offs between heat pumps and gas boilers for home heating?"
        },
        "graph": {
            "nodes": [
                _n(
                    "start",
                    "start",
                    "Start",
                    250,
                    0,
                    fields=[{"name": "question", "type": "string", "required": True}],
                ),
                _agent(
                    "research",
                    "Research",
                    "research",
                    "Research this question: {{ input.question }}",
                    250,
                    120,
                ),
                _agent(
                    "analysis",
                    "Analysis",
                    "analyst",
                    "Analyse these findings:\n{{ nodes.research.output }}",
                    250,
                    240,
                ),
                _agent(
                    "write",
                    "Write report",
                    "writer",
                    "Question: {{ input.question }}\nWrite a report from this analysis:\n{{ nodes.analysis.output }}",
                    250,
                    360,
                ),
                _agent(
                    "review",
                    "Review",
                    "reviewer",
                    "Analysis:\n{{ nodes.analysis.output }}\n\nReport to review:\n{{ nodes.write.output }}",
                    250,
                    480,
                ),
                _n(
                    "gate",
                    "condition",
                    "Ready?",
                    250,
                    600,
                    mode="all",
                    rules=[{"left": "{{ nodes.review.output.ready }}", "operator": "is_true", "right": ""}],
                ),
                _n(
                    "final",
                    "output",
                    "Final report",
                    100,
                    720,
                    key="report",
                    value="{{ nodes.write.output }}",
                ),
                _n(
                    "flagged",
                    "output",
                    "Report with issues",
                    400,
                    720,
                    key="report_with_issues",
                    value="{{ nodes.write.output }}\n\nReviewer issues: {{ nodes.review.output.issues }}",
                ),
                _n("end", "end", "End", 250, 840),
            ],
            "edges": [
                _e("start", "research"),
                _e("research", "analysis"),
                _e("analysis", "write"),
                _e("write", "review"),
                _e("review", "gate"),
                _e("gate", "final", "true"),
                _e("gate", "flagged", "false"),
                _e("final", "end"),
                _e("flagged", "end"),
            ],
        },
    },
    "document_summary": {
        "name": "Document summarisation",
        "description": "Cleans and truncates a document, then summarises it.",
        "agents": ["summariser"],
        "sample_input": {
            "document": "Quarterly operations review. Revenue grew 12% to 4.1M EUR while support tickets fell 8%. The onboarding redesign shipped in May and cut setup time from 3 days to 1 day. Risks: two enterprise renewals are pending and hiring for the data team is behind plan."
        },
        "graph": {
            "nodes": [
                _n(
                    "start",
                    "start",
                    "Start",
                    250,
                    0,
                    fields=[{"name": "document", "type": "string", "required": True}],
                ),
                _n(
                    "clean",
                    "transform",
                    "Collapse whitespace",
                    250,
                    120,
                    operation="trim",
                    input="{{ input.document }}",
                    collapse_whitespace=True,
                ),
                _n(
                    "trim",
                    "transform",
                    "Truncate",
                    250,
                    240,
                    operation="truncate",
                    input="{{ nodes.clean.output }}",
                    length=20000,
                ),
                _agent(
                    "summary",
                    "Summarise",
                    "summariser",
                    "Summarise this document:\n{{ nodes.trim.output }}",
                    250,
                    360,
                ),
                _n("out", "output", "Summary", 250, 480, key="summary", value="{{ nodes.summary.output }}"),
                _n("end", "end", "End", 250, 600),
            ],
            "edges": [
                _e("start", "clean"),
                _e("clean", "trim"),
                _e("trim", "summary"),
                _e("summary", "out"),
                _e("out", "end"),
            ],
        },
    },
    "feedback_analysis": {
        "name": "Customer feedback analysis",
        "description": "Parses CSV feedback, analyses it, and asks a human before sending an alert on negative trends.",
        "agents": ["analyst"],
        "sample_input": {
            "feedback_csv": "customer,rating,comment\nAcme,2,Setup was confusing and support was slow\nGlobex,5,Great product and fast onboarding\nInitech,3,Reports are useful but exports keep failing\nUmbrella,1,Billing error charged us twice"
        },
        "graph": {
            "nodes": [
                _n(
                    "start",
                    "start",
                    "Start",
                    250,
                    0,
                    fields=[{"name": "feedback_csv", "type": "string", "required": True}],
                ),
                _n("parse", "parser", "Parse CSV", 250, 120, format="csv", input="{{ input.feedback_csv }}"),
                _agent(
                    "analyse",
                    "Analyse feedback",
                    "analyst",
                    "Analyse this customer feedback:\n{{ nodes.parse.output.data }}",
                    250,
                    240,
                ),
                _n(
                    "score",
                    "llm",
                    "Score negativity",
                    250,
                    360,
                    provider="@default_provider",
                    model="@default_model",
                    output_format="json",
                    output_schema={
                        "type": "object",
                        "required": ["negative_share"],
                        "properties": {"negative_share": {"type": "number"}},
                    },
                    max_tokens=300,
                    system="Return JSON with negative_share: the fraction (0-1) of feedback rows that are negative.",
                    prompt="Feedback rows:\n{{ nodes.parse.output.data }}",
                    retries=1,
                ),
                _n(
                    "check",
                    "condition",
                    "Negative share > 30%?",
                    250,
                    480,
                    mode="all",
                    rules=[
                        {
                            "left": "{{ nodes.score.output.negative_share }}",
                            "operator": "greater_than",
                            "right": "0.3",
                        }
                    ],
                ),
                _n(
                    "approve",
                    "approval",
                    "Approve alert",
                    100,
                    600,
                    action_type="send_message",
                    title="Send negative-feedback alert",
                    description="Feedback analysis found a high share of negative feedback.",
                    proposed_action={
                        "channel": "team alert",
                        "message": "{{ nodes.analyse.output.summary }}",
                    },
                    expected_effects="An alert message is recorded as the workflow output for the team.",
                    expires_hours=24,
                ),
                _n(
                    "alert",
                    "output",
                    "Alert",
                    100,
                    720,
                    key="alert",
                    value="{{ nodes.approve.output.proposed_action }}",
                ),
                _n("report", "output", "Report", 400, 600, key="report", value="{{ nodes.analyse.output }}"),
                _n("end", "end", "End", 250, 840),
            ],
            "edges": [
                _e("start", "parse"),
                _e("parse", "analyse"),
                _e("analyse", "score"),
                _e("score", "check"),
                _e("check", "approve", "true"),
                _e("check", "report", "false"),
                _e("approve", "alert", "approved"),
                _e("approve", "end", "rejected"),
                _e("alert", "end"),
                _e("report", "end"),
            ],
        },
    },
    "content_review": {
        "name": "Content creation and review",
        "description": "Drafts content, reviews it, and requires human approval before it is published.",
        "agents": ["writer", "reviewer"],
        "sample_input": {
            "topic": "How small teams can automate weekly reporting",
            "audience": "operations managers",
        },
        "graph": {
            "nodes": [
                _n(
                    "start",
                    "start",
                    "Start",
                    250,
                    0,
                    fields=[
                        {"name": "topic", "type": "string", "required": True},
                        {"name": "audience", "type": "string", "required": False},
                    ],
                ),
                _agent(
                    "draft",
                    "Draft",
                    "writer",
                    "Write a short article about {{ input.topic }} for {{ input.audience }}.",
                    250,
                    120,
                ),
                _agent(
                    "review",
                    "Review",
                    "reviewer",
                    "Source brief: {{ input.topic }}\n\nReview this draft:\n{{ nodes.draft.output }}",
                    250,
                    240,
                ),
                _n(
                    "approve",
                    "approval",
                    "Approve publication",
                    250,
                    360,
                    action_type="publish_content",
                    title="Publish article",
                    description="Reviewer notes: {{ nodes.review.output.issues }}",
                    proposed_action={"content": "{{ nodes.draft.output }}"},
                    expected_effects="The article is marked as approved for publication in the run output.",
                    expires_hours=48,
                ),
                _n(
                    "publish",
                    "output",
                    "Approved content",
                    100,
                    480,
                    key="approved_content",
                    value="{{ nodes.draft.output }}",
                ),
                _n("end", "end", "End", 250, 600),
            ],
            "edges": [
                _e("start", "draft"),
                _e("draft", "review"),
                _e("review", "approve"),
                _e("approve", "publish", "approved"),
                _e("approve", "end", "rejected"),
                _e("publish", "end"),
            ],
        },
    },
    "data_extraction": {
        "name": "Data extraction and validation",
        "description": "Extracts structured fields from text with an LLM, validates them, and branches on validity.",
        "agents": [],
        "sample_input": {
            "text": "Invoice INV-2026-0412 from Northwind Supplies, issued 3 November 2026, total 1,284.50 EUR, due within 30 days."
        },
        "graph": {
            "nodes": [
                _n(
                    "start",
                    "start",
                    "Start",
                    250,
                    0,
                    fields=[{"name": "text", "type": "string", "required": True}],
                ),
                _n(
                    "extract",
                    "llm",
                    "Extract fields",
                    250,
                    120,
                    provider="@default_provider",
                    model="@default_model",
                    output_format="json",
                    max_tokens=800,
                    system="Extract invoice data as JSON with keys: vendor (string), total (number), currency (string), date (string).",
                    prompt="Extract the fields from this text:\n{{ input.text }}",
                    retries=1,
                ),
                _n(
                    "validate",
                    "parser",
                    "Validate",
                    250,
                    240,
                    format="json",
                    input="{{ nodes.extract.output }}",
                    fail_on_invalid=False,
                    validate=[
                        {"path": "vendor", "type": "string", "required": True},
                        {"path": "total", "type": "number", "required": True},
                    ],
                ),
                _n(
                    "ok",
                    "condition",
                    "Valid?",
                    250,
                    360,
                    mode="all",
                    rules=[{"left": "{{ nodes.validate.output.valid }}", "operator": "is_true", "right": ""}],
                ),
                _n(
                    "good",
                    "output",
                    "Extracted data",
                    100,
                    480,
                    key="data",
                    value="{{ nodes.validate.output.data }}",
                ),
                _n(
                    "bad",
                    "output",
                    "Validation errors",
                    400,
                    480,
                    key="errors",
                    value="{{ nodes.validate.output.errors }}",
                ),
                _n("end", "end", "End", 250, 600),
            ],
            "edges": [
                _e("start", "extract"),
                _e("extract", "validate"),
                _e("validate", "ok"),
                _e("ok", "good", "true"),
                _e("ok", "bad", "false"),
                _e("good", "end"),
                _e("bad", "end"),
            ],
        },
    },
    "business_analysis": {
        "name": "Multi-agent business analysis",
        "description": "Planner, researcher, analyst, writer and reviewer collaborate on a business question.",
        "agents": ["planner", "research", "analyst", "writer", "reviewer"],
        "sample_input": {
            "company": "A regional bike-repair chain with 6 shops",
            "question": "Should we launch a subscription maintenance plan?",
        },
        "graph": {
            "nodes": [
                _n(
                    "start",
                    "start",
                    "Start",
                    250,
                    0,
                    fields=[
                        {"name": "company", "type": "string", "required": True},
                        {"name": "question", "type": "string", "required": True},
                    ],
                ),
                _agent(
                    "plan",
                    "Plan",
                    "planner",
                    "Plan an analysis of {{ input.company }}: {{ input.question }}",
                    250,
                    120,
                ),
                _agent(
                    "research",
                    "Research",
                    "research",
                    "Follow this plan and collect findings:\n{{ nodes.plan.output }}",
                    250,
                    240,
                ),
                _agent(
                    "analyse",
                    "Analyse",
                    "analyst",
                    "Analyse the findings:\n{{ nodes.research.output }}",
                    250,
                    360,
                ),
                _agent(
                    "write",
                    "Write",
                    "writer",
                    "Write an executive brief answering '{{ input.question }}' from:\n{{ nodes.analyse.output }}",
                    250,
                    480,
                ),
                _agent(
                    "review",
                    "Review",
                    "reviewer",
                    "Analysis:\n{{ nodes.analyse.output }}\n\nBrief:\n{{ nodes.write.output }}",
                    250,
                    600,
                ),
                _n("out", "output", "Brief", 250, 720, key="brief", value="{{ nodes.write.output }}"),
                _n(
                    "review_out",
                    "output",
                    "Review notes",
                    450,
                    720,
                    key="review",
                    value="{{ nodes.review.output }}",
                ),
                _n("end", "end", "End", 250, 840),
            ],
            "edges": [
                _e("start", "plan"),
                _e("plan", "research"),
                _e("research", "analyse"),
                _e("analyse", "write"),
                _e("write", "review"),
                _e("review", "out"),
                _e("review", "review_out"),
                _e("out", "end"),
                _e("review_out", "end"),
            ],
        },
    },
}


def materialise_graph(template_key: str, agent_ids: dict[str, str], provider: str) -> dict[str, Any]:
    graph = copy.deepcopy(WORKFLOW_TEMPLATES[template_key]["graph"])
    for node in graph["nodes"]:
        cfg = node["config"]
        aid = cfg.get("agent_id")
        if isinstance(aid, str) and aid.startswith("@agent:"):
            cfg["agent_id"] = agent_ids[aid.split(":", 1)[1]]
        if cfg.get("provider") == "@default_provider":
            cfg["provider"] = provider
        if cfg.get("model") == "@default_model":
            cfg["model"] = DEFAULT_MODELS[provider]
    return graph
