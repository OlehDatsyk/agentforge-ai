import { render, screen } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { describe, expect, it } from "vitest";
import { type AFNode, nodeTypes } from "@/components/builder/FlowNode";

function renderNode(node: AFNode) {
  return render(
    <div style={{ width: 800, height: 600 }}>
      <ReactFlowProvider>
        <ReactFlow nodes={[node]} edges={[]} nodeTypes={nodeTypes} />
      </ReactFlowProvider>
    </div>,
  );
}

describe("FlowNode", () => {
  it("shows a true and a false output for conditions", () => {
    renderNode({
      id: "c1",
      type: "af",
      position: { x: 0, y: 0 },
      data: { label: "Is urgent?", nodeType: "condition", category: "flow", typeLabel: "Conditional Branch", handles: ["true", "false"], config: {} },
    });
    expect(screen.getByText("Is urgent?")).toBeInTheDocument();
    expect(screen.getByText("true")).toBeInTheDocument();
    expect(screen.getByText("false")).toBeInTheDocument();
    expect(document.querySelectorAll(".react-flow__handle.source")).toHaveLength(2);
  });

  it("shows the run status", () => {
    renderNode({
      id: "a1",
      type: "af",
      position: { x: 0, y: 0 },
      data: { label: "Research", nodeType: "agent", category: "ai", typeLabel: "AI Agent", handles: [null], config: {}, status: "failed" },
    });
    expect(screen.getByText("failed")).toBeInTheDocument();
  });
});
