import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "./api";
import { useWorkspace } from "./auth";
import type { Agent, Approval, Meta, ProvidersResponse, Tool, Workflow } from "./types";

export interface PublicConfig {
  registration_enabled: boolean;
  password_reset_email_enabled: boolean;
  simulated_provider_enabled: boolean;
}

export function usePublicConfig() {
  return useQuery({
    queryKey: ["public-config"],
    queryFn: () => api<PublicConfig>("/api/auth/config", { auth: false }),
    staleTime: Infinity,
  });
}

export function useMeta() {
  return useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/api/meta"), staleTime: Infinity });
}

export function useAgents() {
  const { id, path } = useWorkspace();
  return useQuery({ queryKey: ["ws", id, "agents"], queryFn: () => api<Agent[]>(path("/agents")) });
}

export function useWorkflows() {
  const { id, path } = useWorkspace();
  return useQuery({ queryKey: ["ws", id, "workflows"], queryFn: () => api<Workflow[]>(path("/workflows")) });
}

export function useTools() {
  const { id, path } = useWorkspace();
  return useQuery({ queryKey: ["ws", id, "tools"], queryFn: () => api<Tool[]>(path("/tools")) });
}

export function useProviders() {
  const { id, path } = useWorkspace();
  return useQuery({ queryKey: ["ws", id, "ai-providers"], queryFn: () => api<ProvidersResponse>(path("/ai-providers")) });
}

export function usePendingApprovals(refetchInterval: number | false = 15_000) {
  const { id, path } = useWorkspace();
  return useQuery({
    queryKey: ["ws", id, "approvals", "pending"],
    queryFn: () => api<{ total: number; items: Approval[] }>(path("/approvals?status=pending")),
    refetchInterval,
  });
}

export function useDocumentTitle(title: string) {
  useEffect(() => {
    document.title = title ? `${title} · AgentForge AI` : "AgentForge AI";
  }, [title]);
}
