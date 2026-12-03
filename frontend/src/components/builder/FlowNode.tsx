import { Handle, type Node, type NodeProps, Position } from "@xyflow/react";
import {
  Bot,
  Braces,
  CircleStop,
  Database,
  FileOutput,
  GitBranch,
  Globe,
  Hand,
  MessageSquareText,
  Play,
  Sparkles,
  Type,
  type LucideIcon,
} from "lucide-react";
import { memo } from "react";
import { cn } from "@/lib/utils";

export const NODE_ICON: Record<string, LucideIcon> = {
  start: Play,
  end: CircleStop,
  agent: Bot,
  llm: Sparkles,
  user_input: MessageSquareText,
  transform: Type,
  condition: GitBranch,
  http: Globe,
  parser: Braces,
  knowledge_search: Database,
  approval: Hand,
  output: FileOutput,
};

export const CATEGORY_STYLE: Record<string, string> = {
  flow: "border-slate-300 bg-white",
  ai: "border-indigo-300 bg-indigo-50/60",
  human: "border-amber-300 bg-amber-50/60",
  data: "border-emerald-300 bg-emerald-50/60",
  integration: "border-sky-300 bg-sky-50/60",
};

export const CATEGORY_ICON: Record<string, string> = {
  flow: "bg-slate-700 text-white",
  ai: "bg-indigo-600 text-white",
  human: "bg-amber-500 text-white",
  data: "bg-emerald-600 text-white",
  integration: "bg-sky-600 text-white",
};

const STATUS_RING: Record<string, string> = {
  completed: "ring-2 ring-emerald-500",
  failed: "ring-2 ring-red-500",
  running: "ring-2 ring-sky-500 animate-pulse",
  waiting: "ring-2 ring-amber-500",
  skipped: "opacity-50",
  cancelled: "opacity-60",
};

export interface FlowNodeData extends Record<string, unknown> {
  label: string;
  nodeType: string;
  category: string;
  typeLabel: string;
  handles: (string | null)[];
  config: Record<string, unknown>;
  summary?: string;
  hasError?: boolean;
  status?: string;
}

export type AFNode = Node<FlowNodeData, "af">;

const HANDLE_LABEL: Record<string, string> = { true: "true", false: "false", approved: "approved", rejected: "rejected" };

function FlowNodeImpl({ data, selected }: NodeProps<AFNode>) {
  const Icon = NODE_ICON[data.nodeType] ?? Type;
  const named = data.handles.filter((h): h is string => Boolean(h));
  return (
    <div
      className={cn(
        "relative w-56 rounded-xl border-2 px-3 py-2.5 shadow-sm transition",
        CATEGORY_STYLE[data.category] ?? CATEGORY_STYLE.flow,
        selected && "shadow-lg outline outline-2 outline-offset-2 outline-indigo-500",
        data.hasError && "border-red-500",
        data.status && STATUS_RING[data.status],
      )}
    >
      {data.nodeType !== "start" && <Handle type="target" position={Position.Top} className="!size-3 !border-2 !border-white !bg-slate-500" />}
      <div className="flex items-center gap-2">
        <span className={cn("flex size-7 shrink-0 items-center justify-center rounded-lg", CATEGORY_ICON[data.category])}>
          <Icon className="size-4" aria-hidden />
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-slate-900">{data.label}</p>
          <p className="truncate text-[11px] uppercase tracking-wide text-slate-500">{data.typeLabel}</p>
        </div>
      </div>
      {data.summary && <p className="mt-1.5 line-clamp-2 text-xs text-slate-600">{data.summary}</p>}
      {data.status && <p className="mt-1 text-[11px] font-medium capitalize text-slate-600">{data.status}</p>}
      {named.length > 0 ? (
        <div className="mt-2 flex justify-between text-[10px] font-medium uppercase text-slate-500">
          {named.map((h) => (
            <span key={h}>{HANDLE_LABEL[h] ?? h}</span>
          ))}
        </div>
      ) : null}
      {named.length > 0
        ? named.map((h, i) => (
            <Handle
              key={h}
              id={h}
              type="source"
              position={Position.Bottom}
              style={{ left: `${((i + 1) / (named.length + 1)) * 100}%` }}
              className={cn("!size-3 !border-2 !border-white", h === "true" || h === "approved" ? "!bg-emerald-500" : "!bg-red-500")}
            />
          ))
        : data.handles.length > 0 && <Handle type="source" position={Position.Bottom} className="!size-3 !border-2 !border-white !bg-slate-500" />}
    </div>
  );
}

export const FlowNode = memo(FlowNodeImpl);
export const nodeTypes = { af: FlowNode };
