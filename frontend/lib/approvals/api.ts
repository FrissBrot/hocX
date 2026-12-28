import { browserApiFetch } from "@/lib/api/client";
import type { Approval, ApprovalTask } from "@/lib/approvals/types";

export function fetchToDecide(): Promise<{ items: ApprovalTask[]; total: number }> {
  return browserApiFetch("/api/approvals/to-decide");
}

export function fetchMine(): Promise<{ items: Approval[] }> {
  return browserApiFetch("/api/approvals/mine");
}

export function fetchApproval(id: string): Promise<Approval> {
  return browserApiFetch(`/api/approvals/${encodeURIComponent(id)}`);
}

export function decideApproval(
  id: string, body: { approve: boolean; revision: number; reason?: string | null; subject_version?: number | null }, stepUpDescription?: string,
): Promise<Approval> {
  return browserApiFetch(`/api/approvals/${encodeURIComponent(id)}/decide`, { method: "POST", body: JSON.stringify(body), stepUpDescription });
}

export function requestChanges(id: string, body: { revision: number; reason: string }): Promise<Approval> {
  return browserApiFetch(`/api/approvals/${encodeURIComponent(id)}/request-changes`, { method: "POST", body: JSON.stringify(body) });
}

export function withdrawApproval(id: string): Promise<Approval> {
  return browserApiFetch(`/api/approvals/${encodeURIComponent(id)}/withdraw`, { method: "POST" });
}
