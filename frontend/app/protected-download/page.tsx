import { Suspense } from "react";

import { ProtectedDownloadPage } from "@/components/classification/protected-download-page";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";

// Klassifizierung K8: vertrauliche Datei nur mit Passwort herunterladen (Ziel aus der Weiterleitung
// des Backends bzw. aus einem «Verschlüsselt herunterladen»-Knopf)
export default async function ProtectedDownloadRoute() {
  const session = await requireSession();
  return (
    <AppShell initialSession={session}>
      <Suspense>
        <ProtectedDownloadPage />
      </Suspense>
    </AppShell>
  );
}
