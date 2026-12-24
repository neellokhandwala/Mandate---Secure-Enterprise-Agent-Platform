import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApprovalReview } from "../components/ApprovalReview";
import type { Approval } from "../lib/types";

function approval(overrides: Partial<Approval> = {}): Approval {
  return {
    approval_id: "apr_1",
    run_id: "run_1",
    requester_id: "u_mgr_emea",
    requester_role: "regional_manager",
    requester_region: "EMEA",
    status: "pending",
    summary: "Prepare follow-ups",
    created_at: "2026-01-01T00:00:00Z",
    decided_by: null,
    decided_at: null,
    is_mine: false,
    eligibility: {
      "Q-10001": { allowed: true, reason: "allowed" },
      "Q-10002": { allowed: false, reason: "outside region" },
    },
    actions: [
      {
        action_id: "a1",
        tool: "send_followup_email",
        quote_id: "Q-10001",
        args: { quote_id: "Q-10001", to: "procurement@cust.example", subject: "Follow-up", body: "Hello" },
        rationale: "Customer legal review",
        sources: [{ doc_id: "D-00042", title: "Email thread: quote Q-10001", snippet: "legal team is reviewing" }],
        status: "proposed",
      },
      {
        action_id: "a2",
        tool: "add_quote_note",
        quote_id: "Q-10002",
        args: { quote_id: "Q-10002", note: "noted" },
        rationale: "Record follow-up",
        sources: [],
        status: "proposed",
      },
    ],
    ...overrides,
  };
}

describe("ApprovalReview", () => {
  it("shows recipients, source documents and per-quote eligibility; ineligible actions are locked", () => {
    render(<ApprovalReview approval={approval()} onDecide={() => {}} />);
    expect(screen.getByText("procurement@cust.example")).toBeInTheDocument();
    expect(screen.getByText(/D-00042/, { selector: "summary" })).toBeInTheDocument();
    expect(screen.getByText(/legal team is reviewing/)).toBeInTheDocument();
    expect(screen.getByText(/Not eligible: outside region/)).toBeInTheDocument();
    expect(screen.getByLabelText("approve a2")).toBeDisabled();
    expect(screen.getByLabelText("approve a2")).not.toBeChecked();
    expect(screen.getByLabelText("approve a1")).toBeChecked();
  });

  it("sends per-action decisions with edits; ineligible actions are rejected", async () => {
    const onDecide = vi.fn();
    render(<ApprovalReview approval={approval()} onDecide={onDecide} />);
    const row = screen.getByTestId("action-a1");
    await userEvent.click(within(row).getByRole("button", { name: "Edit" }));
    const subject = screen.getByLabelText("edit subject");
    await userEvent.clear(subject);
    await userEvent.type(subject, "Edited subject");
    await userEvent.type(screen.getByLabelText("comment"), "ok");
    await userEvent.click(screen.getByRole("button", { name: "Approve 1 selected" }));
    expect(onDecide).toHaveBeenCalledWith({
      decision: "approve",
      comment: "ok",
      actions: [
        { action_id: "a1", decision: "approve", edits: { subject: "Edited subject" } },
        { action_id: "a2", decision: "reject" },
      ],
    });
  });

  it("does not let the requester decide their own request", () => {
    render(<ApprovalReview approval={approval({ is_mine: true, eligibility: null })} onDecide={() => {}} />);
    expect(screen.getByText(/Separation of duties/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("approve a1")).toBeDisabled();
  });

  it("can reject everything", async () => {
    const onDecide = vi.fn();
    render(<ApprovalReview approval={approval()} onDecide={onDecide} />);
    await userEvent.click(screen.getByRole("button", { name: "Reject all" }));
    expect(onDecide).toHaveBeenCalledWith({ decision: "reject", comment: undefined, actions: [] });
  });
});
