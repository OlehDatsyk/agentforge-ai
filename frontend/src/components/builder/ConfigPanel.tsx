import { Plus, Trash2, X } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Alert, Field, Input, Select, Textarea } from "@/components/ui/primitives";
import type { Agent, Credential, GraphNode, Meta } from "@/lib/types";
import { humanize } from "@/lib/utils";

type Config = Record<string, unknown>;
type Patch = (patch: Config) => void;

const str = (v: unknown, fallback = "") => (v === undefined || v === null ? fallback : String(v));

function TextInput({ label, k, c, set, hint, placeholder, disabled }: { label: string; k: string; c: Config; set: Patch; hint?: string; placeholder?: string; disabled?: boolean }) {
  const id = useId();
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <Input id={id} value={str(c[k])} placeholder={placeholder} disabled={disabled} onChange={(e) => set({ [k]: e.target.value })} />
    </Field>
  );
}

function TextArea({ label, k, c, set, hint, rows = 4, placeholder, disabled }: { label: string; k: string; c: Config; set: Patch; hint?: string; rows?: number; placeholder?: string; disabled?: boolean }) {
  const id = useId();
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <Textarea id={id} rows={rows} className="font-mono text-xs" value={str(c[k])} placeholder={placeholder} disabled={disabled} onChange={(e) => set({ [k]: e.target.value })} />
    </Field>
  );
}

function NumberInput({ label, k, c, set, min, max, step, hint, disabled }: { label: string; k: string; c: Config; set: Patch; min?: number; max?: number; step?: number; hint?: string; disabled?: boolean }) {
  const id = useId();
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <Input
        id={id}
        type="number"
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        value={c[k] === undefined || c[k] === null ? "" : String(c[k])}
        onChange={(e) => set({ [k]: e.target.value === "" ? undefined : Number(e.target.value) })}
      />
    </Field>
  );
}

function Choice({ label, k, c, set, options, fallback, disabled, hint }: { label: string; k: string; c: Config; set: Patch; options: (string | [string, string])[]; fallback: string; disabled?: boolean; hint?: string }) {
  const id = useId();
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <Select id={id} value={str(c[k], fallback)} disabled={disabled} onChange={(e) => set({ [k]: e.target.value })}>
        {options.map((o) => {
          const [value, text] = Array.isArray(o) ? o : [o, humanize(o)];
          return (
            <option key={value} value={value}>
              {text}
            </option>
          );
        })}
      </Select>
    </Field>
  );
}

function Check({ label, k, c, set, fallback = false, disabled }: { label: string; k: string; c: Config; set: Patch; fallback?: boolean; disabled?: boolean }) {
  const id = useId();
  const checked = c[k] === undefined ? fallback : Boolean(c[k]);
  return (
    <label htmlFor={id} className="flex items-center gap-2 text-sm text-slate-700">
      <input id={id} type="checkbox" className="size-4 rounded border-slate-300" checked={checked} disabled={disabled} onChange={(e) => set({ [k]: e.target.checked })} />
      {label}
    </label>
  );
}

/** JSON editor that keeps the raw text locally and only writes valid JSON back. */
function JsonInput({ label, k, c, set, hint, expect = "object", disabled }: { label: string; k: string; c: Config; set: Patch; hint?: string; expect?: "object" | "any"; disabled?: boolean }) {
  const id = useId();
  const initial = c[k] === undefined || c[k] === null || c[k] === "" ? "" : typeof c[k] === "string" ? String(c[k]) : JSON.stringify(c[k], null, 2);
  const [text, setText] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setText(initial);
    setError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [k]);
  const onChange = (value: string) => {
    setText(value);
    if (!value.trim()) {
      setError(null);
      set({ [k]: undefined });
      return;
    }
    try {
      const parsed = JSON.parse(value);
      if (expect === "object" && (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))) {
        setError("Must be a JSON object.");
        return;
      }
      setError(null);
      set({ [k]: parsed });
    } catch {
      setError("Not valid JSON yet — the last valid value is kept.");
    }
  };
  return (
    <Field label={label} htmlFor={id} hint={hint} error={error}>
      <Textarea id={id} rows={5} className="font-mono text-xs" value={text} disabled={disabled} onChange={(e) => onChange(e.target.value)} />
    </Field>
  );
}

/** Comma separated list stored as string[]. */
function ListInput({ label, k, c, set, hint, disabled }: { label: string; k: string; c: Config; set: Patch; hint?: string; disabled?: boolean }) {
  const id = useId();
  const value = Array.isArray(c[k]) ? (c[k] as unknown[]).join(", ") : str(c[k]);
  const [text, setText] = useState(value);
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <Input
        id={id}
        value={text}
        disabled={disabled}
        onChange={(e) => {
          setText(e.target.value);
          set({
            [k]: e.target.value
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean),
          });
        }}
      />
    </Field>
  );
}

interface FormField {
  name: string;
  label?: string;
  type?: string;
  required?: boolean;
}

const FIELD_TYPES = ["string", "text", "number", "boolean", "any"];

function FieldsEditor({ label, k, c, set, disabled, hint }: { label: string; k: string; c: Config; set: Patch; disabled?: boolean; hint?: string }) {
  const fields = (Array.isArray(c[k]) ? c[k] : []) as FormField[];
  const update = (i: number, patch: Partial<FormField>) => set({ [k]: fields.map((f, j) => (j === i ? { ...f, ...patch } : f)) });
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-slate-700">{label}</legend>
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
      {fields.map((f, i) => (
        <div key={i} className="space-y-1.5 rounded-lg border border-slate-200 p-2">
          <div className="flex gap-1.5">
            <Input aria-label={`Field ${i + 1} name`} placeholder="name" value={f.name} disabled={disabled} onChange={(e) => update(i, { name: e.target.value })} />
            <Select aria-label={`Field ${i + 1} type`} value={f.type ?? "string"} disabled={disabled} onChange={(e) => update(i, { type: e.target.value })} className="w-28">
              {FIELD_TYPES.map((t) => (
                <option key={t}>{t}</option>
              ))}
            </Select>
            {!disabled && (
              <Button variant="ghost" size="icon" aria-label={`Remove field ${f.name || i + 1}`} onClick={() => set({ [k]: fields.filter((_, j) => j !== i) })}>
                <X />
              </Button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Input aria-label={`Field ${i + 1} label`} placeholder="label (optional)" value={f.label ?? ""} disabled={disabled} onChange={(e) => update(i, { label: e.target.value })} />
            <label className="flex shrink-0 items-center gap-1 text-xs text-slate-600">
              <input type="checkbox" checked={f.required ?? true} disabled={disabled} onChange={(e) => update(i, { required: e.target.checked })} /> required
            </label>
          </div>
        </div>
      ))}
      {!disabled && (
        <Button variant="outline" size="sm" onClick={() => set({ [k]: [...fields, { name: `field_${fields.length + 1}`, type: "string", required: true }] })}>
          <Plus /> Add field
        </Button>
      )}
    </fieldset>
  );
}

interface Rule {
  left: string;
  operator: string;
  right?: string;
}

const NO_RIGHT = new Set(["is_empty", "is_not_empty", "is_true", "is_false"]);

function RulesEditor({ c, set, operators, disabled }: { c: Config; set: Patch; operators: string[]; disabled?: boolean }) {
  const rules = (Array.isArray(c.rules) ? c.rules : []) as Rule[];
  const update = (i: number, patch: Partial<Rule>) => set({ rules: rules.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-slate-700">Rules</legend>
      {rules.map((r, i) => (
        <div key={i} className="space-y-1.5 rounded-lg border border-slate-200 p-2">
          <div className="flex gap-1.5">
            <Input aria-label={`Rule ${i + 1} value`} className="font-mono text-xs" placeholder="{{ upstream }}" value={r.left} disabled={disabled} onChange={(e) => update(i, { left: e.target.value })} />
            {!disabled && (
              <Button variant="ghost" size="icon" aria-label={`Remove rule ${i + 1}`} onClick={() => set({ rules: rules.filter((_, j) => j !== i) })}>
                <X />
              </Button>
            )}
          </div>
          <div className="flex gap-1.5">
            <Select aria-label={`Rule ${i + 1} operator`} value={r.operator} disabled={disabled} onChange={(e) => update(i, { operator: e.target.value })}>
              {operators.map((o) => (
                <option key={o} value={o}>
                  {humanize(o)}
                </option>
              ))}
            </Select>
            {!NO_RIGHT.has(r.operator) && (
              <Input aria-label={`Rule ${i + 1} compare to`} className="font-mono text-xs" placeholder="value" value={r.right ?? ""} disabled={disabled} onChange={(e) => update(i, { right: e.target.value })} />
            )}
          </div>
        </div>
      ))}
      {!disabled && (
        <Button variant="outline" size="sm" onClick={() => set({ rules: [...rules, { left: "{{ upstream }}", operator: "is_not_empty" }] })}>
          <Plus /> Add rule
        </Button>
      )}
    </fieldset>
  );
}

const TEMPLATE_HINT = "Use {{ input.field }}, {{ upstream }} or {{ nodes.<id>.output }}. Values from earlier steps are passed to models as untrusted data.";

export function ConfigPanel({
  node,
  meta,
  agents,
  credentials,
  readOnly,
  errors,
  onChange,
  onLabel,
  onDelete,
}: {
  node: GraphNode;
  meta: Meta;
  agents: Agent[];
  credentials: Credential[];
  readOnly: boolean;
  errors: string[];
  onChange: (config: Config) => void;
  onLabel: (label: string) => void;
  onDelete: () => void;
}) {
  const c = node.config;
  const set: Patch = (patch) => {
    const next = { ...c, ...patch };
    for (const key of Object.keys(patch)) if (patch[key] === undefined) delete next[key];
    onChange(next);
  };
  const d = readOnly;
  const typeMeta = meta.node_types.find((t) => t.type === node.type);
  const labelId = useId();
  const provider = str(c.provider, meta.default_provider);
  const providerMeta = meta.providers.find((p) => p.provider === provider);
  const modelListId = useId();

  let body: React.ReactNode = null;
  switch (node.type) {
    case "start":
      body = <FieldsEditor label="Run input fields" k="fields" c={c} set={set} disabled={d} hint="Shown in the run form. Reference them as {{ input.<name> }}." />;
      break;
    case "end":
      body = <TextArea label="Final result (optional)" k="output" c={c} set={set} disabled={d} hint="Template for the run result. Empty = the output of the previous step." rows={3} />;
      break;
    case "agent":
      body = (
        <>
          <Field label="Agent" htmlFor={`${labelId}-agent`} hint={agents.length ? undefined : "Create an agent first under Agents."}>
            <Select id={`${labelId}-agent`} value={str(c.agent_id)} disabled={d} onChange={(e) => set({ agent_id: e.target.value })}>
              <option value="">Select an agent…</option>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} ({a.config?.provider} · {a.config?.model})
                </option>
              ))}
            </Select>
          </Field>
          <TextArea label="Task prompt" k="prompt" c={c} set={set} disabled={d} hint={TEMPLATE_HINT} rows={6} />
          <NumberInput label="Retries on transient errors" k="retries" c={c} set={set} min={0} max={3} disabled={d} />
        </>
      );
      break;
    case "llm":
      body = (
        <>
          <Choice label="Provider" k="provider" c={c} set={(p) => set({ ...p, model: meta.providers.find((x) => x.provider === p.provider)?.models[0] })} options={meta.providers.map((p) => [p.provider, p.label] as [string, string])} fallback={meta.default_provider} disabled={d} />
          <Field label="Model" htmlFor={`${modelListId}-m`}>
            <Input id={`${modelListId}-m`} list={modelListId} value={str(c.model)} disabled={d} onChange={(e) => set({ model: e.target.value })} />
            <datalist id={modelListId}>
              {providerMeta?.models.map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
          </Field>
          <TextArea label="System instructions (optional)" k="system" c={c} set={set} disabled={d} rows={3} />
          <TextArea label="Prompt" k="prompt" c={c} set={set} disabled={d} hint={TEMPLATE_HINT} rows={6} />
          <div className="grid grid-cols-2 gap-2">
            <NumberInput label="Max tokens" k="max_tokens" c={c} set={set} min={16} max={16000} disabled={d} />
            {providerMeta?.temperature !== false && <NumberInput label="Temperature" k="temperature" c={c} set={set} min={0} max={2} step={0.1} disabled={d} />}
          </div>
          <Choice label="Output format" k="output_format" c={c} set={set} options={["text", "json"]} fallback="text" disabled={d} />
          {c.output_format === "json" && <JsonInput label="JSON schema (optional)" k="output_schema" c={c} set={set} disabled={d} hint="The response is checked against this schema." />}
          <NumberInput label="Retries on transient errors" k="retries" c={c} set={set} min={0} max={3} disabled={d} />
        </>
      );
      break;
    case "user_input":
      body = (
        <>
          <TextInput label="Form title" k="title" c={c} set={set} disabled={d} />
          <TextArea label="Instructions" k="instructions" c={c} set={set} disabled={d} rows={3} hint="Templates allowed." />
          <FieldsEditor label="Form fields" k="fields" c={c} set={set} disabled={d} hint="The submitted values become this node's output." />
          <NumberInput label="Expires after (hours)" k="expires_hours" c={c} set={set} min={0.05} max={168} step={1} disabled={d} />
        </>
      );
      break;
    case "transform": {
      const op = str(c.operation, "template");
      body = (
        <>
          <Choice label="Operation" k="operation" c={c} set={set} options={meta.transform_operations} fallback="template" disabled={d} />
          <TextArea label="Input" k="input" c={c} set={set} disabled={d} hint={TEMPLATE_HINT} rows={4} />
          {op === "truncate" && <NumberInput label="Length" k="length" c={c} set={set} min={1} max={100000} disabled={d} />}
          {op === "replace" && (
            <>
              <TextInput label="Find" k="find" c={c} set={set} disabled={d} />
              <TextInput label="Replace with" k="replacement" c={c} set={set} disabled={d} />
            </>
          )}
          {(op === "regex_extract" || op === "regex_find_all") && <TextInput label="Pattern" k="pattern" c={c} set={set} disabled={d} hint="Python regular expression; runs with a size limit." />}
          {(op === "split" || op === "join_lines") && <TextInput label="Separator" k="separator" c={c} set={set} disabled={d} placeholder="," />}
        </>
      );
      break;
    }
    case "condition":
      body = (
        <>
          <RulesEditor c={c} set={set} operators={meta.condition_operators} disabled={d} />
          <Choice label="Match" k="mode" c={c} set={set} options={[["all", "All rules (AND)"], ["any", "Any rule (OR)"]]} fallback="all" disabled={d} />
          <p className="text-xs text-slate-500">Connect the green handle to the “true” path and the red one to the “false” path.</p>
        </>
      );
      break;
    case "http": {
      const method = str(c.method, "GET").toUpperCase();
      body = (
        <>
          <Choice label="Method" k="method" c={c} set={set} options={meta.http_methods.map((m) => [m, m] as [string, string])} fallback="GET" disabled={d} />
          {method !== "GET" && method !== "HEAD" && (
            <Alert tone="warning">{method} requests always pause for human approval before they are sent, and redirects are not followed.</Alert>
          )}
          <TextInput label="URL" k="url" c={c} set={set} disabled={d} placeholder="https://api.example.com/items" hint="Private, loopback and metadata addresses are blocked." />
          <JsonInput label="Headers (optional)" k="headers" c={c} set={set} disabled={d} hint="Only safe headers are sent. Put secrets in a credential." />
          {method !== "GET" && method !== "HEAD" && <TextArea label="Body" k="body" c={c} set={set} disabled={d} rows={4} hint={TEMPLATE_HINT} />}
          <Field label="Credential (optional)" htmlFor={`${labelId}-cred`} hint="Sent only over HTTPS to the hosts an admin allowed for it.">
            <Select id={`${labelId}-cred`} value={str(c.credential_id)} disabled={d} onChange={(e) => set({ credential_id: e.target.value || undefined })}>
              <option value="">None</option>
              {credentials
                .filter((x) => x.kind === "http_bearer" || x.kind === "http_header")
                .map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name} — only for {x.allowed_hosts.join(", ") || "no hosts"}
                  </option>
                ))}
            </Select>
          </Field>
          <Choice label="Response" k="response_format" c={c} set={set} options={[["auto", "Auto"], ["json", "JSON"], ["text", "Text"]]} fallback="auto" disabled={d} />
          <Check label="Fail the step on HTTP 4xx/5xx" k="fail_on_error" c={c} set={set} fallback={true} disabled={d} />
          {method !== "GET" && method !== "HEAD" && <TextArea label="Note for the approver" k="approval_note" c={c} set={set} disabled={d} rows={2} />}
          <NumberInput label="Timeout (seconds)" k="timeout_seconds" c={c} set={set} min={1} max={60} disabled={d} />
          <NumberInput label="Retries (GET/HEAD only)" k="retries" c={c} set={set} min={0} max={3} disabled={d} />
        </>
      );
      break;
    }
    case "parser":
      body = (
        <>
          <Choice label="Format" k="format" c={c} set={set} options={[["json", "JSON"], ["csv", "CSV"], ["key_value", "Key: value lines"]]} fallback="json" disabled={d} />
          <TextArea label="Input" k="input" c={c} set={set} disabled={d} rows={3} hint={TEMPLATE_HINT} />
          {c.format === "csv" && <TextInput label="Delimiter" k="delimiter" c={c} set={set} disabled={d} placeholder="," />}
          <ListInput label="Extract fields (optional)" k="extract" c={c} set={set} disabled={d} hint="Comma separated. Dotted paths are allowed for JSON." />
          <JsonInput label="Validate with JSON schema (optional)" k="validate" c={c} set={set} disabled={d} />
          <Check label="Fail the step when parsing or validation fails" k="fail_on_invalid" c={c} set={set} fallback={true} disabled={d} />
        </>
      );
      break;
    case "knowledge_search":
      body = (
        <>
          <TextArea label="Query" k="query" c={c} set={set} disabled={d} rows={2} hint={TEMPLATE_HINT} />
          <NumberInput label="Results" k="top_k" c={c} set={set} min={1} max={20} disabled={d} />
          <Choice label="Source" k="source" c={c} set={set} options={[["workspace", "Workspace knowledge (Memory page)"], ["knowledgeflow", "KnowledgeFlow AI (configured under Tools)"]]} fallback="workspace" disabled={d} />
        </>
      );
      break;
    case "approval":
      body = (
        <>
          <TextInput label="Title" k="title" c={c} set={set} disabled={d} />
          <TextArea label="Description" k="description" c={c} set={set} disabled={d} rows={3} hint="Templates allowed." />
          <Choice label="Action type" k="action_type" c={c} set={set} options={meta.approval_actions} fallback="custom" disabled={d} />
          <TextArea label="Proposed action" k="proposed_action" c={c} set={set} disabled={d} rows={4} hint="What the approver is shown, e.g. the draft to publish. Templates allowed." />
          <TextInput label="Expected effects" k="expected_effects" c={c} set={set} disabled={d} />
          <NumberInput label="Expires after (hours)" k="expires_hours" c={c} set={set} min={0.05} max={168} disabled={d} />
          <p className="text-xs text-slate-500">Green handle = approved path, red handle = rejected path. Only a workspace member (Operator or higher) can decide.</p>
        </>
      );
      break;
    case "output":
      body = (
        <>
          <TextInput label="Output name" k="key" c={c} set={set} disabled={d} placeholder="summary" />
          <TextArea label="Value" k="value" c={c} set={set} disabled={d} rows={3} hint="Empty = output of the previous step." />
          <Choice label="Format" k="format" c={c} set={set} options={[["text", "Text"], ["json", "JSON (parsed)"]]} fallback="text" disabled={d} />
        </>
      );
      break;
  }

  return (
    <div className="space-y-4">
      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{typeMeta?.label ?? node.type}</p>
        <p className="mt-0.5 text-xs text-slate-500">{typeMeta?.description}</p>
        <p className="mt-1 font-mono text-[11px] text-slate-400">id: {node.id}</p>
      </div>
      {errors.length > 0 && (
        <Alert tone="error">
          <ul className="list-disc pl-4">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </Alert>
      )}
      <Field label="Label" htmlFor={labelId}>
        <Input id={labelId} value={node.label} maxLength={80} disabled={d} onChange={(e) => onLabel(e.target.value)} />
      </Field>
      {body}
      {(node.type === "agent" || node.type === "llm") && (
        <NumberInput label="Step timeout (seconds, optional)" k="timeout_seconds" c={c} set={set} min={1} max={600} disabled={d} />
      )}
      {!d && node.type !== "start" && (
        <Button variant="outline" className="w-full text-red-600" onClick={onDelete}>
          <Trash2 /> Delete step
        </Button>
      )}
    </div>
  );
}
