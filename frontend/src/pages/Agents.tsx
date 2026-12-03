import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Copy, MoreHorizontal, Plus, Trash2, Wrench } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/overlay";
import { Badge, Card, EmptyState, PageHeader, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useAgents, useDocumentTitle } from "@/lib/hooks";
import type { Agent, AgentTemplate } from "@/lib/types";
import { timeAgo } from "@/lib/utils";

export const PROVIDER_LABEL: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  gemini: "Gemini",
  simulated: "Simulated",
};

function AgentCard({ agent }: { agent: Agent }) {
  const { id, path, can } = useWorkspace();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["ws", id, "agents"] });
  const duplicate = useMutation({
    mutationFn: () => api<Agent>(path(`/agents/${agent.id}/duplicate`), { method: "POST" }),
    onSuccess: (a) => {
      refresh();
      toast.success(`Created “${a.name}”`);
      navigate(`/app/agents/${a.id}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/agents/${agent.id}`), { method: "DELETE" }),
    onSuccess: () => {
      setConfirm(false);
      refresh();
      toast.success("Agent deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const cfg = agent.config;
  return (
    <Card className="flex flex-col p-4">
      <div className="flex items-start gap-3">
        <div className="rounded-lg bg-indigo-50 p-2 text-indigo-600">
          <Bot className="size-5" />
        </div>
        <div className="min-w-0 flex-1">
          <Link to={`/app/agents/${agent.id}`} className="block truncate font-semibold text-slate-900 hover:underline">
            {agent.name}
          </Link>
          <p className="truncate text-sm text-slate-500">{agent.role || "No role set"}</p>
        </div>
        {can("builder") && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label={`Actions for ${agent.name}`}>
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
      </div>
      {agent.description && <p className="mt-3 line-clamp-2 text-sm text-slate-600">{agent.description}</p>}
      <div className="mt-3 flex flex-wrap gap-1.5">
        {cfg && (
          <Badge tone={cfg.provider === "simulated" ? "amber" : "indigo"}>
            {PROVIDER_LABEL[cfg.provider]} · {cfg.model}
          </Badge>
        )}
        {cfg?.tools.length ? (
          <Badge>
            <Wrench /> {cfg.tools.length} tool{cfg.tools.length === 1 ? "" : "s"}
          </Badge>
        ) : null}
        {cfg && cfg.memory_mode !== "none" && <Badge tone="blue">memory: {cfg.memory_mode}</Badge>}
        {cfg?.output_format === "json" && <Badge>JSON output</Badge>}
      </div>
      <p className="mt-auto pt-3 text-xs text-slate-400">
        v{cfg?.version ?? 0} · used in {agent.workflow_count} workflow{agent.workflow_count === 1 ? "" : "s"} · updated {timeAgo(agent.updated_at)}
      </p>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={`Delete “${agent.name}”?`}
        description="Past runs keep their history. Workflows that still use this agent must be updated first."
        confirmLabel="Delete"
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </Card>
  );
}

function TemplatePicker() {
  const { id, path } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const templates = useQuery({ queryKey: ["agent-templates"], queryFn: () => api<AgentTemplate[]>("/api/agent-templates") });
  const create = useMutation({
    mutationFn: (t: AgentTemplate) => {
      const { key, ...rest } = t;
      return api<Agent>(path("/agents"), { body: { ...rest, template_key: key } });
    },
    onSuccess: (a) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "agents"] });
      toast.success(`Created “${a.name}”`);
      navigate(`/app/agents/${a.id}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!templates.data) return null;
  return (
    <div>
      <h2 className="mb-3 text-sm font-semibold text-slate-900">Start from a template</h2>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {templates.data.map((t) => (
          <button
            key={t.key}
            onClick={() => create.mutate(t)}
            disabled={create.isPending}
            className="rounded-xl border border-slate-200 bg-white p-4 text-left transition hover:border-indigo-300 hover:shadow-sm disabled:opacity-60"
          >
            <p className="font-medium text-slate-900">{t.name}</p>
            <p className="mt-1 line-clamp-2 text-xs text-slate-500">{t.description}</p>
            <p className="mt-2 text-xs text-indigo-600">{t.tools.length ? t.tools.join(", ") : "no tools"}</p>
          </button>
        ))}
      </div>
    </div>
  );
}

export default function AgentsPage() {
  useDocumentTitle("Agents");
  const { can } = useWorkspace();
  const agents = useAgents();
  return (
    <>
      <PageHeader
        title="Agents"
        description="Reusable AI agents with their own instructions, model, tools, memory and limits. Every edit is saved as a new version."
        actions={
          can("builder") && (
            <Button asChild>
              <Link to="/app/agents/new">
                <Plus /> New agent
              </Link>
            </Button>
          )
        }
      />
      {agents.isError && <QueryError error={agents.error} onRetry={() => agents.refetch()} />}
      {agents.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-40" />
          ))}
        </div>
      ) : agents.data?.length ? (
        <div className="space-y-8">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {agents.data.map((a) => (
              <AgentCard key={a.id} agent={a} />
            ))}
          </div>
          {can("builder") && <TemplatePicker />}
        </div>
      ) : (
        <div className="space-y-8">
          <EmptyState
            icon={<Bot />}
            title="No agents yet"
            description="Create an agent from scratch or start from one of the templates below."
          />
          {can("builder") && <TemplatePicker />}
        </div>
      )}
    </>
  );
}
