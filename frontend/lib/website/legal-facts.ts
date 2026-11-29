import { getMessages } from "next-intl/server";

// Hosting und Datensicherung stehen verbindlich in der Datenschutzerklärung
// (messages/<locale>/legal.json, privacy.sections.recipients.list1). Die Website zeigt genau diese
// Sätze, damit es nur eine Quelle gibt. Nur serverseitig: die Texte gehen als fertige Strings in die
// Seite, der Namespace «legal» muss deshalb nicht an den Browser (lib/i18n/message-scopes.ts).

type LegalMessages = { legal?: { privacy?: { sections?: { recipients?: { list1?: Record<string, string> } } } } };

export async function websiteLegalFacts(): Promise<{ hosting: string; backup: string }> {
  const messages = (await getMessages()) as LegalMessages;
  const list = messages.legal?.privacy?.sections?.recipients?.list1 ?? {};
  return { hosting: list.hosting ?? "", backup: list.backup ?? "" };
}
