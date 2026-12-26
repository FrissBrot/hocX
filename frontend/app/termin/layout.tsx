import type { Metadata } from "next";

import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/event-rsvp.css";

// Öffentlich über einen persönlichen Link erreichbar (An-/Abmelden, 1.19 D1): nie in einen Suchindex;
// den Header X-Robots-Tag und Referrer-Policy setzt zusätzlich next.config.mjs.
export const metadata: Metadata = { robots: { index: false, follow: false } };

// Öffentliche Seite «An- oder abmelden» (ohne Login): eigene Übersetzungen.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="eventRsvp">{children}</AreaIntlProvider>;
}
