import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import "@/app/styles/todos.css";

// Liefert die Uebersetzungs-Namespaces dieses Bereichs an den Client (lib/i18n/message-scopes.ts).
// Die Shell steht hier im Layout (1.16): Sie bleibt beim Laden der Liste (loading.tsx) sichtbar und
// verschwindet nicht mehr kurz. requireSession() ist je Anfrage gecacht, die Seite teilt den Abruf.
export default async function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  const session = await requireSession();
  return (
    <AreaIntlProvider area="todos">
      <AppShell initialSession={session}>{children}</AppShell>
    </AreaIntlProvider>
  );
}
