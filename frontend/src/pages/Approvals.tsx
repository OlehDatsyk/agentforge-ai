import { useQuery } from "@tanstack/react-query";
import { Hand } from "lucide-react";
import { useState } from "react";
import { ApprovalCard } from "@/components/ApprovalCard";
import { QueryError } from "@/components/common";
import { EmptyState, PageHeader, Skeleton } from "@/components/ui/primitives";
import { TabsList, TabsTrigger, Tabs } from "@/components/ui/overlay";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { Approval } from "@/lib/types";

export default function ApprovalsPage() {
  useDocumentTitle("Approvals");
  const { id, path } = useWorkspace();
  const [tab, setTab] = useState("pending");
  const q = useQuery({
    queryKey: ["ws", id, "approvals", tab],
    queryFn: () => api<{ total: number; items: Approval[] }>(path(`/approvals?status=${tab}&limit=100`)),
    refetchInterval: tab === "pending" ? 10_000 : false,
  });
  return (
    <>
      <PageHeader
        title="Approvals"
        description="Runs pause here before high-impact actions (sending, publishing, external changes) and when a workflow asks a person for input. Nothing proceeds until a workspace member decides."
      />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4">
          <TabsTrigger value="pending">Pending</TabsTrigger>
          <TabsTrigger value="approved">Approved</TabsTrigger>
          <TabsTrigger value="rejected">Rejected</TabsTrigger>
          <TabsTrigger value="expired">Expired</TabsTrigger>
          <TabsTrigger value="all">All</TabsTrigger>
        </TabsList>
      </Tabs>
      {q.isError && <QueryError error={q.error} onRetry={() => q.refetch()} />}
      {q.isLoading ? (
        <Skeleton className="h-48" />
      ) : q.data?.items.length ? (
        <div className="space-y-4">
          {q.data.items.map((a) => (
            <ApprovalCard key={a.id} approval={a} />
          ))}
        </div>
      ) : (
        <EmptyState icon={<Hand />} title={tab === "pending" ? "Nothing waiting for you" : "No requests"} description="Approval and input requests from running workflows appear here." />
      )}
    </>
  );
}
