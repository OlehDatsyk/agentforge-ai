import { ArrowRight, Bot, GitBranch, Gauge, Hand, ScrollText, ShieldCheck, Workflow } from "lucide-react";
import { Link } from "react-router";
import { Logo } from "@/components/AppShell";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";

const FEATURES = [
  {
    icon: Workflow,
    title: "Visual workflow builder",
    text: "Connect agents, LLM calls, conditions, parsers, HTTP requests and human steps on a canvas. Graphs are validated before they run.",
  },
  {
    icon: Bot,
    title: "Configurable agents",
    text: "Each agent has its own instructions, model, tools, memory mode, output format and limits — saved as immutable versions.",
  },
  {
    icon: Hand,
    title: "Human approval built in",
    text: "Runs pause for approval before anything that can change an external system. Approvals are single-use and expire.",
  },
  {
    icon: ShieldCheck,
    title: "Controlled tools",
    text: "Agents only get tools an administrator enabled. Network access goes through an SSRF-protected client. There is no shell or code execution.",
  },
  {
    icon: Gauge,
    title: "Hard limits",
    text: "Step, duration, AI request, token and monthly budget limits are enforced by the backend before every call.",
  },
  {
    icon: ScrollText,
    title: "Full execution history",
    text: "Every node's input, output, retries, tool calls, tokens, estimated cost and logs — with secrets redacted.",
  },
];

export default function Landing() {
  useDocumentTitle("");
  const { status } = useAuth();
  const signedIn = status === "authenticated";
  return (
    <div className="min-h-screen bg-white">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <Logo />
        <nav className="flex items-center gap-2">
          {signedIn ? (
            <Button asChild>
              <Link to="/app">Open app</Link>
            </Button>
          ) : (
            <>
              <Button variant="ghost" asChild>
                <Link to="/login">Sign in</Link>
              </Button>
              <Button asChild>
                <Link to="/register">Create account</Link>
              </Button>
            </>
          )}
        </nav>
      </header>

      <section className="mx-auto max-w-6xl px-6 pb-16 pt-12 text-center sm:pt-20">
        <p className="mx-auto mb-4 inline-flex items-center gap-2 rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700">
          <GitBranch className="size-3.5" /> Multi-agent workflows with guardrails
        </p>
        <h1 className="mx-auto max-w-3xl text-4xl font-semibold tracking-tight text-slate-900 sm:text-5xl">
          Build AI agent workflows you can actually supervise
        </h1>
        <p className="mx-auto mt-5 max-w-2xl text-lg text-slate-600">
          AgentForge AI lets you design multi-step workflows where specialised agents research, analyse, write and review — with
          validation, limits, approvals and a complete audit trail around every step.
        </p>
        <div className="mt-8 flex flex-wrap justify-center gap-3">
          <Button size="lg" asChild>
            <Link to={signedIn ? "/app" : "/register"}>
              Get started <ArrowRight />
            </Link>
          </Button>
          <Button size="lg" variant="outline" asChild>
            <Link to={signedIn ? "/app/templates" : "/login"}>Explore templates</Link>
          </Button>
        </div>
        <p className="mx-auto mt-6 max-w-xl text-xs text-slate-500">
          Works without AI keys using a clearly labelled simulated provider. Connect OpenAI, Anthropic or Gemini keys to run real models.
        </p>
      </section>

      <section className="border-t border-slate-100 bg-slate-50 py-16">
        <div className="mx-auto grid max-w-6xl gap-6 px-6 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <div key={title} className="rounded-xl border border-slate-200 bg-white p-5">
              <div className="mb-3 inline-flex rounded-lg bg-indigo-50 p-2 text-indigo-600">
                <Icon className="size-5" />
              </div>
              <h2 className="font-semibold text-slate-900">{title}</h2>
              <p className="mt-1.5 text-sm text-slate-600">{text}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="mx-auto max-w-3xl px-6 py-16">
        <h2 className="text-lg font-semibold text-slate-900">What it is not</h2>
        <p className="mt-2 text-sm text-slate-600">
          AgentForge AI is not an autonomous agent that can do anything on its own. Agents work inside workflows you design, with tools you
          allow, under limits you set, and anything with external side effects waits for a person to approve it. Model output can be wrong;
          review results before relying on them.
        </p>
      </section>

      <footer className="border-t border-slate-100 py-8 text-center text-xs text-slate-500">
        AgentForge AI · MIT licensed · Costs shown in the app are estimates from provider list prices.
      </footer>
    </div>
  );
}
