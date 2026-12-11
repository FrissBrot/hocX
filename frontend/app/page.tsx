import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";
import { AppShell } from "@/components/ui/app-shell";
import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import { RouteTabs } from "@/components/ui/route-tabs";
import { dashboardTabs } from "@/components/ui/section-tabs";
import { DashboardBoard } from "@/components/dashboard/dashboard-board";
import type { DashboardData } from "@/components/dashboard/dashboard-types";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import type { SetupState } from "@/types/api";
import "@/app/styles/event-dialog.css";
import "@/app/styles/home.css";
import "@/app/styles/dashboard.css";

export default async function HomePage() {
  const session = await requireSession();
  // Übersicht (1.12): eine gebündelte Anfrage statt je Kachel eine - Widgets, Schwerpunkt und
  // Layout entscheidet der Server nach Berechtigungen und Abo. Schlägt sie fehl, lädt die
  // Übersicht im Browser nach (mit «Erneut laden»). Die Einrichtungskarte (1.11) wird serverseitig
  // vorgeladen (kein Springen der Seite beim Laden); beide Anfragen laufen parallel.
  const [dashboard, setupState] = await Promise.all([
    backendFetchWithSession<DashboardData>("/api/dashboard").catch(() => null),
    session.current_tenant ? backendFetchWithSession<SetupState>("/api/setup").catch(() => null) : null,
  ]);
  // Einrichtung (1.11): neue Vereine (Modus «wizard») öffnen beim ersten Mal einmal den Assistenten,
  // bis «Willkommen gesehen». Neue Konten in Bestandsvereinen (Entscheid E5) führt die Karte hin.
  // Modus und «Willkommen offen» stehen schon in /api/setup; früher kam vorab /api/setup/summary
  // dazu, das serverseitig denselben Stand noch einmal berechnet (TTFB Startseite, Abnahme 1.14.0).
  if (setupState?.welcome_pending && setupState.mode === "wizard") redirect("/setup");
  const t = await getTranslations("nav");
  const userName = session.user?.first_name || session.user?.display_name || "";

  // Die Startseite liegt direkt unter dem Root-Layout (kein eigenes layout.tsx moeglich), daher
  // liefert sie ihre Uebersetzungs-Namespaces hier selbst nach (lib/i18n/message-scopes.ts).
  return (
    <AreaIntlProvider area="dashboard">
      <AppShell initialSession={session}>
        <ResponsiveView
          mobile={<DashboardBoard initialData={dashboard ?? null} userName={userName} setupState={setupState ?? null} variant="mobile" />}
          desktop={
            <>
              <RouteTabs tabs={dashboardTabs(t)} activeHref="/" />
              <DashboardBoard initialData={dashboard ?? null} userName={userName} setupState={setupState ?? null} />
            </>
          }
        />
      </AppShell>
    </AreaIntlProvider>
  );
}
