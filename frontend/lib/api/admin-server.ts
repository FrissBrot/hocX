import { redirect } from "next/navigation";
import { cache } from "react";

import { ADMIN_SESSION_REJECTED_DIGEST } from "@/lib/admin-gate";
import { backendFetchWithSessionResult } from "@/lib/api/server";
import { AdminSessionInfo } from "@/types/api";

// cache(): Layout der Konsole und Seite fragen die Sitzung im selben Request nur einmal ab.
export const requireAdminSession = cache(async function requireAdminSession(): Promise<AdminSessionInfo> {
  const result = await backendFetchWithSessionResult<AdminSessionInfo>("/api/admin/auth/session");
  if (!result.ok) {
    // Siehe requireSession() in server.ts: ein nicht erreichbares Backend darf nie wie "nicht
    // eingeloggt" behandelt werden, sonst entsteht derselbe Login-Loop im Admin-Panel.
    if (result.status === null) {
      throw new Error("Sitzungsprüfung fehlgeschlagen (Backend nicht erreichbar)"); // i18n-ok: Server-Log, error.tsx zeigt eigenen Text
    }
    // Das Backend war erreichbar, hat die Prüfung aber abgelehnt (z. B. 404 vom Admin-Gate, 1.10.2).
    // Eigener digest: error.tsx zeigt dann «Admin-Sitzung konnte nicht geprüft werden» statt
    // «Verbindung unterbrochen» (Next.js übernimmt einen gesetzten digest unverändert).
    // Hinweis nur im Server-Log (nicht in der Oberfläche): häufigste Ursache ist das Admin-Gate
    console.error( // i18n-ok: Server-Log
      `[requireAdminSession] Backend lehnt die Admin-Sitzungsprüfung ab (HTTP ${result.status}). Admin-Gate: ist dieser Dienst in ADMIN_FRONTEND_HOSTS und im Netz edge? (RUNBOOK «Netze»)` // i18n-ok: Server-Log
    );
    const error = new Error(`Admin-Sitzungsprüfung abgelehnt (HTTP ${result.status})`) as Error & { digest?: string }; // i18n-ok: Server-Log
    error.digest = ADMIN_SESSION_REJECTED_DIGEST;
    throw error;
  }
  if (!result.data.authenticated) {
    redirect("/admin/login");
  }
  return result.data;
});
