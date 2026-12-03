import { Loader2 } from "lucide-react";
import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import AppShell from "@/components/AppShell";
import { useAuth } from "@/lib/auth";
import { ForgotPasswordPage, LoginPage, RegisterPage, ResetPasswordPage } from "@/pages/Auth";
import Landing from "@/pages/Landing";
import NotFound from "@/pages/NotFound";

const Dashboard = lazy(() => import("@/pages/Dashboard"));
const Agents = lazy(() => import("@/pages/Agents"));
const AgentEditor = lazy(() => import("@/pages/AgentEditor"));
const Workflows = lazy(() => import("@/pages/Workflows"));
const WorkflowBuilder = lazy(() => import("@/pages/WorkflowBuilder"));
const Templates = lazy(() => import("@/pages/Templates"));
const Executions = lazy(() => import("@/pages/Executions"));
const ExecutionDetail = lazy(() => import("@/pages/ExecutionDetail"));
const Approvals = lazy(() => import("@/pages/Approvals"));
const Tools = lazy(() => import("@/pages/Tools"));
const AIProviders = lazy(() => import("@/pages/AIProviders"));
const Memory = lazy(() => import("@/pages/Memory"));
const Usage = lazy(() => import("@/pages/Usage"));
const WorkspaceSettings = lazy(() => import("@/pages/WorkspaceSettings"));
const Profile = lazy(() => import("@/pages/Profile"));

function FullPageSpinner() {
  return (
    <div className="flex min-h-[50vh] items-center justify-center" role="status" aria-label="Loading">
      <Loader2 className="size-6 animate-spin text-indigo-600" />
    </div>
  );
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <FullPageSpinner />;
  if (status === "anonymous") return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <>{children}</>;
}

function GuestOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  if (status === "loading") return <FullPageSpinner />;
  if (status === "authenticated") return <Navigate to="/app" replace />;
  return <>{children}</>;
}

export default function App() {
  return (
    <Suspense fallback={<FullPageSpinner />}>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<GuestOnly><LoginPage /></GuestOnly>} />
        <Route path="/register" element={<GuestOnly><RegisterPage /></GuestOnly>} />
        <Route path="/forgot-password" element={<GuestOnly><ForgotPasswordPage /></GuestOnly>} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
        <Route
          path="/app"
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route index element={<Dashboard />} />
          <Route path="agents" element={<Agents />} />
          <Route path="agents/new" element={<AgentEditor />} />
          <Route path="agents/:agentId" element={<AgentEditor />} />
          <Route path="workflows" element={<Workflows />} />
          <Route path="workflows/:workflowId" element={<WorkflowBuilder />} />
          <Route path="templates" element={<Templates />} />
          <Route path="executions" element={<Executions />} />
          <Route path="executions/:executionId" element={<ExecutionDetail />} />
          <Route path="approvals" element={<Approvals />} />
          <Route path="tools" element={<Tools />} />
          <Route path="ai-providers" element={<AIProviders />} />
          <Route path="memory" element={<Memory />} />
          <Route path="usage" element={<Usage />} />
          <Route path="settings" element={<WorkspaceSettings />} />
          <Route path="profile" element={<Profile />} />
          <Route path="*" element={<NotFound inApp />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Routes>
    </Suspense>
  );
}
