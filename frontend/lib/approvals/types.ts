// Anfragen mit Entscheid (1.20 K12): Formen wie backend/app/schemas/approval.py.

export type ApprovalStatus = "open" | "approved" | "rejected" | "changes_requested" | "withdrawn";

export type ApprovalTask = {
  source: "approval" | "supplier_invoice" | "time";
  id: string;
  kind: string;
  title: string;
  amount_rappen: number | null;
  currency: string;
  requester_name: string | null;
  submitted_at: string | null;
  waiting_days: number;
  count: number;
  minutes: number | null;
  href: string | null;
};

export type ApprovalEntry = { action: string; revision: number; actor_name: string | null; reason: string | null; created_at: string };

export type Approval = {
  id: string;
  kind: string;
  subject_ref: string | null;
  revision: number;
  status: ApprovalStatus;
  title: string;
  amount_rappen: number | null;
  currency: string;
  requester_name: string | null;
  is_mine: boolean;
  reason: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  submitted_at: string;
  created_at: string;
  can_decide: boolean;
  can_withdraw: boolean;
  step_up: boolean;
  history: ApprovalEntry[];
};

/** Ab so vielen Tagen Warten ist eine Zeile auffällig (Erinnerung nach 7 Tagen, Entscheid E7 a). */
export const WAITING_WARN_DAYS = 7;
