import { AlertTriangle, Ban, CheckCircle2, CircleDashed, CircleSlash, Clock, Hand, Loader2, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Alert, Badge } from "@/components/ui/primitives";
import { errorMessage } from "@/lib/api";
import { cn, toDisplay } from "@/lib/utils";

const STATUS: Record<string, { tone: "neutral" | "indigo" | "green" | "amber" | "red" | "blue"; icon: React.ReactNode; label: string }> = {
  queued: { tone: "neutral", icon: <Clock />, label: "Queued" },
  pending: { tone: "neutral", icon: <CircleDashed />, label: "Pending" },
  running: { tone: "blue", icon: <Loader2 className="animate-spin" />, label: "Running" },
  waiting: { tone: "amber", icon: <Hand />, label: "Waiting for human" },
  completed: { tone: "green", icon: <CheckCircle2 />, label: "Completed" },
  approved: { tone: "green", icon: <CheckCircle2 />, label: "Approved" },
  failed: { tone: "red", icon: <AlertTriangle />, label: "Failed" },
  rejected: { tone: "red", icon: <Ban />, label: "Rejected" },
  cancelled: { tone: "neutral", icon: <Ban />, label: "Cancelled" },
  expired: { tone: "neutral", icon: <Clock />, label: "Expired" },
  skipped: { tone: "neutral", icon: <CircleSlash />, label: "Skipped" },
};

export function StatusBadge({ status, className }: { status: string; className?: string }) {
  const s = STATUS[status] ?? { tone: "neutral" as const, icon: null, label: status };
  return (
    <Badge tone={s.tone} className={className}>
      {s.icon}
      {s.label}
    </Badge>
  );
}

export const ACTIVE_STATUSES: string[] = ["queued", "running", "waiting"];

export function QueryError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <Alert tone="error" title="Could not load data">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>{errorMessage(error)}</span>
        {onRetry && (
          <Button size="sm" variant="outline" onClick={onRetry}>
            <RefreshCw /> Retry
          </Button>
        )}
      </div>
    </Alert>
  );
}

export function StatCard({ label, value, hint, icon }: { label: string; value: React.ReactNode; hint?: React.ReactNode; icon?: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex items-center justify-between text-sm text-slate-500">
        <span>{label}</span>
        {icon && <span className="text-slate-400 [&_svg]:size-4">{icon}</span>}
      </div>
      <div className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">{value}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

/** Simple accessible horizontal bar list (no chart library needed). */
export function BarList({
  items,
  format = (n: number) => String(n),
  empty = "No data yet.",
}: {
  items: { label: string; value: number; sub?: string }[];
  format?: (n: number) => string;
  empty?: string;
}) {
  const max = Math.max(1, ...items.map((i) => i.value));
  if (!items.length) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <ul className="space-y-2.5">
      {items.map((item) => (
        <li key={item.label + (item.sub ?? "")}>
          <div className="flex items-baseline justify-between gap-2 text-sm">
            <span className="min-w-0 truncate text-slate-700" title={item.label}>
              {item.label}
              {item.sub && <span className="ml-1 text-xs text-slate-400">{item.sub}</span>}
            </span>
            <span className="shrink-0 tabular-nums text-slate-900">{format(item.value)}</span>
          </div>
          <div className="mt-1 h-1.5 rounded-full bg-slate-100" aria-hidden>
            <div className="h-full rounded-full bg-indigo-500" style={{ width: `${(item.value / max) * 100}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Read-only JSON/text viewer for node inputs and outputs. */
export function DataView({ value, className, maxHeight = "max-h-80" }: { value: unknown; className?: string; maxHeight?: string }) {
  const text = toDisplay(value);
  if (!text) return <p className="text-xs italic text-slate-400">empty</p>;
  return (
    <pre
      className={cn(
        "overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-900 p-3 font-mono text-xs text-slate-100",
        maxHeight,
        className,
      )}
    >
      {text}
    </pre>
  );
}

export function SimulatedNotice({ className }: { className?: string }) {
  return (
    <Alert tone="warning" className={className} title="AI execution is not configured">
      No OpenAI, Anthropic or Gemini key is configured for this workspace. Workflows can still run with the{" "}
      <strong>simulated provider</strong>, which returns labelled placeholder text and does not call any AI model. An admin can add a key
      under <em>AI providers</em>.
    </Alert>
  );
}

export function actionLabel(action: string): string {
  const labels: Record<string, string> = {
    "agent.created": "created an agent",
    "agent.updated": "updated an agent",
    "agent.deleted": "deleted an agent",
    "agent.duplicated": "duplicated an agent",
    "workflow.created": "created a workflow",
    "workflow.version_saved": "saved a workflow version",
    "workflow.deleted": "deleted a workflow",
    "workflow.duplicated": "duplicated a workflow",
    "execution.started": "started a run",
    "execution.cancelled": "cancelled a run",
    "execution.deleted": "deleted a run",
    "approval.approved": "approved a request",
    "approval.rejected": "rejected a request",
    "tool.permission_changed": "changed a tool permission",
    "credential.created": "added a credential",
    "credential.rotated": "rotated a credential",
    "credential.deleted": "deleted a credential",
    "credential.tested": "tested a credential",
    "memory.knowledge_added": "saved workspace knowledge",
    "memory.deleted": "deleted a memory record",
    "memory.bulk_deleted": "cleared memory",
    "member.added": "added a member",
    "member.role_changed": "changed a member's role",
    "member.removed": "removed a member",
    "workspace.created": "created the workspace",
    "workspace.updated": "updated the workspace",
    "workspace.limits_updated": "changed usage limits",
    "workspace.ownership_transferred": "transferred ownership",
  };
  return labels[action] ?? action.replace(/[._]/g, " ");
}
