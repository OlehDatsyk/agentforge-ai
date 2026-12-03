import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, LayoutTemplate } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Badge, Card, Field, PageHeader, Select, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useMeta, useProviders } from "@/lib/hooks";
import type { Workflow, WorkflowTemplate } from "@/lib/types";

export default function TemplatesPage() {
  useDocumentTitle("Templates");
  const { id, path, can } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const meta = useMeta();
  const providers = useProviders();
  const templates = useQuery({ queryKey: ["workflow-templates"], queryFn: () => api<WorkflowTemplate[]>("/api/workflow-templates") });
  const available = providers.data?.providers.filter((p) => p.available) ?? [];
  const firstReal = available.find((p) => p.provider !== "simulated")?.provider;
  const [provider, setProvider] = useState<string>("");
  const chosen = provider || firstReal || (available[0]?.provider ?? "simulated");
  const create = useMutation({
    mutationFn: (t: WorkflowTemplate) => api<Workflow>(path("/workflows/from-template"), { body: { template_key: t.key, provider: chosen } }),
    onSuccess: (wf) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success("Workflow and its agents were created");
      navigate(`/app/workflows/${wf.id}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <PageHeader
        title="Templates"
        description="Ready-made workflows. Creating one also creates the agents it uses, so you can edit everything afterwards."
      />
      {templates.isError && <QueryError error={templates.error} onRetry={() => templates.refetch()} />}
      {can("builder") && meta.data && (
        <Card className="mb-6 flex flex-col gap-3 p-4 sm:flex-row sm:items-end">
          <Field label="AI provider for the new agents" htmlFor="tpl-provider" className="sm:w-72">
            <Select id="tpl-provider" value={chosen} onChange={(e) => setProvider(e.target.value)}>
              {meta.data.providers.map((p) => {
                const ok = providers.data?.providers.find((x) => x.provider === p.provider)?.available;
                return (
                  <option key={p.provider} value={p.provider}>
                    {p.label}
                    {ok ? "" : " (not configured)"}
                  </option>
                );
              })}
            </Select>
          </Field>
          {chosen === "simulated" ? (
            <Alert tone="info" className="flex-1">
              Simulated agents return labelled placeholder text and cost nothing — useful to try the workflow logic.
            </Alert>
          ) : (
            !available.some((p) => p.provider === chosen) && (
              <Alert tone="warning" className="flex-1">
                This provider has no key yet. Runs will fail until an admin adds one under AI providers.
              </Alert>
            )
          )}
        </Card>
      )}
      {templates.isLoading ? (
        <Skeleton className="h-64" />
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {templates.data?.map((t) => (
            <Card key={t.key} className="flex flex-col p-5">
              <div className="flex items-start gap-3">
                <div className="rounded-lg bg-indigo-50 p-2 text-indigo-600">
                  <LayoutTemplate className="size-5" />
                </div>
                <div>
                  <h2 className="font-semibold text-slate-900">{t.name}</h2>
                  <p className="mt-1 text-sm text-slate-600">{t.description}</p>
                </div>
              </div>
              <div className="mt-4 flex flex-wrap gap-1.5">
                {t.node_types.map((nt) => (
                  <Badge key={nt}>{meta.data?.node_types.find((x) => x.type === nt)?.label ?? nt}</Badge>
                ))}
              </div>
              {t.agents.length > 0 && (
                <p className="mt-3 flex items-center gap-1.5 text-xs text-slate-500">
                  <Bot className="size-3.5" /> Agents: {t.agents.join(", ")}
                </p>
              )}
              <p className="mt-1 text-xs text-slate-500">
                Inputs: {t.input_fields.map((f) => f.name).join(", ") || "none"} · {t.node_count} nodes
              </p>
              {can("builder") && (
                <Button className="mt-4 self-start" onClick={() => create.mutate(t)} loading={create.isPending && create.variables?.key === t.key}>
                  Use template
                </Button>
              )}
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
