import type { Metadata } from "next";

import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/share.css";

// Öffentlich über einen Token erreichbar (Freigabelink): nie in einen Suchindex (ABG-004); den
// Header X-Robots-Tag setzt zusätzlich next.config.mjs.
export const metadata: Metadata = { robots: { index: false, follow: false } };

// Liefert die Uebersetzungs-Namespaces dieses Bereichs an den Client (lib/i18n/message-scopes.ts).
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="share">{children}</AreaIntlProvider>;
}
