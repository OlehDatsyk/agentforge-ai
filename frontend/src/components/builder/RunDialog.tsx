import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { type FormEvent, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/overlay";
import { Alert, Field, Input, Select, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import type { Execution, StartField } from "@/lib/types";
import { parseJson } from "@/lib/utils";

function initialValue(f: StartField, sample: Record<string, unknown>): string {
  const v = sample[f.name];
  if (v === undefined || v === null) return f.type === "boolean" ? "false" : "";
  return typeof v === "object" ? JSON.stringify(v, null, 2) : String(v);
}

function coerce(f: StartField, raw: string): [unknown, string | null] {
  const type = f.type ?? "string";
  if (raw.trim() === "") return [undefined, null];
  if (type === "number") {
    const n = Number(raw);
    return Number.isFinite(n) ? [n, null] : [undefined, `${f.label || f.name} must be a number`];
  }
  if (type === "boolean") return [raw === "true", null];
  if (type === "any") {
    const [parsed, err] = parseJson(raw);
    return err ? [raw, null] : [parsed, null];
  }
  return [raw, null];
}

/** Collects the run input from the Start node's fields and starts an execution of the saved version. */
export function RunDialog({
  open,
  onOpenChange,
  workflowId,
  fields,
  sample = {},
  disabledReason,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workflowId: string;
  fields: StartField[];
  sample?: Record<string, unknown>;
  disabledReason?: string | null;
}) {
  const { id, path } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const initial = useMemo(() => Object.fromEntries(fields.map((f) => [f.name, initialValue(f, sample)])), [fields, sample]);
  const [values, setValues] = useState<Record<string, string>>(initial);
  const [error, setError] = useState<string | null>(null);
  const run = useMutation({
    mutationFn: (input: Record<string, unknown>) => api<Execution>(path(`/workflows/${workflowId}/executions`), { body: { input } }),
    onSuccess: (ex) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      onOpenChange(false);
      toast.success("Run started");
      navigate(`/app/executions/${ex.id}`);
    },
    onError: (e) => setError(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const input: Record<string, unknown> = {};
    for (const f of fields) {
      const [value, err] = coerce(f, values[f.name] ?? "");
      if (err) return setError(err);
      if (value === undefined) {
        if (f.required ?? true) return setError(`${f.label || f.name} is required`);
        continue;
      }
      input[f.name] = value;
    }
    setError(null);
    run.mutate(input);
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (o) setValues(initial);
        onOpenChange(o);
      }}
    >
      <DialogContent title="Run workflow" description="Runs the latest saved version. Model calls use the agents' providers and count toward your limits.">
        <form onSubmit={submit} className="space-y-4">
          {disabledReason && <Alert tone="warning">{disabledReason}</Alert>}
          {fields.length === 0 && <p className="text-sm text-slate-500">This workflow has no input fields.</p>}
          {fields.map((f) => {
            const fid = `run-${f.name}`;
            const label = `${f.label || f.name}${f.required === false ? " (optional)" : ""}`;
            const type = f.type ?? "string";
            return (
              <Field key={f.name} label={label} htmlFor={fid}>
                {type === "boolean" ? (
                  <Select id={fid} value={values[f.name] ?? "false"} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}>
                    <option value="true">Yes</option>
                    <option value="false">No</option>
                  </Select>
                ) : type === "text" || type === "any" ? (
                  <Textarea id={fid} rows={5} value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
                ) : (
                  <Input id={fid} type={type === "number" ? "number" : "text"} step="any" value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
                )}
              </Field>
            );
          })}
          {error && <Alert tone="error">{error}</Alert>}
          <div className="flex justify-end">
            <Button type="submit" loading={run.isPending} disabled={Boolean(disabledReason)}>
              <Play /> Start run
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
