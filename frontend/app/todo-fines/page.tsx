import { redirect } from "next/navigation";

import { requireSession } from "@/lib/api/server";
import { finesEnabled } from "@/lib/fines-access";

// Früher eigene Seite der Pendenzen-Bussen: die Bussen stehen jetzt gemeinsam unter /fines, Regeln
// und Tarife unter Konfiguration > Bussen-Konfiguration (/fine-settings). Alte Links leiten um.
export default async function TodoFinesPage() {
  // Ohne Bussen-System (1.15) gibt es /fines nicht: direkt zur Übersicht statt doppelt umleiten.
  const session = await requireSession();
  redirect(finesEnabled(session) ? "/fines" : "/");
}
