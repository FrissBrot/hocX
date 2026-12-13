import { MyEventsView } from "@/components/attendance/my-events-view";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";

/** «Meine Termine» (1.16): eigene Einladungen mit Zu-/Absage. Kein eigenes Recht nötig - das
 * Backend liefert nur Termine, zu denen die Person eingeladen ist. */
export default async function MyEventsPage() {
  const session = await requireSession();
  return (
    <AppShell initialSession={session}>
      <MyEventsView />
    </AppShell>
  );
}
