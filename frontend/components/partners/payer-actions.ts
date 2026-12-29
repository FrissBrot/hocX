import { browserApiFetch } from "@/lib/api/client";

import type { PayerLink } from "./partner-types";

export type PayerDecision = "confirm" | "reject" | "end";

/** Vorschlag bestätigen/ablehnen bzw. Zuordnung beenden (POST /finance/payers/{id}/<aktion>). */
export function decidePayer(link: PayerLink, action: PayerDecision, replace = false): Promise<PayerLink> {
  return browserApiFetch<PayerLink>(`/api/finance/payers/${encodeURIComponent(link.id)}/${action}`, {
    method: "POST",
    body: JSON.stringify({ lock_version: link.lock_version, replace }),
  });
}

export function payerBadgeVariant(status: PayerLink["status"]): "success" | "warning" | "neutral" {
  if (status === "confirmed") return "success";
  if (status === "suggested") return "warning";
  return "neutral";
}
