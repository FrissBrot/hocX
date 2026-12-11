import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/lists.css";
import "@/app/styles/tabular-import.css";
import "@/app/styles/lists-protocols.css";

// Liefert die Uebersetzungs-Namespaces dieses Bereichs an den Client (lib/i18n/message-scopes.ts).
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="lists">{children}</AreaIntlProvider>;
}
