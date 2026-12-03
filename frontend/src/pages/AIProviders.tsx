import { CheckCircle2, CircleDashed } from "lucide-react";
import { AI_KINDS, CredentialsSection } from "@/components/Credentials";
import { QueryError, SimulatedNotice } from "@/components/common";
import { Badge, Card, PageHeader, Skeleton } from "@/components/ui/primitives";
import { useDocumentTitle, useProviders } from "@/lib/hooks";

const SOURCE_LABEL: Record<string, string> = {
  workspace: "workspace key",
  platform: "server environment key",
  "built-in": "built in, no key needed",
};

export default function AIProvidersPage() {
  useDocumentTitle("AI providers");
  const q = useProviders();
  return (
    <>
      <PageHeader
        title="AI providers"
        description="Agents talk to models through one provider-independent interface. Add a key for the providers you want to use; workspace keys take precedence over a server-wide key."
      />
      {q.isError && <QueryError error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !q.data.ai_available && <SimulatedNotice className="mb-4" />}
      {q.isLoading ? (
        <Skeleton className="h-64" />
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {q.data?.providers.map((p) => (
            <Card key={p.provider} className="p-5">
              <div className="flex items-center gap-2">
                {p.available ? <CheckCircle2 className="size-5 text-emerald-600" /> : <CircleDashed className="size-5 text-slate-400" />}
                <h2 className="font-semibold text-slate-900">{p.label}</h2>
                {p.available ? <Badge tone="green">{SOURCE_LABEL[p.source ?? ""] ?? "available"}</Badge> : <Badge>not configured</Badge>}
              </div>
              <p className="mt-2 text-sm text-slate-600">{p.setup}</p>
              <table className="mt-3 w-full text-left text-xs">
                <thead className="text-slate-500">
                  <tr>
                    <th className="py-1 font-medium">Model</th>
                    <th className="py-1 text-right font-medium">Input / 1M</th>
                    <th className="py-1 text-right font-medium">Output / 1M</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 tabular-nums">
                  {p.models.map((m) => (
                    <tr key={m.id}>
                      <td className="py-1 font-mono">{m.id}</td>
                      <td className="py-1 text-right">{p.provider === "simulated" ? "free" : `$${m.input_per_million}`}</td>
                      <td className="py-1 text-right">{p.provider === "simulated" ? "free" : `$${m.output_per_million}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          ))}
        </div>
      )}
      {q.data && <p className="mt-3 text-xs text-slate-500">{q.data.pricing_note} Prices may change; check each provider's pricing page.</p>}
      <div className="mt-8">
        <CredentialsSection
          kinds={AI_KINDS}
          title="AI provider keys"
          description="“Test” calls the provider's free model-list endpoint, so it costs nothing. Keys are used only for this workspace's runs."
        />
      </div>
    </>
  );
}
