import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { BarList, QueryError } from "@/components/common";
import { Alert, Card, CardContent, CardHeader, CardTitle, PageHeader, Progress, Select, Skeleton } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { Analytics, Dashboard, Meter } from "@/lib/types";
import { formatCompact, formatCost, formatNumber } from "@/lib/utils";

/** Accessible daily column chart: one hue, values in a title tooltip and a visually hidden table. */
function DailyColumns({ data, label, format }: { data: { date: string; value: number }[]; label: string; format: (n: number) => string }) {
  const max = Math.max(1, ...data.map((d) => d.value));
  if (!data.some((d) => d.value > 0)) return <p className="text-sm text-slate-500">No activity in this period.</p>;
  return (
    <figure>
      <div className="flex h-40 items-end gap-[2px]" aria-hidden>
        {data.map((d) => (
          <div key={d.date} className="group relative flex h-full flex-1 items-end" title={`${d.date}: ${format(d.value)}`}>
            <div className="w-full rounded-t-sm bg-indigo-500 transition group-hover:bg-indigo-700" style={{ height: `${Math.max(d.value > 0 ? 2 : 0, (d.value / max) * 100)}%` }} />
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[10px] text-slate-400" aria-hidden>
        <span>{data[0]?.date}</span>
        <span>max {format(max)}</span>
        <span>{data[data.length - 1]?.date}</span>
      </div>
      <table className="sr-only">
        <caption>{label}</caption>
        <tbody>
          {data.map((d) => (
            <tr key={d.date}>
              <th>{d.date}</th>
              <td>{format(d.value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

function fillDays<T extends { date: string }>(rows: T[], days: number, pick: (r: T) => number) {
  const byDate = new Map(rows.map((r) => [r.date, pick(r)]));
  const out: { date: string; value: number }[] = [];
  const today = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - i));
    const key = d.toISOString().slice(0, 10);
    out.push({ date: key, value: byDate.get(key) ?? 0 });
  }
  return out;
}

function MeterRow({ label, meter, format }: { label: string; meter: Meter; format: (n: number) => string }) {
  return (
    <div>
      <div className="mb-1 flex justify-between text-sm">
        <span className="text-slate-700">{label}</span>
        <span className="tabular-nums text-slate-900">
          {format(meter.used)} <span className="text-slate-400">/ {format(meter.limit)}</span>
        </span>
      </div>
      <Progress value={meter.ratio} tone={meter.ratio >= 1 ? "red" : meter.ratio >= 0.8 ? "amber" : "indigo"} label={label} />
    </div>
  );
}

export default function UsagePage() {
  useDocumentTitle("Usage");
  const { id, path, can } = useWorkspace();
  const [days, setDays] = useState(30);
  const dash = useQuery({ queryKey: ["ws", id, "dashboard"], queryFn: () => api<Dashboard>(path("/dashboard")) });
  const a = useQuery({ queryKey: ["ws", id, "analytics", days], queryFn: () => api<Analytics>(path(`/analytics?days=${days}`)) });
  const usage = dash.data?.usage;
  const data = a.data;
  const totals = data?.daily_usage.reduce((acc, d) => ({ tokens: acc.tokens + d.tokens, cost: acc.cost + d.cost_usd, requests: acc.requests + d.requests }), { tokens: 0, cost: 0, requests: 0 });
  return (
    <>
      <PageHeader
        title="Usage"
        description="Model usage, estimated costs and run volume. Limits stop new AI requests and runs once they are reached."
        actions={
          <Select aria-label="Period" value={days} onChange={(e) => setDays(Number(e.target.value))} className="w-36">
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </Select>
        }
      />
      {(dash.isError || a.isError) && <QueryError error={dash.error ?? a.error} onRetry={() => (dash.refetch(), a.refetch())} />}
      {usage?.warnings.map((w) => (
        <Alert key={w} tone="warning" className="mb-3">
          {w}
        </Alert>
      ))}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-1">
          <CardHeader>
            <CardTitle>Limits</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {usage ? (
              <>
                <MeterRow label="Tokens this month" meter={usage.meters.monthly_tokens} format={formatCompact} />
                <MeterRow label="Estimated cost this month" meter={usage.meters.monthly_cost_usd} format={(n) => `$${n.toFixed(2)}`} />
                <MeterRow label="Runs in the last 24 h" meter={usage.meters.executions_24h} format={formatNumber} />
                {can("admin") ? (
                  <Link to="/app/settings" className="block text-xs text-indigo-700 hover:underline">
                    Change limits in workspace settings
                  </Link>
                ) : (
                  <p className="text-xs text-slate-500">Admins can change these limits.</p>
                )}
              </>
            ) : (
              <Skeleton className="h-32" />
            )}
          </CardContent>
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Tokens per day</CardTitle>
            {totals && (
              <p className="text-sm text-slate-500">
                {formatNumber(totals.tokens)} tokens · {formatNumber(totals.requests)} model requests · {formatCost(totals.cost)} estimated
              </p>
            )}
          </CardHeader>
          <CardContent>{data ? <DailyColumns data={fillDays(data.daily_usage, days, (r) => r.tokens)} label="Tokens per day" format={formatCompact} /> : <Skeleton className="h-40" />}</CardContent>
        </Card>
        <Card className="lg:col-span-3">
          <CardHeader>
            <CardTitle>Runs per day</CardTitle>
          </CardHeader>
          <CardContent>
            {data ? (
              <DailyColumns
                data={fillDays(data.daily_executions, days, (r) => Object.entries(r).reduce((s, [k, v]) => (k === "date" ? s : s + Number(v ?? 0)), 0))}
                label="Runs per day"
                format={formatNumber}
              />
            ) : (
              <Skeleton className="h-40" />
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>By model</CardTitle>
          </CardHeader>
          <CardContent>
            <BarList items={(data?.by_model ?? []).map((m) => ({ label: m.model, sub: m.provider, value: m.input_tokens + m.output_tokens }))} format={formatCompact} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>By workflow</CardTitle>
          </CardHeader>
          <CardContent>
            <BarList items={(data?.by_workflow ?? []).map((w) => ({ label: w.name, sub: `${w.executions} runs`, value: w.tokens }))} format={formatCompact} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>By agent</CardTitle>
          </CardHeader>
          <CardContent>
            <BarList items={(data?.by_agent ?? []).map((g) => ({ label: g.name, sub: `${g.requests} requests`, value: g.tokens }))} format={formatCompact} />
          </CardContent>
        </Card>
        <Card className="lg:col-span-3">
          <CardHeader>
            <CardTitle>Tool calls</CardTitle>
          </CardHeader>
          <CardContent>
            <BarList items={(data?.tool_calls ?? []).map((t) => ({ label: t.tool, value: t.calls }))} format={formatNumber} empty="No tool calls in this period." />
          </CardContent>
        </Card>
      </div>
      <p className="mt-4 text-xs text-slate-500">
        Costs are estimates from public list prices and the token counts providers report. They are not billing data — check each provider's console for exact charges.
      </p>
    </>
  );
}
