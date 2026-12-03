import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Brain, Plus, Search, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, Tabs, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Alert, Badge, Card, EmptyState, Field, Input, PageHeader, Skeleton, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { MemoryRecord } from "@/lib/types";
import { formatDate, timeAgo } from "@/lib/utils";

type Scope = "workspace" | "conversation" | "run";

const SCOPE_HELP: Record<Scope, string> = {
  workspace: "Knowledge you add here. Agents with workspace memory and the Knowledge Base Search step can read it. Agents can never write to it.",
  conversation: "Recent turns saved by agents with conversation memory, grouped per conversation key. Old turns expire after the retention period.",
  run: "Notes an agent with run memory saved during a single execution. They are only visible inside that run.",
};

function AddKnowledgeDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [source, setSource] = useState("");
  const [days, setDays] = useState("");
  const add = useMutation({
    mutationFn: () =>
      api<MemoryRecord>(path("/memory/knowledge"), {
        body: { title, content, source, expires_in_days: days ? Number(days) : null },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "memory"] });
      toast.success("Knowledge saved");
      setTitle("");
      setContent("");
      setSource("");
      setDays("");
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    add.mutate();
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Add knowledge" description="Plain text that agents may consult. Do not store passwords, keys or personal data you would not show to every workspace member." className="max-w-2xl">
        <form onSubmit={submit} className="space-y-4">
          <Field label="Title" htmlFor="kn-title">
            <Input id="kn-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} required />
          </Field>
          <Field label="Content" htmlFor="kn-content" hint={`${content.length.toLocaleString()} / 50,000 characters`}>
            <Textarea id="kn-content" rows={10} value={content} onChange={(e) => setContent(e.target.value)} maxLength={50000} required />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Source (optional)" htmlFor="kn-source">
              <Input id="kn-source" value={source} onChange={(e) => setSource(e.target.value)} maxLength={200} placeholder="e.g. Support handbook" />
            </Field>
            <Field label="Expires after (days, optional)" htmlFor="kn-days">
              <Input id="kn-days" type="number" min={1} max={3650} value={days} onChange={(e) => setDays(e.target.value)} />
            </Field>
          </div>
          <div className="flex justify-end">
            <Button type="submit" loading={add.isPending}>
              Save
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function SearchTester() {
  const { path } = useWorkspace();
  const [q, setQ] = useState("");
  const search = useMutation({
    mutationFn: (query: string) => api<{ id: string; title: string; content: string; source: string }[]>(path(`/memory/knowledge/search?q=${encodeURIComponent(query)}&top_k=5`)),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card className="mb-4 p-4">
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (q.trim()) search.mutate(q.trim());
        }}
      >
        <Input aria-label="Test a knowledge search" placeholder="Test what a Knowledge Base Search step would find…" value={q} onChange={(e) => setQ(e.target.value)} maxLength={500} />
        <Button type="submit" variant="outline" loading={search.isPending}>
          <Search /> Search
        </Button>
      </form>
      {search.data && (
        <ol className="mt-3 space-y-2">
          {search.data.length === 0 && <li className="text-sm text-slate-500">No matching knowledge.</li>}
          {search.data.map((r, i) => (
            <li key={r.id} className="rounded-lg bg-slate-50 p-2 text-sm">
              <p className="font-medium text-slate-900">
                {i + 1}. {r.title}
              </p>
              <p className="line-clamp-2 text-xs text-slate-600">{r.content}</p>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

export default function MemoryPage() {
  useDocumentTitle("Memory");
  const { id, path, can } = useWorkspace();
  const queryClient = useQueryClient();
  const [scope, setScope] = useState<Scope>("workspace");
  const [filter, setFilter] = useState("");
  const [addOpen, setAddOpen] = useState(false);
  const [bulkOpen, setBulkOpen] = useState(false);
  const [deleting, setDeleting] = useState<MemoryRecord | null>(null);
  const qs = new URLSearchParams({ scope, limit: "200" });
  if (filter.trim()) qs.set("q", filter.trim());
  const q = useQuery({
    queryKey: ["ws", id, "memory", scope, filter.trim()],
    queryFn: () => api<{ total: number; items: MemoryRecord[] }>(path(`/memory?${qs}`)),
    placeholderData: keepPreviousData,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["ws", id, "memory"] });
  const remove = useMutation({
    mutationFn: (r: MemoryRecord) => api(path(`/memory/${r.id}`), { method: "DELETE" }),
    onSuccess: () => {
      refresh();
      setDeleting(null);
      toast.success("Deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const bulk = useMutation({
    mutationFn: () => api<{ deleted: number }>(path("/memory/delete-bulk"), { body: { scope } }),
    onSuccess: (r) => {
      refresh();
      setBulkOpen(false);
      toast.success(`Deleted ${r.deleted} record${r.deleted === 1 ? "" : "s"}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <PageHeader
        title="Memory"
        description="Everything agents can remember, in one place. Memory is opt-in per agent and always scoped to this workspace."
        actions={
          <>
            {can("admin") && (q.data?.total ?? 0) > 0 && (
              <Button variant="outline" onClick={() => setBulkOpen(true)}>
                <Trash2 /> Clear {scope} memory
              </Button>
            )}
            {can("builder") && (
              <Button onClick={() => setAddOpen(true)}>
                <Plus /> Add knowledge
              </Button>
            )}
          </>
        }
      />
      <Tabs value={scope} onValueChange={(v) => setScope(v as Scope)}>
        <TabsList className="mb-3">
          <TabsTrigger value="workspace">Knowledge</TabsTrigger>
          <TabsTrigger value="conversation">Conversations</TabsTrigger>
          <TabsTrigger value="run">Run notes</TabsTrigger>
        </TabsList>
      </Tabs>
      <p className="mb-4 text-sm text-slate-500">{SCOPE_HELP[scope]}</p>
      {scope === "workspace" && <SearchTester />}
      <Input aria-label="Filter memory" placeholder="Filter by text…" value={filter} onChange={(e) => setFilter(e.target.value)} className="mb-4 max-w-sm" />
      {q.isError && <QueryError error={q.error} onRetry={() => q.refetch()} />}
      {q.isLoading ? (
        <Skeleton className="h-48" />
      ) : q.data?.items.length ? (
        <Card>
          <ul className="divide-y divide-slate-100">
            {q.data.items.map((r) => (
              <li key={r.id} className="flex items-start gap-3 px-4 py-3">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="truncate text-sm font-medium text-slate-900">{r.title || (r.role === "user" ? "User turn" : r.role === "assistant" ? "Agent reply" : "Note")}</p>
                    {r.agent_name && <Badge tone="indigo">{r.agent_name}</Badge>}
                    {r.conversation_key && <Badge>{r.conversation_key}</Badge>}
                    {r.source && scope === "workspace" && <Badge>{r.source}</Badge>}
                  </div>
                  <p className="mt-1 line-clamp-3 whitespace-pre-wrap text-sm text-slate-600">{r.content}</p>
                  <p className="mt-1 text-xs text-slate-400">
                    {timeAgo(r.created_at)}
                    {r.expires_at && ` · expires ${formatDate(r.expires_at)}`}
                    {r.execution_id && (
                      <>
                        {" · "}
                        <Link to={`/app/executions/${r.execution_id}`} className="text-indigo-700 hover:underline">
                          run
                        </Link>
                      </>
                    )}
                  </p>
                </div>
                {can("builder") && (
                  <Button variant="ghost" size="icon" aria-label={`Delete ${r.title || "record"}`} onClick={() => setDeleting(r)}>
                    <Trash2 />
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {q.data.total > q.data.items.length && <p className="border-t border-slate-100 px-4 py-2 text-xs text-slate-500">Showing the newest {q.data.items.length} of {q.data.total}. Use the filter to narrow down.</p>}
        </Card>
      ) : (
        <EmptyState
          icon={<Brain />}
          title={filter ? "Nothing matches" : "Nothing stored"}
          description={scope === "workspace" ? "Add knowledge for agents and Knowledge Base Search steps." : "Records appear when agents with this memory mode run."}
        />
      )}
      {scope === "workspace" && !can("builder") && <Alert className="mt-4">Builders and admins can add or delete knowledge.</Alert>}
      <AddKnowledgeDialog open={addOpen} onOpenChange={setAddOpen} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete this memory record?"
        description="Agents will no longer see it. This cannot be undone."
        loading={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
      <ConfirmDialog
        open={bulkOpen}
        onOpenChange={setBulkOpen}
        title={`Delete all ${scope} memory?`}
        description={`All ${q.data?.total ?? 0} ${scope} records in this workspace are permanently deleted. This cannot be undone.`}
        confirmLabel="Delete all"
        loading={bulk.isPending}
        onConfirm={() => bulk.mutate()}
      />
    </>
  );
}
