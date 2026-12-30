"use client";

import type { ComponentType } from "react";

import { ExpenseSubject } from "@/components/approvals/expense-subject";
import type { Approval } from "@/lib/approvals/types";

/** Gegenstand einer Anfrage im Seitenbereich: jede Art zeigt ihre Fachdaten selbst (Fachmodul bleibt Eigentümer,
 * eigene Leseprüfung im Backend). Neue Arten tragen sich hier ein. */
type SubjectProps = { approval: Approval; onSubjectVersion?: (version: number) => void };

const VIEWS: Record<string, ComponentType<SubjectProps>> = {
  expense_claim: ExpenseSubject,
};

export function ApprovalSubjectView({ approval, onSubjectVersion }: SubjectProps) {
  const View = VIEWS[approval.kind];
  return View ? <View approval={approval} onSubjectVersion={onSubjectVersion} /> : null;
}
