import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, LayoutTemplate, MoreHorizontal, Plus, Trash2, Workflow as WorkflowIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { QueryError, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import {
  ConfirmDialog,
  Dialog,
  DialogContent,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/overlay";
import { Card, EmptyState, Field, Input, PageHeader, Skeleton, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useWorkflows } from "@/lib/hooks";
import type { Workflow } from "@/lib/types";
import { timeAgo } from "@/lib/utils";

function NewWorkflowDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { id, path } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const create = useMutation({
    mutationFn: () => api<Workflow>(path("/workflows"), { body: { name, description } }),
    onSuccess: (wf) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "workflows"] });
      onOpenChange(false);
      navigate(`/app/workflows/${wf.id}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="New workflow" description="Starts with a Start and an End node. Add steps in the builder.">
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor="wf-name">
            <Input id="wf-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required autoFocus />
          </Field>
          <Field label="Description" htmlFor="wf-desc">
            <Textarea id="wf-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
          </Field>
          <div className="flex justify-end">
            <Button type="submit" loading={create.isPending} disabled={!name.trim()}>
              Create and open builder
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function WorkflowRow({ wf }: { wf: Workflow }) {
  const { id, path, can } = useWorkspace();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["ws", id, "workflows"] });
  const duplicate = useMutation({
    mutationFn: () => api<Workflow>(path(`/workflows/${wf.id}/duplicate`), { method: "POST" }),
    onSuccess: (w) => {
      refresh();
      navigate(`/app/workflows/${w.id}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/workflows/${wf.id}`), { method: "DELETE" }),
    onSuccess: () => {
      setConfirm(false);
      refresh();
      toast.success("Workflow deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <li className="flex items-center gap-3 px-4 py-3">
      <div className="rounded-lg bg-indigo-50 p-2 text-indigo-600">
        <WorkflowIcon className="size-4" />
      </div>
      <div className="min-w-0 flex-1">
        <Link to={`/app/workflows/${wf.id}`} className="block truncate font-medium text-slate-900 hover:underline">
          {wf.name}
        </Link>
        <p className="truncate text-xs text-slate-500">
          {wf.description ? `${wf.description} · ` : ""}v{wf.version ?? 0} · {wf.node_count} nodes · updated {timeAgo(wf.updated_at)}
        </p>
      </div>
      {wf.last_execution ? (
        <span className="hidden items-center gap-2 text-xs text-slate-500 sm:flex">
          last run {timeAgo(wf.last_execution.created_at)} <StatusBadge status={wf.last_execution.status} />
        </span>
      ) : (
        <span className="hidden text-xs text-slate-400 sm:block">never run</span>
      )}
      {can("builder") && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" aria-label={`Actions for ${wf.name}`}>
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => duplicate.mutate()}>
              <Copy /> Duplicate
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => setConfirm(true)} className="text-red-600">
              <Trash2 /> Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={`Delete “${wf.name}”?`}
        description="All versions and the run history of this workflow are deleted. Active runs must finish or be cancelled first."
        confirmLabel="Delete"
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </li>
  );
}

export default function WorkflowsPage() {
  useDocumentTitle("Workflows");
  const { can } = useWorkspace();
  const workflows = useWorkflows();
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(params.get("new") === "1");
  const setDialog = (o: boolean) => {
    setOpen(o);
    if (!o && params.has("new")) setParams({}, { replace: true });
  };
  return (
    <>
      <PageHeader
        title="Workflows"
        description="Directed graphs of agents, model calls, data steps and human checkpoints. Every save creates an immutable version."
        actions={
          can("builder") && (
            <>
              <Button variant="outline" asChild>
                <Link to="/app/templates">
                  <LayoutTemplate /> From template
                </Link>
              </Button>
              <Button onClick={() => setDialog(true)}>
                <Plus /> New workflow
              </Button>
            </>
          )
        }
      />
      {workflows.isError && <QueryError error={workflows.error} onRetry={() => workflows.refetch()} />}
      {workflows.isLoading ? (
        <Skeleton className="h-64" />
      ) : workflows.data?.length ? (
        <Card>
          <ul className="divide-y divide-slate-100">
            {workflows.data.map((wf) => (
              <WorkflowRow key={wf.id} wf={wf} />
            ))}
          </ul>
        </Card>
      ) : (
        <EmptyState
          icon={<WorkflowIcon />}
          title="No workflows yet"
          description="Start from one of the six example workflows, or build your own from scratch."
          action={
            can("builder") && (
              <Button asChild>
                <Link to="/app/templates">Browse templates</Link>
              </Button>
            )
          }
        />
      )}
      <NewWorkflowDialog open={open} onOpenChange={setDialog} />
    </>
  );
}
