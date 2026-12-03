import { useMutation, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Wrench } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { CredentialsSection } from "@/components/Credentials";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Badge, Card, Field, Input, PageHeader, Select, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useTools } from "@/lib/hooks";
import type { Tool } from "@/lib/types";

const RISK_TONE = { low: "green", medium: "amber", high: "red" } as const;

function ToolSettings({ tool, onSave, saving }: { tool: Tool; onSave: (config: Record<string, unknown>) => void; saving: boolean }) {
  const [domains, setDomains] = useState(((tool.config.allowed_domains as string[] | undefined) ?? []).join(", "));
  const [source, setSource] = useState(String(tool.config.source ?? "workspace"));
  const [kfUrl, setKfUrl] = useState(String(tool.config.knowledgeflow_url ?? ""));
  const [kfWs, setKfWs] = useState(String(tool.config.knowledgeflow_workspace_id ?? ""));
  if (tool.key === "http_get") {
    return (
      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
        <Field label="Allowed domains (optional)" htmlFor={`dom-${tool.key}`} hint="Comma separated, e.g. example.com, *.wikipedia.org. Empty = any public host." className="flex-1">
          <Input id={`dom-${tool.key}`} value={domains} onChange={(e) => setDomains(e.target.value)} />
        </Field>
        <Button
          variant="outline"
          size="sm"
          loading={saving}
          onClick={() =>
            onSave({
              allowed_domains: domains
                .split(",")
                .map((d) => d.trim())
                .filter(Boolean),
            })
          }
        >
          Save settings
        </Button>
      </div>
    );
  }
  if (tool.key === "knowledge_search") {
    return (
      <div className="mt-3 space-y-2">
        <Field label="Source" htmlFor="kb-source">
          <Select id="kb-source" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="workspace">Workspace knowledge (Memory page)</option>
            <option value="knowledgeflow">KnowledgeFlow AI</option>
          </Select>
        </Field>
        {source === "knowledgeflow" && (
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="KnowledgeFlow URL" htmlFor="kb-url">
              <Input id="kb-url" value={kfUrl} onChange={(e) => setKfUrl(e.target.value)} placeholder="https://knowledgeflow.example.com" />
            </Field>
            <Field label="KnowledgeFlow workspace ID" htmlFor="kb-ws">
              <Input id="kb-ws" value={kfWs} onChange={(e) => setKfWs(e.target.value)} />
            </Field>
          </div>
        )}
        <Button
          variant="outline"
          size="sm"
          loading={saving}
          onClick={() => onSave(source === "knowledgeflow" ? { source, knowledgeflow_url: kfUrl, knowledgeflow_workspace_id: kfWs } : { source })}
        >
          Save settings
        </Button>
      </div>
    );
  }
  return null;
}

function ToolCard({ tool }: { tool: Tool }) {
  const { id, path, can } = useWorkspace();
  const queryClient = useQueryClient();
  const admin = can("admin");
  const update = useMutation({
    mutationFn: (body: { enabled: boolean; config: Record<string, unknown> }) => api(path(`/tools/${tool.key}`), { method: "PUT", body }),
    onSuccess: (_, body) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "tools"] });
      toast.success(body.enabled === tool.enabled ? "Settings saved" : `${tool.name} ${body.enabled ? "enabled" : "disabled"}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const hasSettings = tool.key === "http_get" || tool.key === "knowledge_search";
  return (
    <Card className="p-4">
      <div className="flex items-start gap-3">
        <div className="rounded-lg bg-slate-100 p-2 text-slate-600">
          <Wrench className="size-4" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="font-semibold text-slate-900">{tool.name}</h2>
            <code className="text-xs text-slate-400">{tool.key}</code>
            <Badge tone={RISK_TONE[tool.risk_level]}>{tool.risk_level} risk</Badge>
            {tool.credential_kinds.length > 0 && (
              <Badge tone={tool.credential_configured ? "green" : "amber"}>
                <KeyRound /> {tool.credential_configured ? "credential set" : "needs credential"}
              </Badge>
            )}
          </div>
          <p className="mt-1 text-sm text-slate-600">{tool.description}</p>
        </div>
        <label className="flex shrink-0 items-center gap-2 text-sm">
          <span className={tool.enabled ? "font-medium text-emerald-700" : "text-slate-500"}>{tool.enabled ? "Enabled" : "Disabled"}</span>
          <input
            type="checkbox"
            role="switch"
            aria-label={`${tool.enabled ? "Disable" : "Enable"} ${tool.name}`}
            className="size-5 accent-indigo-600"
            checked={tool.enabled}
            disabled={!admin || update.isPending}
            onChange={(e) => update.mutate({ enabled: e.target.checked, config: tool.config })}
          />
        </label>
      </div>
      {admin && hasSettings && <ToolSettings tool={tool} saving={update.isPending} onSave={(config) => update.mutate({ enabled: tool.enabled, config })} />}
    </Card>
  );
}

export default function ToolsPage() {
  useDocumentTitle("Tools");
  const { can } = useWorkspace();
  const tools = useTools();
  return (
    <>
      <PageHeader
        title="Tools"
        description="The fixed set of tools agents may call. A tool is only available to an agent when it is enabled here AND selected in the agent's settings."
      />
      <Alert tone="info" className="mb-4">
        There is no shell, file system or code-execution tool. HTTP tools block private and internal addresses, and anything that sends or changes
        data (POST, PUT, PATCH, DELETE) runs only as an HTTP Request step behind a human approval.
        {!can("admin") && " Only admins can change tool settings."}
      </Alert>
      {tools.isError && <QueryError error={tools.error} onRetry={() => tools.refetch()} />}
      {tools.isLoading ? (
        <Skeleton className="h-64" />
      ) : (
        <div className="space-y-3">
          {tools.data?.map((t) => (
            <ToolCard key={t.key} tool={t} />
          ))}
        </div>
      )}
      <div className="mt-8">
        <CredentialsSection
          kinds={["brave_search", "tavily", "knowledgeflow", "http_bearer", "http_header"]}
          title="Tool and HTTP credentials"
          description="Search API keys, KnowledgeFlow tokens and secrets for HTTP Request steps. AI provider keys are managed under AI providers."
        />
      </div>
    </>
  );
}
