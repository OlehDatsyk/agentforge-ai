import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Hand, MessageSquareText, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { DataView, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Badge, Card, Field, Input, Select, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import type { Approval } from "@/lib/types";
import { formatDate, humanize, timeAgo } from "@/lib/utils";

const ACTION_TONE: Record<string, "amber" | "red" | "blue" | "neutral"> = {
  send_message: "amber",
  publish_content: "amber",
  external_api_change: "red",
  sensitive_data_access: "red",
  http_request: "red",
};

/** One approval or input request. Deciding is only possible for Operators and above, through this UI/API. */
export function ApprovalCard({ approval, showRunLink = true }: { approval: Approval; showRunLink?: boolean }) {
  const { id, path, can } = useWorkspace();
  const queryClient = useQueryClient();
  const [comment, setComment] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const pending = approval.status === "pending";
  const expired = pending && new Date(approval.expires_at).getTime() < Date.now();
  const decide = useMutation({
    mutationFn: (decision: "approve" | "reject") =>
      api<Approval>(path(`/approvals/${approval.id}/decision`), {
        body: { decision, comment, values: decision === "approve" && approval.kind === "input" ? values : {} },
      }),
    onSuccess: (a) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success(a.status === "approved" ? (approval.kind === "input" ? "Submitted — the run continues" : "Approved — the run continues") : `Request ${a.status}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const Icon = approval.kind === "input" ? MessageSquareText : Hand;
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start gap-3">
        <div className="rounded-lg bg-amber-50 p-2 text-amber-700">
          <Icon className="size-5" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="font-semibold text-slate-900">{approval.title}</h2>
            <StatusBadge status={expired ? "expired" : approval.status} />
            {approval.kind === "approval" && <Badge tone={ACTION_TONE[approval.action_type] ?? "neutral"}>{humanize(approval.action_type)}</Badge>}
            {approval.kind === "input" && <Badge tone="blue">input requested</Badge>}
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            {approval.context.node_label ?? approval.node_key} · requested {timeAgo(approval.requested_at)} · {pending ? `expires ${formatDate(approval.expires_at)}` : `decided ${timeAgo(approval.decided_at)}${approval.decided_by ? ` by ${approval.decided_by}` : ""}`}
            {showRunLink && (
              <>
                {" · "}
                <Link to={`/app/executions/${approval.execution_id}`} className="text-indigo-700 hover:underline">
                  view run
                </Link>
              </>
            )}
          </p>
        </div>
      </div>
      {approval.description && <p className="mt-3 whitespace-pre-wrap text-sm text-slate-700">{approval.description}</p>}
      {approval.kind === "approval" && (
        <div className="mt-3 space-y-2">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">Proposed action — exactly what will happen if approved</p>
          <DataView value={approval.proposed_action} />
          {approval.expected_effects && (
            <p className="text-sm text-slate-700">
              <span className="font-medium">Expected effects:</span> {approval.expected_effects}
            </p>
          )}
        </div>
      )}
      {Object.keys(approval.inputs ?? {}).length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-xs font-medium text-slate-600">Data from earlier steps</summary>
          <DataView value={approval.inputs} className="mt-2" maxHeight="max-h-60" />
        </details>
      )}
      {!pending && (approval.decision_comment || Object.keys(approval.response ?? {}).length > 0) && (
        <div className="mt-3 rounded-lg bg-slate-50 p-3 text-sm">
          {approval.decision_comment && <p className="text-slate-700">“{approval.decision_comment}”</p>}
          {Object.keys(approval.response ?? {}).length > 0 && <DataView value={approval.response} className="mt-2" maxHeight="max-h-40" />}
        </div>
      )}
      {pending && !expired && can("operator") && (
        <div className="mt-4 space-y-3 border-t border-slate-100 pt-4">
          {approval.kind === "input" &&
            approval.fields.map((f) => {
              const fid = `ap-${approval.id}-${f.name}`;
              const label = `${f.label || f.name}${f.required ? "" : " (optional)"}`;
              return (
                <Field key={f.name} label={label} htmlFor={fid}>
                  {f.type === "boolean" ? (
                    <Select id={fid} value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}>
                      <option value="">Choose…</option>
                      <option value="true">Yes</option>
                      <option value="false">No</option>
                    </Select>
                  ) : f.type === "text" || f.type === "any" ? (
                    <Textarea id={fid} rows={4} value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
                  ) : (
                    <Input id={fid} type={f.type === "number" ? "number" : "text"} step="any" value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
                  )}
                </Field>
              );
            })}
          <Field label="Comment (optional)" htmlFor={`ap-${approval.id}-comment`}>
            <Input id={`ap-${approval.id}-comment`} value={comment} maxLength={2000} onChange={(e) => setComment(e.target.value)} />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => decide.mutate("approve")} loading={decide.isPending && decide.variables === "approve"} disabled={decide.isPending}>
              <Check /> {approval.kind === "input" ? "Submit" : "Approve"}
            </Button>
            <Button variant="outline" onClick={() => decide.mutate("reject")} loading={decide.isPending && decide.variables === "reject"} disabled={decide.isPending}>
              <X /> {approval.kind === "input" ? "Decline" : "Reject"}
            </Button>
          </div>
        </div>
      )}
      {pending && !can("operator") && <p className="mt-3 text-xs text-slate-500">Your role can view this request but not decide it (Operator or higher required).</p>}
    </Card>
  );
}
