import type { Meta } from "@/lib/types";

export const META: Meta = {
  node_types: [
    { type: "start", label: "Start", category: "flow", handles: [null], description: "Entry point." },
    { type: "end", label: "End", category: "flow", handles: [], description: "Finishes the run." },
    { type: "llm", label: "LLM Call", category: "ai", handles: [null], description: "Single model call." },
    { type: "condition", label: "Conditional Branch", category: "flow", handles: ["true", "false"], description: "Routes." },
    { type: "http", label: "HTTP Request", category: "integration", handles: [null], description: "SSRF-protected request." },
    { type: "approval", label: "Human Approval", category: "human", handles: ["approved", "rejected"], description: "Pauses." },
  ],
  tools: [],
  providers: [
    { provider: "openai", label: "OpenAI", models: ["gpt-4.1-mini"], temperature: true },
    { provider: "simulated", label: "Simulated", models: ["simulated-basic"], temperature: true },
  ],
  memory_modes: ["none", "conversation", "run", "workspace"],
  condition_operators: ["equals", "is_empty", "greater_than"],
  transform_operations: ["template", "uppercase"],
  approval_actions: ["send_message", "custom"],
  http_methods: ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
  limits: { max_steps: 200 },
  default_provider: "simulated",
};
