import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Crown, Gauge, LogOut, ScrollText, Settings, Trash2, UserPlus, Users } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { actionLabel, QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Input,
  PageHeader,
  Select,
  Skeleton,
  Textarea,
} from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useAuth, useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { Member, Role, WorkspaceLimits } from "@/lib/types";
import { formatDate } from "@/lib/utils";

const ROLE_HELP: Record<Role, string> = {
  owner: "Full control, including deleting the workspace and transferring ownership.",
  admin: "Manage members, credentials, tool permissions, limits and memory.",
  builder: "Create and edit agents and workflows, and run them.",
  operator: "Run workflows, cancel runs and answer approvals.",
  viewer: "Read-only access to agents, workflows, runs and logs.",
};

function GeneralTab() {
  const { workspace, can } = useWorkspace();
  const { reload, user } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [name, setName] = useState(workspace.name);
  const [description, setDescription] = useState(workspace.description);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [confirmName, setConfirmName] = useState("");
  const [password, setPassword] = useState("");
  const save = useMutation({
    mutationFn: () => api(`/api/workspaces/${workspace.id}`, { method: "PATCH", body: { name, description } }),
    onSuccess: async () => {
      await reload();
      toast.success("Workspace updated");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(`/api/workspaces/${workspace.id}`, { method: "DELETE", body: { confirm_name: confirmName, password } }),
    onSuccess: async () => {
      setDeleteOpen(false);
      queryClient.removeQueries({ queryKey: ["ws", workspace.id] });
      await reload();
      toast.success("Workspace deleted");
      navigate("/app");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Workspace details</CardTitle>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="space-y-4">
            <fieldset disabled={!can("admin")} className="space-y-4">
              <Field label="Name" htmlFor="ws-name-edit">
                <Input id="ws-name-edit" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required />
              </Field>
              <Field label="Description" htmlFor="ws-desc-edit">
                <Textarea id="ws-desc-edit" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
              </Field>
            </fieldset>
            {can("admin") && (
              <div className="flex justify-end">
                <Button type="submit" loading={save.isPending} disabled={!name.trim()}>
                  Save
                </Button>
              </div>
            )}
          </form>
        </CardContent>
      </Card>
      {can("owner") && (
        <Card className="border-red-200">
          <CardHeader>
            <CardTitle className="text-red-700">Delete workspace</CardTitle>
            <CardDescription>Permanently deletes every agent, workflow, run, log, memory record and credential in this workspace.</CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="destructive" onClick={() => setDeleteOpen(true)}>
              <Trash2 /> Delete workspace
            </Button>
          </CardContent>
        </Card>
      )}
      <Dialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <DialogContent title="Delete this workspace?" description="This cannot be undone.">
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              remove.mutate();
            }}
          >
            <Field label={`Type “${workspace.name}” to confirm`} htmlFor="del-ws-name">
              <Input id="del-ws-name" value={confirmName} onChange={(e) => setConfirmName(e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Your password" htmlFor="del-ws-pass">
              <Input id="del-ws-pass" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <input type="hidden" autoComplete="username" value={user?.email ?? ""} readOnly />
            <div className="flex justify-end">
              <Button type="submit" variant="destructive" loading={remove.isPending} disabled={confirmName !== workspace.name || !password}>
                Delete permanently
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function MembersTab() {
  const { workspace, can } = useWorkspace();
  const { user, reload } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const key = ["ws", workspace.id, "members"];
  const members = useQuery({ queryKey: key, queryFn: () => api<Member[]>(`/api/workspaces/${workspace.id}/members`) });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [removing, setRemoving] = useState<Member | null>(null);
  const [transferTo, setTransferTo] = useState<Member | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: key });

  const add = useMutation({
    mutationFn: () => api(`/api/workspaces/${workspace.id}/members`, { body: { email: email.trim(), role } }),
    onSuccess: () => {
      setEmail("");
      refresh();
      toast.success("Member added");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const changeRole = useMutation({
    mutationFn: (v: { m: Member; role: Role }) => api(`/api/workspaces/${workspace.id}/members/${v.m.id}`, { method: "PATCH", body: { role: v.role } }),
    onSuccess: () => {
      refresh();
      toast.success("Role updated");
    },
    onError: (e) => {
      refresh();
      toast.error(errorMessage(e));
    },
  });
  const remove = useMutation({
    mutationFn: (m: Member) => api(`/api/workspaces/${workspace.id}/members/${m.id}`, { method: "DELETE" }),
    onSuccess: async (_, m) => {
      setRemoving(null);
      if (m.user_id === user?.id) {
        await reload();
        toast.success("You left the workspace");
        navigate("/app");
      } else {
        refresh();
        toast.success("Member removed");
      }
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const transfer = useMutation({
    mutationFn: (m: Member) => api<{ message: string }>(`/api/workspaces/${workspace.id}/transfer-ownership`, { body: { user_id: m.user_id } }),
    onSuccess: async (r) => {
      setTransferTo(null);
      await reload();
      refresh();
      toast.success(r.message);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const assignable: Role[] = can("owner") ? ["admin", "builder", "operator", "viewer"] : ["builder", "operator", "viewer"];
  const canManage = (m: Member) => m.user_id !== user?.id && m.role !== "owner" && (can("owner") || (can("admin") && m.role !== "admin"));
  const me = members.data?.find((m) => m.user_id === user?.id);

  return (
    <div className="space-y-6">
      {can("admin") && (
        <Card>
          <CardHeader>
            <CardTitle>Add a member</CardTitle>
            <CardDescription>The person needs an account first. There are no email invitations.</CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="flex flex-col gap-2 sm:flex-row"
              onSubmit={(e) => {
                e.preventDefault();
                add.mutate();
              }}
            >
              <Input type="email" placeholder="colleague@example.com" value={email} onChange={(e) => setEmail(e.target.value)} aria-label="Member email" required />
              <Select value={role} onChange={(e) => setRole(e.target.value as Role)} className="sm:w-40" aria-label="Role">
                {assignable.map((r) => (
                  <option key={r} value={r} className="capitalize">
                    {r}
                  </option>
                ))}
              </Select>
              <Button type="submit" loading={add.isPending} disabled={!email.trim()}>
                <UserPlus /> Add
              </Button>
            </form>
            <p className="mt-2 text-xs text-slate-500">{ROLE_HELP[role]}</p>
          </CardContent>
        </Card>
      )}
      {members.isError && <QueryError error={members.error} onRetry={() => members.refetch()} />}
      {members.isLoading ? (
        <Skeleton className="h-40" />
      ) : (
        <Card>
          <ul className="divide-y divide-slate-100">
            {members.data?.map((m) => (
              <li key={m.id} className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center">
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium text-slate-900">
                    {m.full_name || m.email}
                    {m.user_id === user?.id && <span className="ml-1 text-xs font-normal text-slate-500">(you)</span>}
                  </p>
                  <p className="truncate text-xs text-slate-500">
                    {m.email} · joined {formatDate(m.created_at)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  {canManage(m) ? (
                    <Select
                      value={m.role}
                      onChange={(e) => changeRole.mutate({ m, role: e.target.value as Role })}
                      className="h-8 w-32"
                      aria-label={`Role for ${m.email}`}
                    >
                      {Array.from(new Set([m.role, ...assignable])).map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </Select>
                  ) : (
                    <Badge tone={m.role === "owner" ? "indigo" : "neutral"} className="capitalize">
                      {m.role === "owner" && <Crown />} {m.role}
                    </Badge>
                  )}
                  {can("owner") && m.user_id !== user?.id && (
                    <Button variant="ghost" size="sm" onClick={() => setTransferTo(m)} title="Make this member the owner">
                      <Crown /> <span className="sr-only sm:not-sr-only">Make owner</span>
                    </Button>
                  )}
                  {canManage(m) && (
                    <Button variant="ghost" size="icon" aria-label={`Remove ${m.email}`} onClick={() => setRemoving(m)}>
                      <Trash2 />
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {me && me.role !== "owner" && (
        <Button variant="outline" onClick={() => setRemoving(me)}>
          <LogOut /> Leave workspace
        </Button>
      )}
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(o) => !o && setRemoving(null)}
        title={removing?.user_id === user?.id ? "Leave this workspace?" : "Remove member?"}
        description={
          removing?.user_id === user?.id
            ? "You will lose access to its agents, workflows and runs."
            : `${removing?.email} will lose access immediately. Agents and workflows they created stay in the workspace.`
        }
        confirmLabel={removing?.user_id === user?.id ? "Leave" : "Remove"}
        loading={remove.isPending}
        onConfirm={() => removing && remove.mutate(removing)}
      />
      <ConfirmDialog
        open={transferTo !== null}
        onOpenChange={(o) => !o && setTransferTo(null)}
        title="Transfer ownership?"
        description={`${transferTo?.email} becomes the owner. You become an administrator and can no longer delete the workspace.`}
        confirmLabel="Transfer"
        loading={transfer.isPending}
        onConfirm={() => transferTo && transfer.mutate(transferTo)}
      />
    </div>
  );
}

const LIMIT_FIELDS: { key: keyof WorkspaceLimits; label: string; help: string; step?: number }[] = [
  { key: "monthly_token_limit", label: "Monthly AI tokens", help: "Input + output tokens across all runs this calendar month." },
  { key: "monthly_cost_limit_usd", label: "Monthly estimated cost (USD)", help: "Estimated from list prices; AI calls stop when reached.", step: 0.5 },
  { key: "daily_execution_limit", label: "Runs per 24 hours", help: "New runs are refused above this." },
  { key: "max_concurrent_executions", label: "Concurrent runs", help: "Queued, running and waiting runs at once." },
  { key: "default_max_steps", label: "Max steps per run", help: "Node executions, including retries." },
  { key: "default_max_duration_seconds", label: "Max active duration per run (s)", help: "Time spent executing; waiting for a human does not count." },
  { key: "default_max_ai_requests", label: "Max AI requests per run", help: "Model calls across all agents in one run." },
  { key: "default_max_tokens_per_execution", label: "Max tokens per run", help: "Checked before every model call." },
  { key: "memory_retention_days", label: "Memory retention (days)", help: "Conversation and run memory expires after this." },
];

function LimitsTab() {
  const { workspace, can } = useWorkspace();
  const { reload } = useAuth();
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, String(workspace.limits[f.key])])),
  );
  const save = useMutation({
    mutationFn: () =>
      api(`/api/workspaces/${workspace.id}/limits`, {
        method: "PUT",
        body: Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, Number(values[f.key])])),
      }),
    onSuccess: async () => {
      await reload();
      toast.success("Limits saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Usage and execution limits</CardTitle>
        <CardDescription>
          Enforced by the backend for every run and AI call. Workflow settings can only lower these values, and the server operator's
          platform ceilings cap them.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <fieldset disabled={!can("admin")} className="grid gap-4 sm:grid-cols-2">
            {LIMIT_FIELDS.map((f) => (
              <Field key={f.key} label={f.label} htmlFor={`limit-${f.key}`} hint={f.help}>
                <Input
                  id={`limit-${f.key}`}
                  type="number"
                  min={0}
                  step={f.step ?? 1}
                  value={values[f.key]}
                  onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
                  required
                />
              </Field>
            ))}
          </fieldset>
          {can("admin") ? (
            <div className="mt-4 flex justify-end">
              <Button type="submit" loading={save.isPending}>
                Save limits
              </Button>
            </div>
          ) : (
            <p className="mt-4 text-sm text-slate-500">Only administrators can change limits.</p>
          )}
        </form>
      </CardContent>
    </Card>
  );
}

interface AuditItem {
  id: string;
  action: string;
  actor_email: string | null;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
  ip_address: string | null;
  created_at: string;
}

function AuditTab() {
  const { workspace } = useWorkspace();
  const [page, setPage] = useState(0);
  const events = useQuery({
    queryKey: ["ws", workspace.id, "audit", page],
    queryFn: () => api<{ total: number; items: AuditItem[] }>(`/api/workspaces/${workspace.id}/audit-events?limit=50&offset=${page * 50}`),
  });
  if (events.isError) return <QueryError error={events.error} onRetry={() => events.refetch()} />;
  if (!events.data) return <Skeleton className="h-64" />;
  const total = events.data.total;
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full min-w-[640px] text-sm">
          <thead className="border-b border-slate-200 bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-4 py-2 font-medium">When</th>
              <th className="px-4 py-2 font-medium">Who</th>
              <th className="px-4 py-2 font-medium">Action</th>
              <th className="px-4 py-2 font-medium">Details</th>
              <th className="px-4 py-2 font-medium">IP</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {events.data.items.map((e) => (
              <tr key={e.id} className="align-top">
                <td className="whitespace-nowrap px-4 py-2 text-slate-500">{formatDate(e.created_at)}</td>
                <td className="px-4 py-2">{e.actor_email ?? "—"}</td>
                <td className="px-4 py-2">
                  <span className="font-medium text-slate-800">{actionLabel(e.action)}</span>
                  <span className="block text-xs text-slate-400">{e.action}</span>
                </td>
                <td className="max-w-xs break-words px-4 py-2 text-xs text-slate-500">
                  {Object.entries(e.details ?? {})
                    .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
                    .join(" · ") || "—"}
                </td>
                <td className="px-4 py-2 text-xs text-slate-500">{e.ip_address ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {total > 50 && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
            Previous
          </Button>
          <Button variant="outline" size="sm" disabled={(page + 1) * 50 >= total} onClick={() => setPage((p) => p + 1)}>
            Next
          </Button>
        </div>
      )}
    </div>
  );
}

export default function WorkspaceSettingsPage() {
  useDocumentTitle("Workspace settings");
  const { workspace, can } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const tabs = ["general", "members", "limits", ...(can("admin") ? ["audit"] : [])];
  const tab = tabs.includes(params.get("tab") ?? "") ? params.get("tab")! : "general";
  return (
    <>
      <PageHeader title="Workspace settings" description={`${workspace.name} · your role: ${workspace.role} — ${ROLE_HELP[workspace.role]}`} />
      <Tabs value={tab} onValueChange={(t) => setParams({ tab: t }, { replace: true })}>
        <TabsList>
          <TabsTrigger value="general">
            <Settings /> General
          </TabsTrigger>
          <TabsTrigger value="members">
            <Users /> Members
          </TabsTrigger>
          <TabsTrigger value="limits">
            <Gauge /> Limits
          </TabsTrigger>
          {can("admin") && (
            <TabsTrigger value="audit">
              <ScrollText /> Audit log
            </TabsTrigger>
          )}
        </TabsList>
        <TabsContent value="general">
          <GeneralTab />
        </TabsContent>
        <TabsContent value="members">
          <MembersTab />
        </TabsContent>
        <TabsContent value="limits">
          <LimitsTab />
        </TabsContent>
        {can("admin") && (
          <TabsContent value="audit">
            <AuditTab />
          </TabsContent>
        )}
      </Tabs>
    </>
  );
}
