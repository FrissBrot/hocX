import { redirect } from "next/navigation";

import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";

import { TrashPageView } from "./trash-page-view";

// Server-Seite des Papierkorbs (Fotos und Dateien teilen sich die Komponente). Das Backend
// zeigt nur, was das Konto löschen darf (files.manage bzw. photos.manage).
export async function TrashPage({ area }: { area: "photos" | "files" }) {
  const session = await requireSession();
  if (!can(session, "files.manage") && !can(session, "photos.manage")) redirect(`/${area}`);
  return (
    <AppShell initialSession={session}>
      <section className="upload-history-shell">
        <TrashPageView area={area} />
      </section>
    </AppShell>
  );
}
