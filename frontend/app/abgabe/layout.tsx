import type { Metadata } from "next";

import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";

// Öffentlich über einen Token erreichbar (persönlicher Abgabe-Link): nie in einen Suchindex (ABG-004); den
// Header X-Robots-Tag setzt zusätzlich next.config.mjs.
export const metadata: Metadata = { robots: { index: false, follow: false } };

// Öffentliche Seite «Meine Abgabe» (persönlicher Link, ohne Login): eigene Übersetzungen.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="submissionAccess">{children}</AreaIntlProvider>;
}
