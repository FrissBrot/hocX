"use client";

import type { ComponentType } from "react";

import { ExpenseSubject } from "@/components/approvals/expense-subject";
import type { Approval } from "@/lib/approvals/types";

/** Gegenstand einer Anfrage im Seitenbereich: jede Art zeigt ihre Fachdaten selbst (Fachmodul bleibt Eigentümer,
 * eigene Leseprüfung im Backend). Neue Arten tragen sich hier ein. */
const VIEWS: Record<string, ComponentType<{ approval: Approval }>> = {
  expense_claim: ExpenseSubject,
};

export function ApprovalSubjectView({ approval }: { approval: Approval }) {
  const View = VIEWS[approval.kind];
  return View ? <View approval={approval} /> : null;
}
