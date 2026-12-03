import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConfigPanel } from "@/components/builder/ConfigPanel";
import type { GraphNode } from "@/lib/types";
import { META } from "./fixtures";

function setup(node: GraphNode, readOnly = false) {
  const onChange = vi.fn();
  const onDelete = vi.fn();
  render(
    <ConfigPanel
      node={node}
      meta={META}
      agents={[]}
      credentials={[]}
      readOnly={readOnly}
      errors={[]}
      onChange={onChange}
      onLabel={vi.fn()}
      onDelete={onDelete}
    />,
  );
  return { onChange, onDelete };
}

const http = (method: string): GraphNode => ({ id: "http_1", type: "http", label: "Call API", position: { x: 0, y: 0 }, config: { method, url: "https://example.com" } });

describe("ConfigPanel", () => {
  it("warns that write methods need human approval", () => {
    setup(http("POST"));
    expect(screen.getByText(/always pause for human approval/i)).toBeInTheDocument();
  });

  it("does not show the approval warning for GET", () => {
    setup(http("GET"));
    expect(screen.queryByText(/always pause for human approval/i)).not.toBeInTheDocument();
  });

  it("reports config edits", () => {
    const { onChange } = setup(http("GET"));
    fireEvent.change(screen.getByLabelText("URL"), { target: { value: "https://api.example.org/x" } });
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ url: "https://api.example.org/x", method: "GET" }));
  });

  it("keeps the last valid value while JSON is being typed", () => {
    const { onChange } = setup(http("GET"));
    fireEvent.change(screen.getByLabelText("Headers (optional)"), { target: { value: '{"Accept": ' } });
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByText(/not valid json yet/i)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Headers (optional)"), { target: { value: '{"Accept": "application/json"}' } });
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ headers: { Accept: "application/json" } }));
  });

  it("is read only for viewers", () => {
    setup(http("GET"), true);
    expect(screen.getByLabelText("URL")).toBeDisabled();
    expect(screen.queryByRole("button", { name: /delete step/i })).not.toBeInTheDocument();
  });

  it("edits condition rules and hides the compare value for unary operators", () => {
    const node: GraphNode = { id: "c1", type: "condition", label: "Check", position: { x: 0, y: 0 }, config: { rules: [{ left: "{{ upstream }}", operator: "is_empty" }] } };
    const { onChange } = setup(node);
    expect(screen.queryByLabelText("Rule 1 compare to")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /add rule/i }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ rules: expect.arrayContaining([expect.objectContaining({ operator: "is_not_empty" })]) }));
  });

  it("cannot delete the start node", () => {
    setup({ id: "start", type: "start", label: "Start", position: { x: 0, y: 0 }, config: { fields: [] } });
    expect(screen.queryByRole("button", { name: /delete step/i })).not.toBeInTheDocument();
  });
});
