import { getMessages } from "next-intl/server";

// Angaben, die verbindlich in den Rechtstexten stehen (messages/<locale>/legal.json): Hosting aus
// der Datenschutzerklärung (die Datensicherung beschreibt die Website seit 1.9.1 in Alltagssprache
// ohne Werkzeugnamen, website.security.items.backup), Kündigung, Datenexport, Preisänderung und
// Zahlungsfrist sowie die Testphase aus den Nutzungsbedingungen. Die Website zeigt genau diese Sätze, damit es nur eine
// Quelle gibt und keine neuen Zusagen entstehen. Nur serverseitig: die Texte gehen als fertige
// Strings in die Seite, der Namespace «legal» muss deshalb nicht an den Browser
// (lib/i18n/message-scopes.ts).

type Sections = Record<string, Record<string, unknown>>;
type LegalMessages = { legal?: { privacy?: { sections?: Sections }; terms?: { sections?: Sections } } };

export type WebsiteLegalFacts = {
  hosting: string;
  /** Kündigung (terms.termination.p1) und Daten zum Vertragsende (terms.termination.p3) */
  termination: string;
  /** Zahlungsfrist (terms.pricing.p2) und Preisänderungen (terms.pricing.p5) */
  prices: string;
  /** Testphase: Dauer, Umfang, Ende ohne Kosten und Aufbewahrung danach (terms.pricing.p4) */
  trial: string;
};

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function join(...parts: string[]): string {
  return parts.filter(Boolean).join(" ");
}

export async function websiteLegalFacts(): Promise<WebsiteLegalFacts> {
  const legal = ((await getMessages()) as LegalMessages).legal ?? {};
  const recipients = (legal.privacy?.sections?.recipients?.list1 ?? {}) as Record<string, unknown>;
  const terms = legal.terms?.sections ?? {};
  return {
    hosting: text(recipients.hosting),
    termination: join(text(terms.termination?.p1), text(terms.termination?.p3)),
    prices: join(text(terms.pricing?.p2), text(terms.pricing?.p5)),
    trial: text(terms.pricing?.p4),
  };
}
