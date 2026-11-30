import { ProfileView } from "@/components/profile/profile-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import type { ProfileSection } from "@/lib/profile/sections";
import type { NotificationPreferences, UserSummary } from "@/types/api";

/** Serverseitiger Rahmen der vier Profilrouten: eigenes Konto (Kopf, Angaben) und die
 * Benachrichtigungen (Hinweis in der Bereichsnavigation, wenn der Versand fehlt) vorladen. */
export async function ProfilePage({ section }: { section: ProfileSection }) {
  const session = await requireSession();
  const [me, notifications] = await Promise.all([
    backendFetchWithSession<UserSummary>("/api/users/me"),
    backendFetchWithSession<NotificationPreferences>("/api/users/me/notification-preferences"),
  ]);
  return (
    <AppShell initialSession={session}>
      <ProfileView section={section} session={session} me={me} notifications={notifications} />
    </AppShell>
  );
}
