import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/connections.css";
import "@/app/styles/claude-access.css";

// «Mein Profil › Verbindungen» (1.9.1, früher /connections): Kalender-Abos, Apple Erinnerungen und
// Claude brauchen die Namespaces des Bereichs «connections» (lib/i18n/message-scopes.ts).
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="connections">{children}</AreaIntlProvider>;
}
