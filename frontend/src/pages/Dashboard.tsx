import { useQuery } from "@tanstack/react-query";
import { Activity, AlertTriangle, Bot, CheckCircle2, Coins, Hand, LayoutTemplate, Plus, Workflow } from "lucide-react";
import { Link } from "react-router";
import { QueryError, SimulatedNotice, StatCard, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Card, CardContent, CardHeader, CardTitle, EmptyState, PageHeader, Progress, Skeleton } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { Dashboard, Execution } from "@/lib/types";
import { formatCost, formatDuration, formatNumber, timeAgo } from "@/lib/utils";

export function ExecutionRow({ e }: { e: Execution }) {
  return (
    <li>
      <Link to={`/app/executions/${e.id}`} className="flex items-center gap-3 px-4 py-3 hover:bg-slate-50">
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-slate-900">{e.workflow_name ?? "Workflow"}</p>
          <p className="truncate text-xs text-slate-500">
            {timeAgo(e.created_at)} · {formatDuration(e.wall_seconds)} · {formatNumber(e.tokens_used)} tokens
            {e.error ? ` · ${e.error}` : ""}
          </p>
        </div>
        <StatusBadge status={e.status} />
      </Link>
    </li>
  );
}

export default function DashboardPage() {
  useDocumentTitle("Dashboard");
  const { id, path, workspace, can } = useWorkspace();
  const q = useQuery({
    queryKey: ["ws", id, "dashboard"],
    queryFn: () => api<Dashboard>(path("/dashboard")),
    refetchInterval: (query) => ((query.state.data?.counts.executions_active ?? 0) > 0 ? 5000 : false),
  });
  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  return (
    <>
      <PageHeader
        title="Dashboard"
        description={`Overview of ${workspace.name}`}
        actions={
          can("builder") && (
            <>
              <Button variant="outline" asChild>
                <Link to="/app/templates">
                  <LayoutTemplate /> Templates
                </Link>
              </Button>
              <Button asChild>
                <Link to="/app/workflows?new=1">
                  <Plus /> New workflow
                </Link>
              </Button>
            </>
          )
        }
      />
      {!d ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
      ) : (
        <div className="space-y-6">
          {!d.ai_available && <SimulatedNotice />}
          {d.usage.warnings.map((w) => (
            <Alert key={w} tone="warning" title="Usage warning">
              {w}
            </Alert>
          ))}
          {d.counts.pending_approvals > 0 && (
            <Alert tone="info" title={`${d.counts.pending_approvals} request(s) waiting for a decision`}>
              <Link to="/app/approvals" className="font-medium underline">
                Review approvals
              </Link>
            </Alert>
          )}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Agents" value={formatNumber(d.counts.agents)} icon={<Bot />} />
            <StatCard label="Workflows" value={formatNumber(d.counts.workflows)} icon={<Workflow />} />
            <StatCard
              label="Runs this month"
              value={formatNumber(d.this_month.executions)}
              hint={`${d.counts.executions_active} active now`}
              icon={<Activity />}
            />
            <StatCard
              label="Success rate"
              value={d.this_month.success_rate === null ? "—" : `${Math.round(d.this_month.success_rate * 100)}%`}
              hint={`${d.this_month.completed} completed · ${d.this_month.failed} failed`}
              icon={<CheckCircle2 />}
            />
            <StatCard
              label="Avg. run duration"
              value={formatDuration(d.this_month.avg_duration_seconds)}
              hint="Completed runs this month"
              icon={<Activity />}
            />
            <StatCard
              label="Tokens this month"
              value={formatNumber(d.usage.meters.monthly_tokens.used)}
              hint={`of ${formatNumber(d.usage.meters.monthly_tokens.limit)}`}
              icon={<Coins />}
            />
            <StatCard
              label="Estimated cost"
              value={formatCost(d.usage.meters.monthly_cost_usd.used)}
              hint={`budget $${d.usage.meters.monthly_cost_usd.limit} · estimate`}
              icon={<Coins />}
            />
            <StatCard label="Pending approvals" value={formatNumber(d.counts.pending_approvals)} icon={<Hand />} />
          </div>

          <div className="grid gap-6 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader className="flex flex-row items-center justify-between">
                <CardTitle>Recent runs</CardTitle>
                <Link to="/app/executions" className="text-sm text-indigo-600 hover:underline">
                  View all
                </Link>
              </CardHeader>
              {d.recent_executions.length ? (
                <ul className="divide-y divide-slate-100 border-t border-slate-100">
                  {d.recent_executions.map((e) => (
                    <ExecutionRow key={e.id} e={e} />
                  ))}
                </ul>
              ) : (
                <CardContent>
                  <EmptyState
                    icon={<Workflow />}
                    title="No runs yet"
                    description="Create a workflow from a template and run it — it works without AI keys using the simulated provider."
                    action={
                      can("builder") && (
                        <Button asChild>
                          <Link to="/app/templates">Browse templates</Link>
                        </Button>
                      )
                    }
                  />
                </CardContent>
              )}
            </Card>
            <div className="space-y-6">
              <Card>
                <CardHeader>
                  <CardTitle>Monthly budget</CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  {(
                    [
                      ["Tokens", d.usage.meters.monthly_tokens, formatNumber],
                      ["Estimated cost", d.usage.meters.monthly_cost_usd, (n: number) => `$${n.toFixed(2)}`],
                      ["Runs (24 h)", d.usage.meters.executions_24h, formatNumber],
                    ] as const
                  ).map(([label, m, fmt]) => (
                    <div key={label}>
                      <div className="mb-1 flex justify-between text-sm">
                        <span className="text-slate-600">{label}</span>
                        <span className="tabular-nums text-slate-900">
                          {fmt(m.used)} / {fmt(m.limit)}
                        </span>
                      </div>
                      <Progress value={m.ratio} label={label} tone={m.ratio >= 1 ? "red" : m.ratio >= 0.8 ? "amber" : "indigo"} />
                    </div>
                  ))}
                  <p className="text-xs text-slate-500">Costs are estimates based on provider list prices.</p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <AlertTriangle className="size-4 text-red-500" /> Recent failures
                  </CardTitle>
                </CardHeader>
                {d.recent_failures.length ? (
                  <ul className="divide-y divide-slate-100 border-t border-slate-100">
                    {d.recent_failures.map((e) => (
                      <ExecutionRow key={e.id} e={e} />
                    ))}
                  </ul>
                ) : (
                  <CardContent>
                    <p className="text-sm text-slate-500">No failed runs.</p>
                  </CardContent>
                )}
              </Card>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
