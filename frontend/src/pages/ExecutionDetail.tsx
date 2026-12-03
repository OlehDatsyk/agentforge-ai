import "@xyflow/react/dist/style.css";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Background, Controls, type Edge, ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { ArrowLeft, Ban, ChevronRight, Coins, Cpu, Footprints, RotateCcw, Timer, Trash2, Wrench } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { ApprovalCard } from "@/components/ApprovalCard";
import { type AFNode, nodeTypes } from "@/components/builder/FlowNode";
import { ACTIVE_STATUSES, DataView, QueryError, StatCard, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Alert, Badge, Card, CardContent, CardHeader, CardTitle, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useMeta } from "@/lib/hooks";
import type { Execution, ExecutionDetail, LogEntry, Meta, NodeExecution } from "@/lib/types";
import { cn, formatCost, formatDate, formatDuration, formatNumber, timeAgo } from "@/lib/utils";

function RunGraph({ detail, meta, onSelect }: { detail: ExecutionDetail; meta: Meta; onSelect: (key: string) => void }) {
  const status = useMemo(() => new Map(detail.nodes.map((n) => [n.node_key, n.status])), [detail.nodes]);
  const nodes: AFNode[] = useMemo(
    () =>
      (detail.graph?.nodes ?? []).map((n) => {
        const tm = meta.node_types.find((t) => t.type === n.type);
        return {
          id: n.id,
          type: "af",
          position: n.position,
          draggable: false,
          connectable: false,
          data: {
            label: n.label,
            nodeType: n.type,
            category: tm?.category ?? "flow",
            typeLabel: tm?.label ?? n.type,
            handles: tm?.handles ?? [null],
            config: n.config,
            status: status.get(n.id) ?? (detail.current_node === n.id ? "running" : undefined),
          },
        };
      }),
    [detail.graph, detail.current_node, meta, status],
  );
  const branchTaken = useMemo(() => new Map(detail.nodes.map((n) => [n.node_key, n.branch])), [detail.nodes]);
  const edges: Edge[] = useMemo(
    () =>
      (detail.graph?.edges ?? []).map((e) => {
        const src = status.get(e.source);
        const taken = src === "completed" && (!e.sourceHandle || branchTaken.get(e.source) === e.sourceHandle);
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          sourceHandle: e.sourceHandle ?? null,
          label: e.sourceHandle ?? undefined,
          animated: taken && status.get(e.target) === "running",
          style: { stroke: taken ? "#4f46e5" : "#cbd5e1", strokeWidth: taken ? 2.5 : 1.5 },
        };
      }),
    [detail.graph, status, branchTaken],
  );
  return (
    <div className="h-[420px] overflow-hidden rounded-xl border border-slate-200 bg-white">
      <ReactFlow<AFNode, Edge>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        deleteKeyCode={null}
        onNodeClick={(_, n) => onSelect(n.id)}
        fitView
        fitViewOptions={{ padding: 0.15, maxZoom: 1 }}
        minZoom={0.2}
      >
        <Background gap={20} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

function NodeRow({ n, open, onToggle }: { n: NodeExecution; open: boolean; onToggle: () => void }) {
  const tools = n.details?.tool_calls ?? [];
  return (
    <li id={`node-${n.node_key}`} className={cn(open && "bg-slate-50/60")}>
      <button type="button" onClick={onToggle} aria-expanded={open} className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-slate-50">
        <ChevronRight className={cn("size-4 shrink-0 text-slate-400 transition", open && "rotate-90")} />
        <span className="w-6 text-xs tabular-nums text-slate-400">#{n.sequence}</span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-slate-900">{n.label}</p>
          <p className="truncate text-xs text-slate-500">
            {n.node_type}
            {n.model && ` · ${n.provider}/${n.model}`}
            {n.input_tokens + n.output_tokens > 0 && ` · ${formatNumber(n.input_tokens + n.output_tokens)} tokens`}
            {n.duration_seconds != null && ` · ${formatDuration(n.duration_seconds)}`}
            {n.attempts > 1 && ` · ${n.attempts} attempts`}
            {n.branch && ` · branch: ${n.branch}`}
            {tools.length > 0 && ` · ${tools.length} tool call${tools.length === 1 ? "" : "s"}`}
          </p>
        </div>
        <StatusBadge status={n.status} />
      </button>
      {open && (
        <div className="space-y-3 px-4 pb-4 pl-14">
          {n.error && <Alert tone="error">{n.error}</Alert>}
          <div className="grid gap-3 lg:grid-cols-2">
            <div>
              <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">Input</p>
              <DataView value={n.input} maxHeight="max-h-72" />
            </div>
            <div>
              <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">Output</p>
              <DataView value={n.output} maxHeight="max-h-72" />
            </div>
          </div>
          {tools.length > 0 && (
            <div>
              <p className="mb-1 flex items-center gap-1 text-xs font-medium uppercase tracking-wide text-slate-500">
                <Wrench className="size-3" /> Tool calls
              </p>
              <ul className="space-y-2">
                {tools.map((t, i) => (
                  <li key={i} className="rounded-lg border border-slate-200 bg-white p-2 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-medium">{t.tool}</span>
                      {t.error || t.ok === false ? <Badge tone="red">{t.error === "not permitted" ? "refused" : "failed"}</Badge> : <Badge tone="green">ok</Badge>}
                      {t.duration_ms != null && <span className="text-slate-400">{t.duration_ms} ms</span>}
                    </div>
                    {t.arguments !== undefined && <DataView value={t.arguments} className="mt-1" maxHeight="max-h-32" />}
                    {t.error && <p className="mt-1 text-red-700">{t.error}</p>}
                    {t.result_preview && <p className="mt-1 line-clamp-4 whitespace-pre-wrap text-slate-600">{t.result_preview}</p>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {n.retry_history.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">Retry history</p>
              <ul className="space-y-1 text-xs text-slate-600">
                {n.retry_history.map((r) => (
                  <li key={r.attempt}>
                    Attempt {r.attempt} ({formatDate(r.at)}): {r.error}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {n.estimated_cost_usd > 0 && <p className="text-xs text-slate-500">Estimated cost {formatCost(n.estimated_cost_usd)}</p>}
        </div>
      )}
    </li>
  );
}

const LEVEL_STYLE: Record<string, string> = { info: "text-slate-300", warning: "text-amber-300", error: "text-red-300" };

function Logs({ executionId, active }: { executionId: string; active: boolean }) {
  const { path } = useWorkspace();
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const lastId = useRef(0);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        // Drain in pages until caught up, then wait.
        for (;;) {
          const res = await api<{ items: LogEntry[] }>(path(`/executions/${executionId}/logs?after_id=${lastId.current}&limit=500`));
          if (stopped) return;
          if (!res.items.length) break;
          lastId.current = res.items[res.items.length - 1].id;
          setLogs((prev) => [...prev, ...res.items].slice(-2000));
          if (res.items.length < 500) break;
        }
        setError(null);
      } catch (e) {
        if (!stopped) setError(errorMessage(e));
      }
      if (!stopped && active) timer = setTimeout(poll, 2500);
    };
    poll();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
    // path is derived from the workspace id; executionId/active drive polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [executionId, active]);
  return (
    <div>
      {error && <Alert tone="error" className="mb-2">{error}</Alert>}
      <div className="max-h-[480px] overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-xs" role="log" aria-live="polite">
        {logs.length === 0 ? (
          <p className="text-slate-400">No log entries yet.</p>
        ) : (
          logs.map((l) => (
            <div key={l.id} className={cn("whitespace-pre-wrap break-words py-0.5", LEVEL_STYLE[l.level])}>
              <span className="text-slate-500">{new Date(l.created_at).toLocaleTimeString()}</span> <span className="text-indigo-300">{l.event}</span>
              {l.node_key && <span className="text-slate-400"> [{l.node_key}]</span>} {l.message}
            </div>
          ))
        )}
      </div>
    </div>
  );
}

export default function ExecutionDetailPage() {
  const { executionId = "" } = useParams();
  const { id, path, can } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const meta = useMeta();
  const [openNode, setOpenNode] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const q = useQuery({
    queryKey: ["ws", id, "execution", executionId],
    queryFn: () => api<ExecutionDetail>(path(`/executions/${executionId}`)),
    refetchInterval: (query) => (query.state.data && ACTIVE_STATUSES.includes(query.state.data.status) ? 2000 : false),
  });
  useDocumentTitle(q.data ? `Run · ${q.data.workflow_name ?? "workflow"}` : "Run");
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["ws", id] });
  const cancel = useMutation({
    mutationFn: () => api<Execution>(path(`/executions/${executionId}/cancel`), { method: "POST" }),
    onSuccess: () => {
      refresh();
      toast.success("Cancellation requested");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const rerun = useMutation({
    mutationFn: () => api<Execution>(path(`/executions/${executionId}/rerun`), { method: "POST" }),
    onSuccess: (ex) => {
      refresh();
      toast.success("New run started with the same input");
      navigate(`/app/executions/${ex.id}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/executions/${executionId}`), { method: "DELETE" }),
    onSuccess: () => {
      refresh();
      toast.success("Run deleted");
      navigate("/app/executions");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  if (!d || !meta.data) return <Skeleton className="h-[70vh]" />;
  const active = ACTIVE_STATUSES.includes(d.status);
  const pending = d.approvals.filter((a) => a.status === "pending");
  const limits = d.limits ?? {};
  const selectNode = (key: string) => {
    setOpenNode(key);
    requestAnimationFrame(() => document.getElementById(`node-${key}`)?.scrollIntoView({ behavior: "smooth", block: "center" }));
  };
  return (
    <>
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <Link to="/app/executions" className="mb-2 inline-flex items-center gap-1 text-xs text-slate-500 hover:text-slate-900">
            <ArrowLeft className="size-3" /> Executions
          </Link>
          <h1 className="flex flex-wrap items-center gap-2 text-xl font-semibold text-slate-900">
            {d.workflow_name ?? "Workflow"} <StatusBadge status={d.status} />
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            <Link to={`/app/workflows/${d.workflow_id}`} className="text-indigo-700 hover:underline">
              v{d.version}
            </Link>
            {!d.is_latest_version && " (older version)"} · started {timeAgo(d.started_at ?? d.created_at)}
            {d.finished_at && ` · finished ${formatDate(d.finished_at)}`}
            {d.cancel_requested && active && " · cancelling…"}
          </p>
        </div>
        {can("operator") && (
          <div className="flex flex-wrap gap-2">
            {active && (
              <Button variant="outline" onClick={() => cancel.mutate()} loading={cancel.isPending} disabled={d.cancel_requested}>
                <Ban /> Cancel
              </Button>
            )}
            {!active && (
              <Button variant="outline" onClick={() => rerun.mutate()} loading={rerun.isPending}>
                <RotateCcw /> Run again
              </Button>
            )}
            {!active && can("admin") && (
              <Button variant="ghost" size="icon" aria-label="Delete run" onClick={() => setConfirmDelete(true)}>
                <Trash2 />
              </Button>
            )}
          </div>
        )}
      </div>

      {d.error && (
        <Alert tone={d.status === "cancelled" ? "warning" : "error"} title={d.status === "cancelled" ? "Cancelled" : "Run failed"} className="mb-4">
          {d.error}
        </Alert>
      )}

      <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Steps" value={`${d.steps_used}${limits.max_steps ? ` / ${limits.max_steps}` : ""}`} icon={<Footprints />} />
        <StatCard label="AI requests" value={`${d.ai_requests_used}${limits.max_ai_requests ? ` / ${limits.max_ai_requests}` : ""}`} icon={<Cpu />} />
        <StatCard label="Tokens" value={formatNumber(d.tokens_used)} hint={limits.max_tokens ? `limit ${formatNumber(limits.max_tokens)}` : undefined} icon={<Coins />} />
        <StatCard
          label="Duration"
          value={formatDuration(d.wall_seconds ?? d.active_seconds)}
          hint={`${formatCost(d.estimated_cost_usd)} estimated cost`}
          icon={<Timer />}
        />
      </div>

      {pending.length > 0 && (
        <div className="mb-6 space-y-4">
          <h2 className="text-sm font-semibold text-slate-900">Waiting for a decision</h2>
          {pending.map((a) => (
            <ApprovalCard key={a.id} approval={a} showRunLink={false} />
          ))}
        </div>
      )}

      {d.graph && (
        <div className="mb-6">
          <ReactFlowProvider>
            <RunGraph detail={d} meta={meta.data} onSelect={selectNode} />
          </ReactFlowProvider>
        </div>
      )}

      <Tabs defaultValue="steps">
        <TabsList className="mb-4">
          <TabsTrigger value="steps">Steps ({d.nodes.length})</TabsTrigger>
          <TabsTrigger value="output">Input &amp; output</TabsTrigger>
          <TabsTrigger value="logs">Logs</TabsTrigger>
          <TabsTrigger value="approvals">Approvals ({d.approvals.length})</TabsTrigger>
        </TabsList>
        <TabsContent value="steps">
          <Card>
            {d.nodes.length === 0 ? (
              <p className="p-4 text-sm text-slate-500">{active ? "Waiting for a worker to start the run…" : "No steps ran."}</p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {d.nodes.map((n) => (
                  <NodeRow key={n.id} n={n} open={openNode === n.node_key} onToggle={() => setOpenNode(openNode === n.node_key ? null : n.node_key)} />
                ))}
              </ul>
            )}
          </Card>
        </TabsContent>
        <TabsContent value="output">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Run input</CardTitle>
              </CardHeader>
              <CardContent>
                <DataView value={d.input} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Result</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                {d.output?.result === undefined && !d.output?.outputs ? <p className="text-sm text-slate-500">No result yet.</p> : <DataView value={d.output.result} />}
                {d.output?.outputs &&
                  Object.entries(d.output.outputs).map(([k, v]) => (
                    <div key={k}>
                      <p className="mb-1 font-mono text-xs text-slate-500">{k}</p>
                      <DataView value={v} maxHeight="max-h-48" />
                    </div>
                  ))}
              </CardContent>
            </Card>
          </div>
          {d.cost_is_estimate && <p className="mt-3 text-xs text-slate-500">Costs are estimates from public list prices and token counts reported by the provider. Check your provider's billing for exact amounts.</p>}
        </TabsContent>
        <TabsContent value="logs">
          <Logs executionId={d.id} active={active} />
        </TabsContent>
        <TabsContent value="approvals">
          {d.approvals.length === 0 ? (
            <p className="text-sm text-slate-500">This run did not request any approval or input.</p>
          ) : (
            <div className="space-y-4">
              {d.approvals.map((a) => (
                <ApprovalCard key={a.id} approval={a} showRunLink={false} />
              ))}
            </div>
          )}
        </TabsContent>
      </Tabs>
      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Delete this run?"
        description="The run, its step records, logs and approval history are deleted. Token and cost usage records are kept for usage reporting."
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </>
  );
}
