import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, History, Save, ShieldAlert } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import {
  Alert,
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Input,
  PageHeader,
  Select,
  Skeleton,
  Textarea,
} from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useMeta, useProviders, useTools } from "@/lib/hooks";
import type { Agent, AgentConfig, AgentInput, MemoryMode, Provider } from "@/lib/types";
import { formatDate, parseJson } from "@/lib/utils";

const MEMORY_HELP: Record<MemoryMode, string> = {
  none: "No memory. Each run starts fresh.",
  conversation: "Remembers previous turns for the same conversation_id run input (expires after the workspace retention period).",
  run: "Shares notes with other agents in the same run.",
  workspace: "Searches knowledge an editor explicitly saved to the workspace.",
};

function emptyAgent(provider: Provider, model: string): AgentInput {
  return {
    name: "",
    description: "",
    role: "",
    instructions: "",
    provider,
    model,
    temperature: null,
    max_output_tokens: 1024,
    max_execution_seconds: 120,
    max_iterations: 4,
    tools: [],
    memory_mode: "none",
    memory_settings: {},
    output_format: "text",
    output_schema: {},
  };
}

function fromAgent(a: Agent): AgentInput {
  const c = a.config!;
  return {
    name: a.name,
    description: a.description,
    role: a.role,
    instructions: c.instructions,
    provider: c.provider,
    model: c.model,
    temperature: c.temperature,
    max_output_tokens: c.max_output_tokens,
    max_execution_seconds: c.max_execution_seconds,
    max_iterations: c.max_iterations,
    tools: c.tools,
    memory_mode: c.memory_mode,
    memory_settings: c.memory_settings,
    output_format: c.output_format,
    output_schema: c.output_schema,
    template_key: a.template_key,
  };
}

function VersionList({ agentId }: { agentId: string }) {
  const { id, path } = useWorkspace();
  const versions = useQuery({
    queryKey: ["ws", id, "agents", agentId, "versions"],
    queryFn: () => api<AgentConfig[]>(path(`/agents/${agentId}/versions`)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <History className="size-4" /> Versions
        </CardTitle>
        <CardDescription>Runs pin the version they started with.</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="space-y-2 text-sm">
          {versions.data?.map((v) => (
            <li key={v.id} className="flex items-center justify-between">
              <span className="font-medium">v{v.version}</span>
              <span className="text-xs text-slate-500">
                {v.provider}/{v.model} · {formatDate(v.created_at)}
              </span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export default function AgentEditorPage() {
  const { agentId } = useParams();
  const isNew = !agentId;
  const { id, path, can } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const meta = useMeta();
  const tools = useTools();
  const providers = useProviders();
  const agent = useQuery({
    queryKey: ["ws", id, "agents", agentId],
    queryFn: () => api<Agent>(path(`/agents/${agentId}`)),
    enabled: !isNew,
  });
  const [form, setForm] = useState<AgentInput | null>(null);
  const [schemaText, setSchemaText] = useState("{}");
  useDocumentTitle(isNew ? "New agent" : (agent.data?.name ?? "Agent"));

  useEffect(() => {
    if (form) return;
    if (isNew && meta.data) {
      const p = meta.data.providers.find((x) => x.provider === meta.data.default_provider) ?? meta.data.providers[0];
      setForm(emptyAgent(p.provider, p.models[0]));
    } else if (agent.data?.config) {
      setForm(fromAgent(agent.data));
      setSchemaText(JSON.stringify(agent.data.config.output_schema ?? {}, null, 2));
    }
  }, [isNew, meta.data, agent.data, form]);

  const providerMeta = useMemo(() => meta.data?.providers.find((p) => p.provider === form?.provider), [meta.data, form?.provider]);
  const providerAvailable = providers.data?.providers.find((p) => p.provider === form?.provider)?.available;
  const [schemaValue, schemaError] = parseJson(schemaText);

  const save = useMutation({
    mutationFn: () => {
      const body = { ...form!, output_schema: form!.output_format === "json" ? (schemaValue as Record<string, unknown>) : {} };
      return isNew ? api<Agent>(path("/agents"), { body }) : api<Agent>(path(`/agents/${agentId}`), { method: "PUT", body });
    },
    onSuccess: (a) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "agents"] });
      toast.success(isNew ? "Agent created" : `Saved as version ${a.config?.version}`);
      if (isNew) navigate(`/app/agents/${a.id}`, { replace: true });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (agent.isError) return <QueryError error={agent.error} onRetry={() => agent.refetch()} />;
  if (!form || !meta.data) return <Skeleton className="h-96" />;
  const set = <K extends keyof AgentInput>(key: K, value: AgentInput[K]) => setForm((f) => (f ? { ...f, [key]: value } : f));
  const readOnly = !can("builder");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (form.output_format === "json" && schemaError) return toast.error(`Output schema: ${schemaError}`);
    save.mutate();
  };

  return (
    <>
      <Link to="/app/agents" className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-900">
        <ArrowLeft className="size-4" /> Agents
      </Link>
      <PageHeader
        title={isNew ? "New agent" : form.name || "Agent"}
        description={isNew ? "Configure what this agent does and what it is allowed to use." : `Version ${agent.data?.config?.version}`}
        actions={
          !readOnly && (
            <Button type="submit" form="agent-form" loading={save.isPending} disabled={!form.name.trim()}>
              <Save /> {isNew ? "Create agent" : "Save new version"}
            </Button>
          )
        }
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <form id="agent-form" onSubmit={submit} className="space-y-6 lg:col-span-2">
          <fieldset disabled={readOnly} className="space-y-6">
            <Card>
              <CardHeader>
                <CardTitle>Identity</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-4 sm:grid-cols-2">
                <Field label="Name" htmlFor="a-name">
                  <Input id="a-name" value={form.name} onChange={(e) => set("name", e.target.value)} maxLength={120} required />
                </Field>
                <Field label="Role" htmlFor="a-role" hint="e.g. Research analyst">
                  <Input id="a-role" value={form.role} onChange={(e) => set("role", e.target.value)} maxLength={200} />
                </Field>
                <Field label="Description" htmlFor="a-desc" className="sm:col-span-2">
                  <Input id="a-desc" value={form.description} onChange={(e) => set("description", e.target.value)} maxLength={2000} />
                </Field>
                <Field
                  label="Instructions"
                  htmlFor="a-instr"
                  className="sm:col-span-2"
                  hint="The agent's task. Platform safety rules are always added before these instructions and cannot be overridden."
                >
                  <Textarea
                    id="a-instr"
                    rows={8}
                    value={form.instructions}
                    onChange={(e) => set("instructions", e.target.value)}
                    maxLength={20000}
                  />
                </Field>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Model</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-4 sm:grid-cols-2">
                <Field label="Provider" htmlFor="a-provider">
                  <Select
                    id="a-provider"
                    value={form.provider}
                    onChange={(e) => {
                      const p = meta.data!.providers.find((x) => x.provider === e.target.value)!;
                      setForm((f) => (f ? { ...f, provider: p.provider, model: p.models[0], temperature: p.temperature ? f.temperature : null } : f));
                    }}
                  >
                    {meta.data.providers.map((p) => (
                      <option key={p.provider} value={p.provider}>
                        {p.label}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Model" htmlFor="a-model" hint="Pick a listed model or type another model id.">
                  <Input id="a-model" list="a-models" value={form.model} onChange={(e) => set("model", e.target.value)} required />
                  <datalist id="a-models">
                    {providerMeta?.models.map((m) => (
                      <option key={m} value={m} />
                    ))}
                  </datalist>
                </Field>
                {providers.data && providerAvailable === false && (
                  <Alert tone="warning" className="sm:col-span-2">
                    {form.provider} is not configured for this workspace. Runs using this agent will fail until an admin adds a key under AI
                    providers.
                  </Alert>
                )}
                {form.provider === "simulated" && (
                  <Alert tone="info" className="sm:col-span-2">
                    The simulated provider does not call any AI model. It returns labelled placeholder text so you can test workflow logic for
                    free.
                  </Alert>
                )}
                <Field
                  label="Temperature"
                  htmlFor="a-temp"
                  hint={providerMeta?.temperature ? "Leave empty for the provider default." : "Not supported by this provider's current models."}
                >
                  <Input
                    id="a-temp"
                    type="number"
                    step={0.1}
                    min={0}
                    max={2}
                    disabled={!providerMeta?.temperature}
                    value={form.temperature ?? ""}
                    onChange={(e) => set("temperature", e.target.value === "" ? null : Number(e.target.value))}
                  />
                </Field>
                <Field label="Max output tokens" htmlFor="a-maxtok">
                  <Input
                    id="a-maxtok"
                    type="number"
                    min={16}
                    max={16000}
                    value={form.max_output_tokens}
                    onChange={(e) => set("max_output_tokens", Number(e.target.value))}
                  />
                </Field>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Tools</CardTitle>
                <CardDescription>
                  An agent can only use tools that are selected here <em>and</em> enabled for the workspace by an admin.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid gap-2 sm:grid-cols-2">
                  {tools.data?.map((t) => {
                    const checked = form.tools.includes(t.key);
                    return (
                      <label
                        key={t.key}
                        className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-200 p-3 hover:bg-slate-50 has-[:checked]:border-indigo-300 has-[:checked]:bg-indigo-50/50"
                      >
                        <input
                          type="checkbox"
                          className="mt-1"
                          checked={checked}
                          onChange={() => set("tools", checked ? form.tools.filter((k) => k !== t.key) : [...form.tools, t.key])}
                        />
                        <span className="min-w-0">
                          <span className="flex flex-wrap items-center gap-1.5 text-sm font-medium text-slate-900">
                            {t.name}
                            <Badge tone={t.risk_level === "low" ? "green" : "amber"}>{t.risk_level} risk</Badge>
                            {!t.enabled && <Badge tone="red">disabled in workspace</Badge>}
                          </span>
                          <span className="mt-0.5 block text-xs text-slate-500">{t.description}</span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Memory and output</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-4 sm:grid-cols-2">
                <Field label="Memory" htmlFor="a-mem" hint={MEMORY_HELP[form.memory_mode]}>
                  <Select id="a-mem" value={form.memory_mode} onChange={(e) => set("memory_mode", e.target.value as MemoryMode)}>
                    {meta.data.memory_modes.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Output format" htmlFor="a-fmt" hint="JSON output is validated; one automatic repair attempt is made.">
                  <Select id="a-fmt" value={form.output_format} onChange={(e) => set("output_format", e.target.value as "text" | "json")}>
                    <option value="text">Text</option>
                    <option value="json">JSON</option>
                  </Select>
                </Field>
                {form.output_format === "json" && (
                  <Field
                    label="Output JSON schema (optional)"
                    htmlFor="a-schema"
                    className="sm:col-span-2"
                    error={schemaError ?? undefined}
                    hint='Example: {"type":"object","required":["summary"],"properties":{"summary":{"type":"string"}}}'
                  >
                    <Textarea id="a-schema" rows={6} className="font-mono text-xs" value={schemaText} onChange={(e) => setSchemaText(e.target.value)} />
                  </Field>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <ShieldAlert className="size-4" /> Limits
                </CardTitle>
                <CardDescription>Run-level and workspace limits still apply on top of these.</CardDescription>
              </CardHeader>
              <CardContent className="grid gap-4 sm:grid-cols-2">
                <Field label="Max model calls per node" htmlFor="a-iter" hint={`Platform maximum: ${meta.data.limits.max_agent_iterations}`}>
                  <Input
                    id="a-iter"
                    type="number"
                    min={1}
                    max={meta.data.limits.max_agent_iterations}
                    value={form.max_iterations}
                    onChange={(e) => set("max_iterations", Number(e.target.value))}
                  />
                </Field>
                <Field label="Max execution time (seconds)" htmlFor="a-secs">
                  <Input
                    id="a-secs"
                    type="number"
                    min={5}
                    max={1800}
                    value={form.max_execution_seconds}
                    onChange={(e) => set("max_execution_seconds", Number(e.target.value))}
                  />
                </Field>
              </CardContent>
            </Card>
          </fieldset>
        </form>
        <div className="space-y-6">{!isNew && agentId && <VersionList agentId={agentId} />}</div>
      </div>
    </>
  );
}
