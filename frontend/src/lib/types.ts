export type Role = "owner" | "admin" | "builder" | "operator" | "viewer";

export interface User {
  id: string;
  email: string;
  full_name: string;
  last_workspace_id: string | null;
  created_at: string;
}

export interface WorkspaceLimits {
  monthly_token_limit: number;
  monthly_cost_limit_usd: number;
  daily_execution_limit: number;
  max_concurrent_executions: number;
  default_max_steps: number;
  default_max_duration_seconds: number;
  default_max_ai_requests: number;
  default_max_tokens_per_execution: number;
  memory_retention_days: number;
}

export interface Workspace {
  id: string;
  name: string;
  description: string;
  role: Role;
  created_at: string;
  limits: WorkspaceLimits;
}

export interface Member {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  created_at: string;
}

export type Provider = "openai" | "anthropic" | "gemini" | "simulated";
export type MemoryMode = "none" | "conversation" | "run" | "workspace";

export interface AgentConfig {
  id: string;
  version: number;
  instructions: string;
  provider: Provider;
  model: string;
  temperature: number | null;
  max_output_tokens: number;
  max_execution_seconds: number;
  max_iterations: number;
  tools: string[];
  memory_mode: MemoryMode;
  memory_settings: Record<string, unknown>;
  output_format: "text" | "json";
  output_schema: Record<string, unknown>;
  created_at: string;
}

export interface Agent {
  id: string;
  name: string;
  description: string;
  role: string;
  template_key: string | null;
  created_at: string;
  updated_at: string;
  config: AgentConfig | null;
  workflow_count: number;
}

export interface AgentInput {
  name: string;
  description: string;
  role: string;
  instructions: string;
  provider: Provider;
  model: string;
  temperature: number | null;
  max_output_tokens: number;
  max_execution_seconds: number;
  max_iterations: number;
  tools: string[];
  memory_mode: MemoryMode;
  memory_settings: Record<string, unknown>;
  output_format: "text" | "json";
  output_schema: Record<string, unknown>;
  template_key?: string | null;
}

export interface AgentTemplate extends AgentInput {
  key: string;
}

export interface GraphNode {
  id: string;
  type: string;
  label: string;
  position: { x: number; y: number };
  config: Record<string, unknown>;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string | null;
}

export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface GraphIssue {
  message: string;
  node_id: string | null;
  edge_id: string | null;
}

export interface Validation {
  valid: boolean;
  errors: GraphIssue[];
  warnings: GraphIssue[];
  order?: string[];
}

export type ExecutionStatus = "queued" | "running" | "waiting" | "completed" | "failed" | "cancelled";
export type NodeStatus = "pending" | "running" | "waiting" | "completed" | "failed" | "skipped" | "cancelled";

export interface WorkflowSettings {
  max_steps?: number;
  max_duration_seconds?: number;
  max_ai_requests?: number;
  max_tokens?: number;
  max_executions_per_day?: number;
}

export interface Workflow {
  id: string;
  name: string;
  description: string;
  template_key: string | null;
  settings: WorkflowSettings;
  created_at: string;
  updated_at: string;
  version: number | null;
  version_id: string | null;
  node_count: number;
  graph?: Graph;
  validation?: Validation;
  last_execution?: { status: ExecutionStatus; created_at: string } | null;
}

export interface WorkflowVersionSummary {
  id: string;
  version: number;
  note: string;
  created_at: string;
  node_count?: number;
}

export interface StartField {
  name: string;
  type?: string;
  required?: boolean;
  label?: string;
}

export interface WorkflowTemplate {
  key: string;
  name: string;
  description: string;
  agents: string[];
  node_count: number;
  node_types: string[];
  input_fields: StartField[];
  sample_input: Record<string, unknown>;
}

export interface Execution {
  id: string;
  workflow_id: string;
  workflow_name: string | null;
  version_id: string;
  version: number | null;
  status: ExecutionStatus;
  input: Record<string, unknown>;
  output: { result?: unknown; outputs?: Record<string, unknown> };
  error: string;
  limits: Record<string, number>;
  current_node: string | null;
  steps_used: number;
  ai_requests_used: number;
  tokens_used: number;
  estimated_cost_usd: number;
  active_seconds: number;
  wall_seconds: number | null;
  cancel_requested: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface NodeExecution {
  id: string;
  node_key: string;
  node_type: string;
  label: string;
  status: NodeStatus;
  sequence: number;
  attempts: number;
  input: Record<string, unknown>;
  output: unknown;
  branch: string | null;
  error: string;
  provider: string | null;
  model: string | null;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  retry_history: { attempt: number; error: string; at: string }[];
  details: Record<string, unknown> & {
    tool_calls?: { tool: string; ok?: boolean; error?: string; duration_ms?: number; result_preview?: string; arguments?: unknown }[];
  };
  duration_seconds: number | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface ApprovalField {
  name: string;
  label: string;
  type: string;
  required: boolean;
}

export interface Approval {
  id: string;
  execution_id: string;
  node_key: string;
  kind: "approval" | "input";
  action_type: string;
  title: string;
  description: string;
  proposed_action: Record<string, unknown>;
  inputs: Record<string, unknown>;
  expected_effects: string;
  context: { workflow_id?: string; node_label?: string; run_input?: Record<string, unknown> };
  fields: ApprovalField[];
  status: "pending" | "approved" | "rejected" | "expired" | "cancelled";
  response: Record<string, unknown>;
  decision_comment: string;
  requested_at: string;
  expires_at: string;
  decided_at: string | null;
  decided_by: string | null;
}

export interface ExecutionDetail extends Execution {
  graph: Graph | null;
  is_latest_version: boolean;
  nodes: NodeExecution[];
  approvals: Approval[];
  cost_is_estimate: boolean;
}

export interface LogEntry {
  id: number;
  node_key: string | null;
  level: "info" | "warning" | "error";
  event: string;
  message: string;
  data: Record<string, unknown>;
  created_at: string;
}

export interface Tool {
  key: string;
  name: string;
  description: string;
  category: string;
  risk_level: "low" | "medium" | "high";
  parameters: Record<string, unknown>;
  credential_kinds: string[];
  credential_configured: boolean;
  enabled: boolean;
  config: Record<string, unknown>;
}

export interface Credential {
  id: string;
  name: string;
  kind: string;
  kind_label: string;
  hint: string;
  header_name: string | null;
  allowed_hosts: string[];
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
}

export interface ProviderStatus {
  provider: Provider;
  label: string;
  available: boolean;
  source: string | null;
  models: { id: string; input_per_million: number; output_per_million: number }[];
  supports_temperature: boolean;
  setup: string;
}

export interface ProvidersResponse {
  providers: ProviderStatus[];
  ai_available: boolean;
  message: string | null;
  pricing_note: string;
}

export interface Meter {
  used: number;
  limit: number;
  ratio: number;
}

export interface UsageSummary {
  meters: { monthly_tokens: Meter; monthly_cost_usd: Meter; executions_24h: Meter };
  warnings: string[];
  cost_is_estimate: boolean;
}

export interface Dashboard {
  counts: { agents: number; workflows: number; executions_total: number; executions_active: number; pending_approvals: number };
  executions_by_status: Record<string, number>;
  this_month: { executions: number; completed: number; failed: number; success_rate: number | null; avg_duration_seconds: number | null };
  usage: UsageSummary;
  recent_executions: Execution[];
  recent_failures: Execution[];
  ai_available: boolean;
  providers: { provider: Provider; available: boolean }[];
}

export interface Analytics {
  days: number;
  cost_is_estimate: boolean;
  daily_usage: { date: string; tokens: number; cost_usd: number; requests: number }[];
  daily_executions: ({ date: string } & Partial<Record<ExecutionStatus, number>>)[];
  by_model: { provider: string; model: string; input_tokens: number; output_tokens: number; cost_usd: number; requests: number }[];
  by_workflow: { id: string; name: string; executions: number; tokens: number; cost_usd: number }[];
  by_agent: { id: string; name: string; requests: number; tokens: number; cost_usd: number }[];
  tool_calls: { tool: string; calls: number }[];
}

export interface MemoryRecord {
  id: string;
  scope: "conversation" | "run" | "workspace";
  agent_id: string | null;
  agent_name: string | null;
  execution_id: string | null;
  conversation_key: string | null;
  role: string;
  title: string;
  content: string;
  source: string;
  created_at: string;
  expires_at: string | null;
}

export interface NodeTypeMeta {
  type: string;
  label: string;
  category: "flow" | "ai" | "human" | "data" | "integration";
  handles: (string | null)[];
  description: string;
}

export interface Meta {
  node_types: NodeTypeMeta[];
  tools: { key: string; name: string; description: string; category: string; risk_level: string; credential_kinds: string[] }[];
  providers: { provider: Provider; label: string; models: string[]; temperature: boolean }[];
  memory_modes: MemoryMode[];
  condition_operators: string[];
  transform_operations: string[];
  approval_actions: string[];
  http_methods: string[];
  limits: Record<string, number>;
  default_provider: Provider;
}
