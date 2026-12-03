import "@xyflow/react/dist/style.css";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addEdge,
  applyEdgeChanges,
  applyNodeChanges,
  Background,
  type Connection,
  Controls,
  type Edge,
  type EdgeChange,
  MiniMap,
  type NodeChange,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from "@xyflow/react";
import { AlertTriangle, ArrowLeft, CheckCircle2, History, Play, Save, Settings2, ShieldCheck } from "lucide-react";
import { type DragEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { ConfigPanel } from "@/components/builder/ConfigPanel";
import { type AFNode, CATEGORY_ICON, NODE_ICON, nodeTypes } from "@/components/builder/FlowNode";
import { RunDialog } from "@/components/builder/RunDialog";
import { QueryError, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/overlay";
import { Alert, Badge, Field, Input, Skeleton, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useAgents, useDocumentTitle, useMeta } from "@/lib/hooks";
import type {
  Agent,
  Credential,
  Graph,
  GraphEdge,
  GraphNode,
  Meta,
  StartField,
  Validation,
  Workflow,
  WorkflowSettings,
  WorkflowTemplate,
  WorkflowVersionSummary,
} from "@/lib/types";
import { cn, timeAgo } from "@/lib/utils";

const DEFAULT_CONFIG: Record<string, Record<string, unknown>> = {
  agent: { prompt: "{{ upstream }}" },
  llm: { prompt: "{{ upstream }}", output_format: "text", max_tokens: 1024 },
  user_input: { title: "Please provide input", fields: [{ name: "answer", type: "text", required: true }] },
  transform: { operation: "template", input: "{{ upstream }}" },
  condition: { rules: [{ left: "{{ upstream }}", operator: "is_not_empty" }], mode: "all" },
  http: { method: "GET", url: "https://", fail_on_error: true },
  parser: { format: "json", input: "{{ upstream }}", fail_on_invalid: true },
  knowledge_search: { query: "{{ input.question }}", top_k: 5, source: "workspace" },
  approval: { title: "Approve this action", action_type: "custom", proposed_action: "{{ upstream }}", expires_hours: 24 },
  output: { key: "result", value: "{{ upstream }}", format: "text" },
  end: {},
};

function summarize(type: string, c: Record<string, unknown>, agents: Agent[]): string {
  switch (type) {
    case "start": {
      const f = (c.fields as StartField[] | undefined) ?? [];
      return f.length ? `Inputs: ${f.map((x) => x.name).join(", ")}` : "No inputs";
    }
    case "agent":
      return agents.find((a) => a.id === c.agent_id)?.name ?? "No agent selected";
    case "llm":
      return `${c.provider ?? "?"} · ${c.model ?? "no model"}`;
    case "http":
      return `${String(c.method ?? "GET").toUpperCase()} ${c.url ?? ""}`;
    case "condition": {
      const n = Array.isArray(c.rules) ? c.rules.length : 0;
      return `${n} rule${n === 1 ? "" : "s"} · ${c.mode === "any" ? "any" : "all"}`;
    }
    case "transform":
      return String(c.operation ?? "template");
    case "parser":
      return String(c.format ?? "json");
    case "knowledge_search":
      return `${c.source === "knowledgeflow" ? "KnowledgeFlow" : "Workspace"} · top ${c.top_k ?? 5}`;
    case "approval":
      return String(c.title ?? "");
    case "user_input":
      return String(c.title ?? "");
    case "output":
      return `→ ${c.key ?? "?"}`;
    default:
      return "";
  }
}

function toFlowNode(n: GraphNode, meta: Meta, agents: Agent[]): AFNode {
  const tm = meta.node_types.find((t) => t.type === n.type);
  return {
    id: n.id,
    type: "af",
    position: n.position ?? { x: 0, y: 0 },
    deletable: n.type !== "start",
    data: {
      label: n.label,
      nodeType: n.type,
      category: tm?.category ?? "flow",
      typeLabel: tm?.label ?? n.type,
      handles: tm?.handles ?? [null],
      config: n.config ?? {},
      summary: summarize(n.type, n.config ?? {}, agents),
    },
  };
}

function toFlowEdge(e: GraphEdge): Edge {
  return { id: e.id, source: e.source, target: e.target, sourceHandle: e.sourceHandle ?? null, ...edgeStyle(e.sourceHandle) };
}

function edgeStyle(handle: string | null | undefined): Partial<Edge> {
  const color = handle === "true" || handle === "approved" ? "#10b981" : handle === "false" || handle === "rejected" ? "#ef4444" : "#64748b";
  return { label: handle ?? undefined, style: { stroke: color, strokeWidth: 2 }, labelStyle: { fontSize: 10, fill: color } };
}

function toGraph(nodes: AFNode[], edges: Edge[]): Graph {
  return {
    nodes: nodes.map((n) => ({
      id: n.id,
      type: n.data.nodeType,
      label: n.data.label,
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
      config: n.data.config,
    })),
    edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.sourceHandle ?? null })),
  };
}

const newId = (prefix: string) => `${prefix}_${Math.random().toString(36).slice(2, 7)}`;

function Palette({ meta, onAdd, disabled }: { meta: Meta; onAdd: (type: string) => void; disabled: boolean }) {
  const groups = ["ai", "human", "data", "integration", "flow"] as const;
  const names = { ai: "AI", human: "Human", data: "Data", integration: "Integration", flow: "Flow" };
  return (
    <div className="space-y-4">
      <p className="text-xs text-slate-500">{disabled ? "Read only — your role cannot edit workflows." : "Click or drag a step onto the canvas, then connect the handles."}</p>
      {groups.map((g) => (
        <div key={g}>
          <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{names[g]}</p>
          <div className="space-y-1">
            {meta.node_types
              .filter((t) => t.category === g && t.type !== "start")
              .map((t) => {
                const Icon = NODE_ICON[t.type];
                return (
                  <button
                    key={t.type}
                    type="button"
                    draggable={!disabled}
                    disabled={disabled}
                    onDragStart={(e) => {
                      e.dataTransfer.setData("application/agentforge-node", t.type);
                      e.dataTransfer.effectAllowed = "move";
                    }}
                    onClick={() => onAdd(t.type)}
                    title={t.description}
                    className="flex w-full items-center gap-2 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-left text-sm hover:border-indigo-300 hover:bg-indigo-50/40 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <span className={cn("flex size-6 shrink-0 items-center justify-center rounded-md", CATEGORY_ICON[t.category])}>
                      {Icon && <Icon className="size-3.5" aria-hidden />}
                    </span>
                    <span className="truncate">{t.label}</span>
                  </button>
                );
              })}
          </div>
        </div>
      ))}
    </div>
  );
}

const SETTING_FIELDS: { key: keyof WorkflowSettings; label: string }[] = [
  { key: "max_steps", label: "Max steps per run" },
  { key: "max_duration_seconds", label: "Max run duration (seconds)" },
  { key: "max_ai_requests", label: "Max AI requests per run" },
  { key: "max_tokens", label: "Max tokens per run" },
  { key: "max_executions_per_day", label: "Max runs per day" },
];

function WorkflowPanel({
  name,
  description,
  settings,
  onChange,
  validation,
  readOnly,
  limits,
  onSelectNode,
}: {
  name: string;
  description: string;
  settings: WorkflowSettings;
  onChange: (patch: { name?: string; description?: string; settings?: WorkflowSettings }) => void;
  validation: Validation | null;
  readOnly: boolean;
  limits: Record<string, number>;
  onSelectNode: (id: string) => void;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
          <ShieldCheck className="size-4" /> Validation
        </h2>
        {!validation ? (
          <p className="mt-1 text-xs text-slate-500">Checking…</p>
        ) : validation.valid ? (
          <p className="mt-1 flex items-center gap-1 text-sm text-emerald-700">
            <CheckCircle2 className="size-4" /> Ready to run
          </p>
        ) : (
          <ul className="mt-2 space-y-1">
            {validation.errors.map((e, i) => (
              <li key={i}>
                <button
                  type="button"
                  disabled={!e.node_id}
                  onClick={() => e.node_id && onSelectNode(e.node_id)}
                  className="flex w-full items-start gap-1.5 rounded-md bg-red-50 px-2 py-1 text-left text-xs text-red-800 enabled:hover:bg-red-100"
                >
                  <AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> {e.message}
                </button>
              </li>
            ))}
          </ul>
        )}
        {validation && validation.warnings.length > 0 && (
          <ul className="mt-2 space-y-1">
            {validation.warnings.map((w, i) => (
              <li key={i} className="rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-900">
                {w.message}
              </li>
            ))}
          </ul>
        )}
      </div>
      <hr className="border-slate-200" />
      <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
        <Settings2 className="size-4" /> Workflow
      </h2>
      <Field label="Name" htmlFor="wf-name">
        <Input id="wf-name" value={name} maxLength={120} disabled={readOnly} onChange={(e) => onChange({ name: e.target.value })} />
      </Field>
      <Field label="Description" htmlFor="wf-desc">
        <Textarea id="wf-desc" rows={3} value={description} maxLength={2000} disabled={readOnly} onChange={(e) => onChange({ description: e.target.value })} />
      </Field>
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium text-slate-700">Run limits</legend>
        <p className="text-xs text-slate-500">Empty = workspace default. Values above the workspace ceiling are lowered automatically.</p>
        {SETTING_FIELDS.map((f) => (
          <Field key={f.key} label={f.label} htmlFor={`wf-${f.key}`}>
            <Input
              id={`wf-${f.key}`}
              type="number"
              min={1}
              disabled={readOnly}
              placeholder={limits[`default_${f.key}`] ? String(limits[`default_${f.key}`]) : "default"}
              value={settings[f.key] ?? ""}
              onChange={(e) => {
                const next = { ...settings };
                if (e.target.value === "") delete next[f.key];
                else next[f.key] = Math.max(1, Math.round(Number(e.target.value)));
                onChange({ settings: next });
              }}
            />
          </Field>
        ))}
      </fieldset>
    </div>
  );
}

function VersionsDialog({
  open,
  onOpenChange,
  workflowId,
  onLoad,
  readOnly,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  workflowId: string;
  onLoad: (graph: Graph, version: number) => void;
  readOnly: boolean;
}) {
  const { id, path } = useWorkspace();
  const versions = useQuery({
    queryKey: ["ws", id, "workflow-versions", workflowId],
    queryFn: () => api<(WorkflowVersionSummary & { current: boolean })[]>(path(`/workflows/${workflowId}/versions`)),
    enabled: open,
  });
  const load = useMutation({
    mutationFn: (versionId: string) => api<{ graph: Graph; version: number }>(path(`/workflows/${workflowId}/versions/${versionId}`)),
    onSuccess: (v) => {
      onLoad(v.graph, v.version);
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Version history" description="Every save of a changed graph creates an immutable version. Runs always record the version they used.">
        {versions.isLoading ? (
          <Skeleton className="h-32" />
        ) : (
          <ul className="max-h-96 divide-y divide-slate-100 overflow-y-auto">
            {versions.data?.map((v) => (
              <li key={v.id} className="flex items-center gap-3 py-2">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-slate-900">
                    v{v.version} {v.current && <Badge tone="indigo">current</Badge>}
                  </p>
                  <p className="truncate text-xs text-slate-500">
                    {v.note || "no note"} · {v.node_count} nodes · {timeAgo(v.created_at)}
                  </p>
                </div>
                {!v.current && !readOnly && (
                  <Button size="sm" variant="outline" onClick={() => load.mutate(v.id)} loading={load.isPending && load.variables === v.id}>
                    Load into editor
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Builder({ workflow, meta, agents, credentials, templates }: { workflow: Workflow; meta: Meta; agents: Agent[]; credentials: Credential[]; templates: WorkflowTemplate[] }) {
  const { id: wsId, path, can, workspace } = useWorkspace();
  const queryClient = useQueryClient();
  const readOnly = !can("builder");
  const { screenToFlowPosition } = useReactFlow();
  const wrapper = useRef<HTMLDivElement>(null);

  const initialGraph = workflow.graph ?? { nodes: [], edges: [] };
  const [nodes, setNodes] = useState<AFNode[]>(() => initialGraph.nodes.map((n) => toFlowNode(n, meta, agents)));
  const [edges, setEdges] = useState<Edge[]>(() => initialGraph.edges.map(toFlowEdge));
  const [name, setName] = useState(workflow.name);
  const [description, setDescription] = useState(workflow.description);
  const [settings, setSettings] = useState<WorkflowSettings>(workflow.settings ?? {});
  const [selected, setSelected] = useState<string | null>(null);
  const [validation, setValidation] = useState<Validation | null>(workflow.validation ?? null);
  const [savedKey, setSavedKey] = useState(() => JSON.stringify([workflow.name, workflow.description, workflow.settings ?? {}, toGraph(nodes, edges)]));
  const [version, setVersion] = useState(workflow.version);
  const [note, setNote] = useState("");
  const [runOpen, setRunOpen] = useState(false);
  const [versionsOpen, setVersionsOpen] = useState(false);

  const graph = useMemo(() => toGraph(nodes, edges), [nodes, edges]);
  const graphKey = useMemo(() => JSON.stringify(graph), [graph]);
  const currentKey = JSON.stringify([name, description, settings, graph]);
  const dirty = currentKey !== savedKey;

  // Live validation of the draft (debounced). Server-side validation is authoritative; the engine
  // validates again before every run.
  const validateUrl = path(`/workflows/${workflow.id}/validate`);
  useEffect(() => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      api<Validation>(validateUrl, { body: { graph: JSON.parse(graphKey) }, signal: ctrl.signal })
        .then(setValidation)
        .catch(() => undefined);
    }, 600);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [graphKey, validateUrl]);

  useEffect(() => {
    if (!dirty) return;
    const handler = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  const errorNodes = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const e of validation?.errors ?? []) if (e.node_id) map.set(e.node_id, [...(map.get(e.node_id) ?? []), e.message]);
    return map;
  }, [validation]);
  const errorEdges = useMemo(() => new Set((validation?.errors ?? []).map((e) => e.edge_id).filter(Boolean)), [validation]);

  const displayNodes = useMemo(
    () => nodes.map((n) => (errorNodes.has(n.id) !== Boolean(n.data.hasError) ? { ...n, data: { ...n.data, hasError: errorNodes.has(n.id) } } : n)),
    [nodes, errorNodes],
  );
  const displayEdges = useMemo(
    () => edges.map((e) => (errorEdges.has(e.id) ? { ...e, animated: true, style: { ...e.style, stroke: "#dc2626", strokeDasharray: "4 3" } } : e)),
    [edges, errorEdges],
  );

  const onNodesChange = useCallback(
    (changes: NodeChange<AFNode>[]) => {
      const allowed = readOnly ? changes.filter((c) => c.type === "select" || c.type === "dimensions") : changes;
      setNodes((ns) => applyNodeChanges(allowed, ns));
      for (const c of allowed) {
        if (c.type === "select" && c.selected) setSelected(c.id);
        if (c.type === "remove") setSelected((s) => (s === c.id ? null : s));
      }
    },
    [readOnly],
  );
  const onEdgesChange = useCallback(
    (changes: EdgeChange[]) => setEdges((es) => applyEdgeChanges(readOnly ? changes.filter((c) => c.type === "select") : changes, es)),
    [readOnly],
  );
  const isValidConnection = useCallback(
    (c: Connection | Edge) =>
      c.source !== c.target && !edges.some((e) => e.source === c.source && e.target === c.target && (e.sourceHandle ?? null) === (c.sourceHandle ?? null)),
    [edges],
  );
  const onConnect = useCallback(
    (c: Connection) => setEdges((es) => addEdge({ ...c, id: newId("e"), ...edgeStyle(c.sourceHandle) }, es)),
    [],
  );

  const addNode = useCallback(
    (type: string, position?: { x: number; y: number }) => {
      if (readOnly) return;
      const tm = meta.node_types.find((t) => t.type === type);
      let pos = position;
      if (!pos) {
        const rect = wrapper.current?.getBoundingClientRect();
        pos = rect ? screenToFlowPosition({ x: rect.left + rect.width / 2 - 112, y: rect.top + rect.height / 3 }) : { x: 0, y: 0 };
      }
      const config = { ...(DEFAULT_CONFIG[type] ?? {}) };
      if (type === "llm") {
        config.provider = meta.default_provider;
        config.model = meta.providers.find((p) => p.provider === meta.default_provider)?.models[0];
      }
      if (type === "agent" && agents.length === 1) config.agent_id = agents[0].id;
      const node = toFlowNode({ id: newId(type), type, label: tm?.label ?? type, position: pos, config }, meta, agents);
      setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { ...node, selected: true }]);
      setSelected(node.id);
    },
    [agents, meta, readOnly, screenToFlowPosition],
  );

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    const type = e.dataTransfer.getData("application/agentforge-node");
    if (type) addNode(type, screenToFlowPosition({ x: e.clientX - 112, y: e.clientY - 30 }));
  };

  const updateNode = (nodeId: string, patch: { label?: string; config?: Record<string, unknown> }) =>
    setNodes((ns) =>
      ns.map((n) => {
        if (n.id !== nodeId) return n;
        const config = patch.config ?? n.data.config;
        return { ...n, data: { ...n.data, label: patch.label ?? n.data.label, config, summary: summarize(n.data.nodeType, config, agents) } };
      }),
    );
  const deleteNode = (nodeId: string) => {
    setNodes((ns) => ns.filter((n) => n.id !== nodeId));
    setEdges((es) => es.filter((e) => e.source !== nodeId && e.target !== nodeId));
    setSelected(null);
  };
  const selectNode = (nodeId: string) => {
    setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === nodeId })));
    setSelected(nodeId);
  };

  const save = useMutation({
    mutationFn: () => api<Workflow>(path(`/workflows/${workflow.id}`), { method: "PUT", body: { name, description, settings, graph, note } }),
    onSuccess: (wf) => {
      setSavedKey(currentKey);
      setVersion(wf.version);
      setNote("");
      if (wf.validation) setValidation(wf.validation);
      queryClient.invalidateQueries({ queryKey: ["ws", wsId, "workflows"] });
      queryClient.invalidateQueries({ queryKey: ["ws", wsId, "workflow", workflow.id] });
      queryClient.invalidateQueries({ queryKey: ["ws", wsId, "workflow-versions", workflow.id] });
      toast.success(wf.version !== version ? `Saved as version ${wf.version}` : "Saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const loadVersion = (g: Graph, v: number) => {
    setNodes(g.nodes.map((n) => toFlowNode(n, meta, agents)));
    setEdges(g.edges.map(toFlowEdge));
    setSelected(null);
    setNote(`Restored from v${v}`);
    toast.info(`Loaded v${v}. Save to make it the current version.`);
  };

  const startNode = nodes.find((n) => n.data.nodeType === "start");
  const startFields = ((startNode?.data.config.fields as StartField[] | undefined) ?? []).filter((f) => f.name);
  const sample = templates.find((t) => t.key === workflow.template_key)?.sample_input ?? {};
  const runBlocked = dirty ? "Save your changes first — runs use the latest saved version." : validation && !validation.valid ? "Fix the validation errors before running." : null;
  const selectedNode = nodes.find((n) => n.id === selected);

  return (
    <div className="flex h-[calc(100dvh-5.5rem)] flex-col gap-3 lg:h-[calc(100dvh-1.5rem)]">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" size="icon" asChild>
          <Link to="/app/workflows" aria-label="Back to workflows">
            <ArrowLeft />
          </Link>
        </Button>
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-lg font-semibold text-slate-900">{name || "Untitled workflow"}</h1>
          <p className="text-xs text-slate-500">
            {version ? `v${version}` : "not saved yet"} · {nodes.length} steps
            {dirty && <span className="ml-1 font-medium text-amber-700">· unsaved changes</span>}
            {workflow.last_execution && (
              <span className="ml-2 inline-flex items-center gap-1">
                last run <StatusBadge status={workflow.last_execution.status} />
              </span>
            )}
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => setVersionsOpen(true)}>
          <History /> Versions
        </Button>
        {!readOnly && (
          <>
            <Input aria-label="Version note" placeholder="Version note (optional)" value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} className="hidden h-8 w-52 text-xs md:block" />
            <Button size="sm" variant="outline" onClick={() => save.mutate()} loading={save.isPending} disabled={!dirty || !name.trim()}>
              <Save /> Save
            </Button>
          </>
        )}
        {can("operator") && (
          <Button size="sm" onClick={() => setRunOpen(true)} disabled={Boolean(runBlocked)} title={runBlocked ?? undefined}>
            <Play /> Run
          </Button>
        )}
      </div>
      {meta.providers.length > 0 && agents.length === 0 && nodes.some((n) => n.data.nodeType === "agent") && (
        <Alert tone="warning">This workflow uses Agent steps but the workspace has no agents. Create one under Agents first.</Alert>
      )}
      <div className="grid min-h-0 flex-1 gap-3 lg:grid-cols-[170px_minmax(0,1fr)_300px] xl:grid-cols-[200px_minmax(0,1fr)_340px]">
        <aside className="hidden overflow-y-auto rounded-xl border border-slate-200 bg-slate-50 p-3 lg:block" aria-label="Step palette">
          <Palette meta={meta} onAdd={(t) => addNode(t)} disabled={readOnly} />
        </aside>
        <div ref={wrapper} className="min-h-[420px] overflow-hidden rounded-xl border border-slate-200 bg-white" onDragOver={(e) => e.preventDefault()} onDrop={onDrop}>
          <ReactFlow<AFNode, Edge>
            nodes={displayNodes}
            edges={displayEdges}
            nodeTypes={nodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            isValidConnection={isValidConnection}
            onPaneClick={() => setSelected(null)}
            nodesDraggable={!readOnly}
            nodesConnectable={!readOnly}
            deleteKeyCode={readOnly ? null : ["Backspace", "Delete"]}
            fitView
            fitViewOptions={{ padding: 0.2, maxZoom: 1 }}
            minZoom={0.2}
            proOptions={{ hideAttribution: false }}
          >
            <Background gap={20} />
            <Controls showInteractive={false} />
            <MiniMap pannable zoomable className="!hidden xl:!block" />
          </ReactFlow>
        </div>
        <aside className="overflow-y-auto rounded-xl border border-slate-200 bg-white p-4" aria-label={selectedNode ? "Step settings" : "Workflow settings"}>
          {selectedNode ? (
            <>
              <button type="button" className="mb-3 text-xs text-indigo-700 hover:underline" onClick={() => selectNode("")}>
                ← Workflow settings
              </button>
              <ConfigPanel
                key={selectedNode.id}
                node={{ id: selectedNode.id, type: selectedNode.data.nodeType, label: selectedNode.data.label, position: selectedNode.position, config: selectedNode.data.config }}
                meta={meta}
                agents={agents}
                credentials={credentials}
                readOnly={readOnly}
                errors={errorNodes.get(selectedNode.id) ?? []}
                onChange={(config) => updateNode(selectedNode.id, { config })}
                onLabel={(label) => updateNode(selectedNode.id, { label })}
                onDelete={() => deleteNode(selectedNode.id)}
              />
            </>
          ) : (
            <WorkflowPanel
              name={name}
              description={description}
              settings={settings}
              validation={validation}
              readOnly={readOnly}
              limits={{ ...(workspace?.limits ?? {}) } as Record<string, number>}
              onSelectNode={selectNode}
              onChange={(p) => {
                if (p.name !== undefined) setName(p.name);
                if (p.description !== undefined) setDescription(p.description);
                if (p.settings !== undefined) setSettings(p.settings);
              }}
            />
          )}
        </aside>
      </div>
      <RunDialog open={runOpen} onOpenChange={setRunOpen} workflowId={workflow.id} fields={startFields} sample={sample} disabledReason={runBlocked} />
      <VersionsDialog open={versionsOpen} onOpenChange={setVersionsOpen} workflowId={workflow.id} onLoad={loadVersion} readOnly={readOnly} />
    </div>
  );
}

export default function WorkflowBuilderPage() {
  const { workflowId = "" } = useParams();
  const { id, path, can } = useWorkspace();
  const navigate = useNavigate();
  const meta = useMeta();
  const agents = useAgents();
  const workflow = useQuery({
    queryKey: ["ws", id, "workflow", workflowId],
    queryFn: () => api<Workflow>(path(`/workflows/${workflowId}`)),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  const credentials = useQuery({
    queryKey: ["ws", id, "credentials"],
    queryFn: () => api<{ items: Credential[] }>(path("/credentials")),
    enabled: can("builder"),
  });
  const templates = useQuery({ queryKey: ["workflow-templates"], queryFn: () => api<WorkflowTemplate[]>("/api/workflow-templates") });
  useDocumentTitle(workflow.data?.name ?? "Workflow");

  if (workflow.isError) {
    return (
      <div className="mx-auto max-w-xl py-10">
        <QueryError error={workflow.error} onRetry={() => workflow.refetch()} />
        <Button variant="outline" className="mt-4" onClick={() => navigate("/app/workflows")}>
          Back to workflows
        </Button>
      </div>
    );
  }
  if (!workflow.data || !meta.data || agents.isLoading) return <Skeleton className="h-[80vh]" />;
  return (
    <ReactFlowProvider>
      <Builder
        key={workflow.data.id}
        workflow={workflow.data}
        meta={meta.data}
        agents={agents.data ?? []}
        credentials={credentials.data?.items ?? []}
        templates={templates.data ?? []}
      />
    </ReactFlowProvider>
  );
}
