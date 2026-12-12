import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import "@/app/styles/todos.css";

// Dieselbe Ansicht wie /todos (TodoListView personal): gleiche Styles und Namespaces.
// Die Shell (Seitenleiste, Kopfzeile) steht hier und nicht in page.tsx: so rendert loading.tsx (Ladegerüst)
// innerhalb der Shell - die Navigation verschwindet beim Laden nicht und der Inhalt springt nicht.
export default async function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  const session = await requireSession();
  return (
    <AreaIntlProvider area="myTasks">
      <AppShell initialSession={session}>{children}</AppShell>
    </AreaIntlProvider>
  );
}
