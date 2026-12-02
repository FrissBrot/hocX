import { Suspense } from "react";

import { InboxPage } from "@/components/notifications/inbox-page";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";

export default async function NotificationsPage() {
  const session = await requireSession();
  return (
    <AppShell initialSession={session}>
      {/* useSearchParams (Bereich, Filter in der URL) braucht eine Suspense-Grenze */}
      <Suspense>
        <InboxPage showOrg={can(session, "settings.manage")} />
      </Suspense>
    </AppShell>
  );
}
