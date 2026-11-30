import { ClaudeConsentView } from "@/components/claude-access/consent-view";

// Zustimmungsseite «Claude verbinden» (API-Vertrag Abschnitt 3): OAuth «authorize» des Connectors
// leitet mit #request=<id> hierher. Die ID steht im Fragment und erreicht keinen Server, deshalb
// prüft die Seite Sitzung und Anfrage im Browser (ohne Sitzung: merken und auf /login, siehe
// lib/claude-access/consent-return.ts). proxy.ts lässt die Route dafür ohne Sitzung durch; ohne
// Anmeldung zeigt sie nichts.
export default function ClaudeConnectPage() {
  return <ClaudeConsentView />;
}
