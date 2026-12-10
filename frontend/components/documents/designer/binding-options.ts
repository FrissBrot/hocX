// Datenfelder für das Einfügen per «{» im Text (Studio P3, Design 45feb388e3e2 Zustand 04): Liste aus
// dem Katalog (Bindungen, im Wiederholungskontext zuerst die Felder des Eintrags) und Suche über
// Gruppe, Feldname und Pfad. Reine Hilfsfunktionen; die Liste selbst rendert binding-insert.tsx
// (erst beim Öffnen geladen).

import { bindingLabel } from "@/components/documents/studio-labels";
import type { BindingInfo, Capabilities, StudioCatalog } from "@/lib/documents/api";

type TFunc = ((key: string, values?: Record<string, string | number>) => string) & { has?: (key: string) => boolean };

export type BindingOption = {
  path: string;
  label: string;
  group: string;
  type: string;
  access: BindingInfo["access"];
  /** Dem eigenen Konto fehlt das Recht: nicht einfügbar (wie in der Feldauswahl) */
  restricted: boolean;
  needsProtocol: boolean;
};

// Gleiche Typen wie die Feldauswahl eines Datenfelds im Text (fields.tsx, TextContentEditor)
export const TEXT_BINDING_TYPES: BindingInfo["type"][] = ["text", "date", "number", "amount", "percent", "bool", "list"];
const MAX_QUERY = 40;
const MAX_RESULTS = 40;

export function isRestricted(binding: Pick<BindingInfo, "access">, capabilities: Pick<Capabilities, "finance_data" | "personal_data">): boolean {
  return (binding.access === "finance" && !capabilities.finance_data) || (binding.access === "writer" && !capabilities.personal_data);
}

/** Rechtehinweis eines Felds: beim Export füllt hocX es mit den Rechten der exportierenden Person. */
export function accessHintKey(access: BindingInfo["access"]): string | null {
  if (access === "finance") return "fieldInsert.accessFinance";
  if (access === "writer") return "fieldInsert.accessPersonal";
  return null;
}

export function bindingOptions(t: TFunc, catalog: Pick<StudioCatalog, "bindings" | "document_types">, capabilities: Pick<Capabilities, "finance_data" | "personal_data">, documentType: string, scope: string | null | undefined): BindingOption[] {
  const needsProtocolOk = catalog.document_types.find((item) => item.key === documentType)?.needs_protocol ?? false;
  const options: BindingOption[] = [];
  const scopeBinding = scope ? catalog.bindings.find((item) => item.path === scope) : null;
  if (scopeBinding) {
    const group = bindingLabel(t, scopeBinding.path);
    for (const field of scopeBinding.item_fields) {
      if (!TEXT_BINDING_TYPES.includes(field.type as BindingInfo["type"])) continue;
      options.push({ path: `item.${field.key}`, label: bindingLabel(t, `item.${field.key}`), group, type: field.type, access: scopeBinding.access, restricted: isRestricted(scopeBinding, capabilities), needsProtocol: false });
    }
  }
  for (const binding of catalog.bindings) {
    if (!TEXT_BINDING_TYPES.includes(binding.type)) continue;
    options.push({
      path: binding.path,
      label: bindingLabel(t, binding.path),
      group: t(`bindingGroup.${binding.group}`),
      type: binding.type,
      access: binding.access,
      restricted: isRestricted(binding, capabilities),
      needsProtocol: binding.needs_protocol && !needsProtocolOk,
    });
  }
  return options;
}

function normalize(value: string): string {
  return value.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

/** Treffer für die Eingabe nach «{»: alle Wörter müssen in «Gruppe Feld Pfad» vorkommen. */
export function filterBindingOptions(options: BindingOption[], query: string): BindingOption[] {
  const words = normalize(query).split(/\s+/).filter(Boolean);
  const matches = words.length === 0 ? options : options.filter((option) => {
    const haystack = normalize(`${option.group} ${option.label} ${option.path}`);
    return words.every((word) => haystack.includes(word));
  });
  return matches.slice(0, MAX_RESULTS);
}

/** Offenes «{»: Position der Klammer und der Suchtext bis zum Cursor; ``null`` = schliessen. */
export type InsertTrigger = { start: number; query: string };

/** Nach einer Eingabe im Textfeld: «{» getippt öffnet, weiteres Tippen sucht; Zeilenumbruch, «}»,
 * Löschen der Klammer oder ein Cursor davor schliesst. */
export function nextTrigger(previous: string, next: string, caret: number, current: InsertTrigger | null): InsertTrigger | null {
  if (next.length > previous.length && caret > 0 && next[caret - 1] === "{") return { start: caret - 1, query: "" };
  if (!current) return null;
  if (next[current.start] !== "{" || caret <= current.start) return null;
  const query = next.slice(current.start + 1, caret);
  if (/[\n{}]/.test(query) || query.length > MAX_QUERY) return null;
  return { start: current.start, query };
}
