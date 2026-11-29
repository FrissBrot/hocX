import "@/app/styles/login.css";
import "@/app/styles/claude-access.css";

import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import { StepUpProvider } from "@/contexts/step-up-context";

// Zustimmungsseite des OAuth-Ablaufs «Claude verbinden» (zentrale Domain, bewusst minimal, ohne
// App-Shell): Rahmen aus dem Login, Übersetzungen claudeAccess (lib/i18n/message-scopes.ts).
// StepUpProvider: «Verbinden» verlangt eine frische Bestätigung (Step-up «mfa», Vertrag Abschnitt 3).
// Einbetten in Frames verbietet X-Frame-Options: DENY (next.config.mjs) für alle Seiten.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <AreaIntlProvider area="claudeConsent">
      <StepUpProvider>{children}</StepUpProvider>
    </AreaIntlProvider>
  );
}
