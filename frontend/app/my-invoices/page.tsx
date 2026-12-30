import { redirect } from "next/navigation";

import { AppShell } from "@/components/ui/app-shell";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { MyInvoicesCards, MyInvoicesTable } from "@/components/invoices/my-invoices-view";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { featureAccess } from "@/lib/permissions";
import type { MyInvoice } from "@/types/api";

// «Meine Rechnungen» (F4, 1.18): die eigenen Rechnungen (an die angemeldete Person), mit Status,
// Fälligkeit und QR-Rechnung als PDF. Sichtbar mit Feature «invoicing»; das Backend liefert nur die
// Rechnungen der Person selbst.
export default async function MyInvoicesPage() {
  const session = await requireSession();
  if (featureAccess(session, "invoicing") === "none") redirect("/");
  const loaded = await backendFetchWithSession<MyInvoice[]>("/api/me/invoices");
  const invoices = loaded ?? [];
  const failed = loaded === null;
  return (
    <AppShell initialSession={session}>
      <ResponsiveView mobile={<MyInvoicesCards invoices={invoices} failed={failed} />} desktop={<MyInvoicesTable invoices={invoices} failed={failed} />} />
    </AppShell>
  );
}
