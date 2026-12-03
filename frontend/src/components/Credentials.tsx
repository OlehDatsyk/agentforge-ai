import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, KeyRound, MoreHorizontal, Plus, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";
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
import { Alert, Card, Field, Input, Select, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import type { Credential } from "@/lib/types";
import { timeAgo } from "@/lib/utils";

export const AI_KINDS = ["openai", "anthropic", "gemini"];
export const HTTP_KINDS = ["http_bearer", "http_header"];

const splitHosts = (text: string) =>
  text
    .split(/[\s,]+/)
    .map((h) => h.trim())
    .filter(Boolean);

export function useCredentials(enabled = true) {
  const { id, path } = useWorkspace();
  return useQuery({
    queryKey: ["ws", id, "credentials"],
    queryFn: () => api<{ kinds: Record<string, string>; items: Credential[] }>(path("/credentials")),
    enabled,
  });
}

function CredentialDialog({
  open,
  onOpenChange,
  kinds,
  allKinds,
  rotate,
  mode = "secret",
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  kinds: string[];
  allKinds: Record<string, string>;
  rotate?: Credential;
  /** When editing an existing credential: replace the secret, or only change its allowed hosts. */
  mode?: "secret" | "hosts";
}) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [kind, setKind] = useState(kinds[0]);
  const [value, setValue] = useState("");
  const [header, setHeader] = useState("");
  const [hosts, setHosts] = useState((rotate?.allowed_hosts ?? []).join(", "));
  const isHttp = HTTP_KINDS.includes(rotate?.kind ?? kind);
  const save = useMutation({
    mutationFn: () =>
      rotate
        ? api<Credential>(path(`/credentials/${rotate.id}`), {
            method: "PUT",
            body: mode === "hosts" ? { allowed_hosts: splitHosts(hosts) } : { value },
          })
        : api<Credential>(path("/credentials"), {
            body: {
              name,
              kind,
              value,
              header_name: kind === "http_header" ? header : null,
              allowed_hosts: HTTP_KINDS.includes(kind) ? splitHosts(hosts) : [],
            },
          }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success(rotate ? (mode === "hosts" ? "Allowed hosts saved" : "Secret replaced") : "Credential saved");
      setValue("");
      setName("");
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title={rotate ? (mode === "hosts" ? `Allowed hosts of “${rotate.name}”` : `Replace secret of “${rotate.name}”`) : "Add credential"}
        description="Secrets are encrypted at rest and never shown again — not to you, other members, agents, logs or the browser. Only the last characters are kept as a hint."
      >
        <form onSubmit={submit} className="space-y-4" autoComplete="off">
          {!rotate && (
            <>
              <Field label="Name" htmlFor="cred-name">
                <Input id="cred-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required />
              </Field>
              <Field label="Type" htmlFor="cred-kind">
                <Select id="cred-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
                  {kinds.map((k) => (
                    <option key={k} value={k}>
                      {allKinds[k] ?? k}
                    </option>
                  ))}
                </Select>
              </Field>
              {kind === "http_header" && (
                <Field label="Header name" htmlFor="cred-header">
                  <Input id="cred-header" value={header} onChange={(e) => setHeader(e.target.value)} placeholder="X-Api-Key" required />
                </Field>
              )}
            </>
          )}
          {isHttp && (!rotate || mode === "hosts") && (
            <Field
              label="Allowed hosts"
              htmlFor="cred-hosts"
              hint="The secret is only ever sent over HTTPS to these hosts, e.g. api.example.com or *.example.com. HTTP steps that point anywhere else fail before sending."
            >
              <Input id="cred-hosts" value={hosts} onChange={(e) => setHosts(e.target.value)} placeholder="api.example.com" required />
            </Field>
          )}
          {mode === "secret" && (
            <Field label="Secret value" htmlFor="cred-value" hint="At least 8 characters, no spaces.">
              <Input id="cred-value" type="password" autoComplete="new-password" spellCheck={false} value={value} onChange={(e) => setValue(e.target.value)} required minLength={8} />
            </Field>
          )}
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending}>
              {rotate ? (mode === "hosts" ? "Save hosts" : "Replace secret") : "Save credential"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CredentialRow({ c, canManage, testable }: { c: Credential; canManage: boolean; testable: boolean }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [rotate, setRotate] = useState(false);
  const [editHosts, setEditHosts] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const isHttp = HTTP_KINDS.includes(c.kind);
  const test = useMutation({
    mutationFn: () => api<{ ok: boolean; message: string }>(path(`/credentials/${c.id}/test`), { method: "POST" }),
    onSuccess: (r) => (r.ok ? toast.success(r.message) : toast.error(r.message)),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/credentials/${c.id}`), { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      setConfirm(false);
      toast.success("Credential deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <li className="flex items-center gap-3 px-4 py-3">
      <KeyRound className="size-4 shrink-0 text-slate-400" />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-slate-900">{c.name}</p>
        <p className="truncate text-xs text-slate-500">
          {c.kind_label}
          {c.header_name && ` · header ${c.header_name}`} · •••• {c.hint} · {c.last_used_at ? `used ${timeAgo(c.last_used_at)}` : "never used"}
        </p>
        {isHttp && <p className="truncate text-xs text-slate-500">Only sent to: {c.allowed_hosts.join(", ") || "no hosts (unusable)"}</p>}
      </div>
      {canManage && testable && (
        <Button variant="outline" size="sm" onClick={() => test.mutate()} loading={test.isPending} title="Calls the provider's free model-list endpoint; no tokens are used.">
          <ShieldCheck /> Test
        </Button>
      )}
      {canManage && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" aria-label={`Actions for ${c.name}`}>
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => setRotate(true)}>
              <RefreshCw /> Replace secret
            </DropdownMenuItem>
            {isHttp && (
              <DropdownMenuItem onSelect={() => setEditHosts(true)}>
                <Globe /> Edit allowed hosts
              </DropdownMenuItem>
            )}
            <DropdownMenuItem onSelect={() => setConfirm(true)} className="text-red-600">
              <Trash2 /> Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <CredentialDialog open={rotate} onOpenChange={setRotate} kinds={[c.kind]} allKinds={{}} rotate={c} />
      {isHttp && <CredentialDialog key={c.allowed_hosts.join()} open={editHosts} onOpenChange={setEditHosts} kinds={[c.kind]} allKinds={{}} rotate={c} mode="hosts" />}
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={`Delete “${c.name}”?`}
        description="Agents, tools and HTTP steps that use it stop working until another credential is added."
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </li>
  );
}

/** Credential list filtered to some kinds. Builders see names only; admins can add, replace, test and delete. */
export function CredentialsSection({ kinds, title, description }: { kinds: string[]; title: string; description: string }) {
  const { can } = useWorkspace();
  const canView = can("builder");
  const canManage = can("admin");
  const q = useCredentials(canView);
  const [open, setOpen] = useState(false);
  const items = q.data?.items.filter((c) => kinds.includes(c.kind)) ?? [];
  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
          <p className="text-xs text-slate-500">{description}</p>
        </div>
        {canManage && (
          <Button size="sm" onClick={() => setOpen(true)}>
            <Plus /> Add
          </Button>
        )}
      </div>
      {!canView ? (
        <p className="p-4 text-sm text-slate-500">Builders and admins can see which credentials exist.</p>
      ) : q.isLoading ? (
        <Skeleton className="m-4 h-12" />
      ) : q.isError ? (
        <Alert tone="error" className="m-4">
          {errorMessage(q.error)}
        </Alert>
      ) : items.length ? (
        <ul className="divide-y divide-slate-100">
          {items.map((c) => (
            <CredentialRow key={c.id} c={c} canManage={canManage} testable={AI_KINDS.includes(c.kind)} />
          ))}
        </ul>
      ) : (
        <p className="p-4 text-sm text-slate-500">No credentials yet.{canManage ? "" : " Ask an admin to add one."}</p>
      )}
      {q.data && <CredentialDialog open={open} onOpenChange={setOpen} kinds={kinds} allKinds={q.data.kinds} />}
    </Card>
  );
}
