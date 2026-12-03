import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { History } from "lucide-react";
import { useSearchParams } from "react-router";
import { ACTIVE_STATUSES, QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Card, EmptyState, Field, PageHeader, Select, Skeleton } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useWorkflows } from "@/lib/hooks";
import type { Execution } from "@/lib/types";
import { ExecutionRow } from "./Dashboard";

const PAGE = 25;
const STATUSES = ["queued", "running", "waiting", "completed", "failed", "cancelled"];

export default function ExecutionsPage() {
  useDocumentTitle("Executions");
  const { id, path } = useWorkspace();
  const workflows = useWorkflows();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const workflowId = params.get("workflow") ?? "";
  const page = Math.max(0, Number(params.get("page") ?? 0) || 0);
  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key !== "page") next.delete("page");
    setParams(next, { replace: true });
  };
  const qs = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE) });
  if (status) qs.set("status", status);
  if (workflowId) qs.set("workflow_id", workflowId);
  const q = useQuery({
    queryKey: ["ws", id, "executions", status, workflowId, page],
    queryFn: () => api<{ total: number; items: Execution[] }>(path(`/executions?${qs}`)),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (query.state.data?.items.some((e) => ACTIVE_STATUSES.includes(e.status)) ? 4000 : false),
  });
  const total = q.data?.total ?? 0;
  return (
    <>
      <PageHeader title="Executions" description="Every workflow run with its status, duration, token usage and estimated cost." />
      <Card className="mb-4 flex flex-col gap-3 p-4 sm:flex-row">
        <Field label="Status" htmlFor="ex-status" className="sm:w-48">
          <Select id="ex-status" value={status} onChange={(e) => setParam("status", e.target.value)}>
            <option value="">All statuses</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Workflow" htmlFor="ex-wf" className="sm:w-72">
          <Select id="ex-wf" value={workflowId} onChange={(e) => setParam("workflow", e.target.value)}>
            <option value="">All workflows</option>
            {workflows.data?.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </Select>
        </Field>
      </Card>
      {q.isError && <QueryError error={q.error} onRetry={() => q.refetch()} />}
      {q.isLoading ? (
        <Skeleton className="h-64" />
      ) : q.data?.items.length ? (
        <>
          <Card>
            <ul className="divide-y divide-slate-100">
              {q.data.items.map((e) => (
                <ExecutionRow key={e.id} e={e} />
              ))}
            </ul>
          </Card>
          <div className="mt-4 flex items-center justify-between text-sm text-slate-500">
            <span>
              {page * PAGE + 1}–{Math.min(total, (page + 1) * PAGE)} of {total}
            </span>
            <div className="flex gap-2">
              <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setParam("page", String(page - 1))}>
                Previous
              </Button>
              <Button variant="outline" size="sm" disabled={(page + 1) * PAGE >= total} onClick={() => setParam("page", String(page + 1))}>
                Next
              </Button>
            </div>
          </div>
        </>
      ) : (
        <EmptyState icon={<History />} title="No runs found" description={status || workflowId ? "Try another filter." : "Run a workflow from the builder to see it here."} />
      )}
    </>
  );
}
