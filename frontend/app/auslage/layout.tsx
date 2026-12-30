import type { Metadata } from "next";

import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/expense-link.css";

// Öffentlich über einen persönlichen Link erreichbar (Auslagen ohne Login, 1.20 K13 FU5): nie in einen Suchindex;
// X-Robots-Tag und Referrer-Policy setzt zusätzlich next.config.mjs.
export const metadata: Metadata = { robots: { index: false, follow: false } };

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="expenseLink">{children}</AreaIntlProvider>;
}
