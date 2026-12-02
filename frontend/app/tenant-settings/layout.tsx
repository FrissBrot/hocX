import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/tenant-settings.css";
// Papierkorb-Dialog im Reiter «Abo & Nutzung › Speicher» (1.11, TrashModal)
import "@/app/styles/media.css";

// Liefert die Uebersetzungs-Namespaces dieses Bereichs an den Client (lib/i18n/message-scopes.ts).
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="tenantSettings">{children}</AreaIntlProvider>;
}
