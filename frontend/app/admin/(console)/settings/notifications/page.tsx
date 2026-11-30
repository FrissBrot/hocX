import { Suspense } from "react";

import { AdminNotificationCenter } from "@/components/admin/admin-notification-center";
import { backendFetchWithSession } from "@/lib/api/server";
import type { EmailSettings, NotificationSettings, SystemStatus } from "@/types/api";

const EMPTY_SETTINGS: NotificationSettings = {
  ntfy_enabled: false,
  ntfy_server_url: null,
  ntfy_topic: null,
  ntfy_token_set: false,
  admin_url: null,
  reminder_hours: 6,
  status_token: null,
  status_token_set: false,
  status_token_hint: null,
  status_url: null,
  last_sent_at: null,
  last_send_error: null,
  last_send_error_at: null,
};

// Einstellungen › Benachrichtigungen & E-Mail. Der Systemstatus liefert die aktuelle Antwort des
// Statusendpunkts und den Verlauf der Alarme (system_health_event, inkl. Zustellung an ntfy).
// Reiter in der URL (useSearchParams, daher Suspense).
export default async function AdminNotificationsPage() {
  const [settings, emailSettings, systemStatus] = await Promise.all([
    backendFetchWithSession<NotificationSettings>("/api/admin/notifications"),
    backendFetchWithSession<EmailSettings>("/api/admin/notifications/email"),
    backendFetchWithSession<SystemStatus>("/api/admin/system-status"),
  ]);

  return (
    <Suspense fallback={null}>
      <AdminNotificationCenter initialSettings={settings ?? EMPTY_SETTINGS} initialEmail={emailSettings} systemStatus={systemStatus} />
    </Suspense>
  );
}
