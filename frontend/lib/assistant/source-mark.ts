"use client";

/**
 * Fundstelle einer Assistenten-Quelle auf einer hocX-Seite markieren (1.19, «Quellen markieren»).
 *
 * Der Klick auf eine Quelle legt die Stelle (Block/Traktandum und wörtlicher Ausschnitt) in den
 * sessionStorage - nie in die Adresse: der Ausschnitt kann Namen enthalten und gehört nicht in
 * Server-Logs, Verlauf oder Referer (wie `lib/search/handoff.ts`). Die Zielseite (`SourceMarkLayer`
 * in der AppShell) sucht den Ausschnitt im angezeigten Text, hebt ihn mit der CSS Custom Highlight API
 * hervor (`::highlight(hocx-source)`), umrandet den Abschnitt (`.source-mark-target`), scrollt hin
 * und setzt den Fokus darauf. Escape auf der markierten Stelle entfernt die Markierung.
 * Rückfall: ohne Highlight-API oder ohne gefundenen Ausschnitt nur der Abschnitt; steht der Text in
 * einem Eingabefeld (Pendenz im Bearbeiten-Dialog), wird er dort ausgewählt.
 */
import type { AssistantSourceAnchor } from "@/lib/assistant/source-links";

const KEY = "hocx-source-mark";
const HIGHLIGHT = "hocx-source";
const TARGET_CLASS = "source-mark-target";
// Eine gemerkte Stelle gilt nur kurz (sonst markierte ein späterer Seitenbesuch noch etwas)
const MAX_AGE_MS = 2 * 60_000;
export const SOURCE_MARK_EVENT = "hocx-source-mark";

export type SourceMark = {
  path: string;
  quote: string | null;
  block: string | null;
  element: string | null;
  at: number;
};

const ID = /^[0-9a-f-]{36}$/;

function pathnameOf(path: string): string {
  return path.split(/[?#]/)[0] ?? path;
}

export function storeSourceMark(path: string, anchor: AssistantSourceAnchor | null | undefined): void {
  const mark: SourceMark = {
    path,
    quote: typeof anchor?.quote === "string" && anchor.quote.trim() ? anchor.quote.slice(0, 300) : null,
    block: anchor?.block && ID.test(anchor.block) ? anchor.block : null,
    element: anchor?.element && ID.test(anchor.element) ? anchor.element : null,
    at: Date.now(),
  };
  try {
    window.sessionStorage.setItem(KEY, JSON.stringify(mark));
  } catch {
    // ohne sessionStorage öffnet die Quelle die Seite trotzdem, nur ohne Markierung
  }
  window.dispatchEvent(new CustomEvent(SOURCE_MARK_EVENT));
}

/** Gemerkte Stelle für diese Seite (ohne sie zu verbrauchen); null, wenn keine oder zu alt. */
export function peekSourceMark(pathname: string): SourceMark | null {
  try {
    const raw = JSON.parse(window.sessionStorage.getItem(KEY) ?? "null") as SourceMark | null;
    if (!raw || typeof raw.path !== "string" || typeof raw.at !== "number") return null;
    if (Date.now() - raw.at > MAX_AGE_MS) {
      // Abgelaufen (Seite nie geöffnet): der Ausschnitt bleibt nicht im Tab liegen
      clearSourceMark();
      return null;
    }
    if (pathnameOf(raw.path) !== pathname) return null;
    // Beim Lesen erneut prüfen (Verteidigung in der Tiefe, die Werte landen in Selektoren)
    return {
      path: raw.path,
      quote: typeof raw.quote === "string" ? raw.quote.slice(0, 300) : null,
      block: typeof raw.block === "string" && ID.test(raw.block) ? raw.block : null,
      element: typeof raw.element === "string" && ID.test(raw.element) ? raw.element : null,
      at: raw.at,
    };
  } catch {
    return null;
  }
}

/** Eine schon verbrauchte Stelle zurücklegen (unverändert, mit ihrem Zeitpunkt): die Zielseite wurde neu eingehängt,
 * bevor die Markierung sichtbar blieb (``SourceMarkLayer``). */
export function restoreSourceMark(mark: SourceMark): void {
  try {
    // Nie eine neuere Stelle (Klick auf eine andere Quelle) überschreiben, nur auf derselben Seite
    if (window.sessionStorage.getItem(KEY) !== null || pathnameOf(mark.path) !== window.location.pathname) return;
    window.sessionStorage.setItem(KEY, JSON.stringify(mark));
  } catch {
    // ohne sessionStorage keine zweite Chance
  }
}

export function clearSourceMark(): void {
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // ignorieren
  }
}

/** Text für den Vergleich: Kleinbuchstaben, NFC, Leerraum zusammengezogen; `map` = Index im Original. */
export function normalizeForMatch(text: string): { norm: string; map: number[] } {
  let norm = "";
  const map: number[] = [];
  let space = false;
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (/\s/.test(char)) {
      if (!space && norm.length > 0) {
        norm += " ";
        map.push(index);
      }
      space = true;
      continue;
    }
    space = false;
    const lower = char.normalize("NFC").toLocaleLowerCase();
    for (const part of lower) {
      norm += part;
      map.push(index);
    }
  }
  return { norm, map };
}

function textNodes(root: Node): Text[] {
  const doc = root.ownerDocument ?? (root as Document);
  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = node.parentElement;
      if (!parent || !node.nodeValue) return NodeFilter.FILTER_REJECT;
      if (parent.closest("script, style, noscript, [hidden], [aria-hidden='true'], [data-source-mark-skip]")) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const nodes: Text[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) nodes.push(node as Text);
  return nodes;
}

/** Bereich des Ausschnitts im Text unter `root` (Gross/klein und Leerraum egal), sonst null. */
export function findQuoteRange(root: Node, quote: string): Range | null {
  const needle = normalizeForMatch(quote.trim()).norm;
  if (needle.length < 3) return null;
  const nodes = textNodes(root);
  // Ganzer Text mit Positionen je Knoten; Knotengrenzen zählen als Leerraum (Zeilen, Zellen)
  let joined = "";
  const owners: { node: Text; offset: number }[] = [];
  for (const node of nodes) {
    const value = node.nodeValue ?? "";
    for (let index = 0; index < value.length; index++) {
      joined += value[index];
      owners.push({ node, offset: index });
    }
    joined += " ";
    owners.push({ node, offset: value.length });
  }
  const { norm, map } = normalizeForMatch(joined);
  const at = norm.indexOf(needle);
  if (at < 0) return null;
  const first = owners[map[at]];
  const last = owners[map[at + needle.length - 1]];
  if (!first || !last) return null;
  const range = (root.ownerDocument ?? document).createRange();
  range.setStart(first.node, first.offset);
  range.setEnd(last.node, Math.min(last.offset + 1, last.node.length));
  return range;
}

function scrollParent(element: HTMLElement): HTMLElement | null {
  for (let node = element.parentElement; node; node = node.parentElement) {
    const style = window.getComputedStyle(node);
    if (/(auto|scroll)/.test(style.overflowY) && node.scrollHeight > node.clientHeight) return node;
  }
  return null;
}

function reducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Nur den eigenen Scroll-Container bewegen (nie scrollIntoView: das scrollte jeden Vorfahren mit). */
function bringIntoView(target: HTMLElement): void {
  const behavior: ScrollBehavior = reducedMotion() ? "auto" : "smooth";
  const container = scrollParent(target);
  const rect = target.getBoundingClientRect();
  if (container) {
    const box = container.getBoundingClientRect();
    const top = container.scrollTop + rect.top - box.top - Math.max(0, (box.height - rect.height) / 3);
    container.scrollTo({ top: Math.max(0, top), behavior });
    return;
  }
  window.scrollTo({ top: Math.max(0, window.scrollY + rect.top - window.innerHeight / 3), behavior });
}

function supportsHighlight(): boolean {
  return typeof CSS !== "undefined" && "highlights" in CSS && typeof (window as { Highlight?: unknown }).Highlight === "function";
}

export type MarkResult = { found: "quote" | "section" | "field" | "none"; clear: () => void };

function inputWithQuote(root: ParentNode, quote: string): HTMLInputElement | HTMLTextAreaElement | null {
  const needle = normalizeForMatch(quote).norm;
  for (const field of Array.from(root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("textarea, input[type='text'], input:not([type])"))) {
    if (normalizeForMatch(field.value).norm.includes(needle)) return field;
  }
  return null;
}

/** Bereich, in dem gesucht wird: Block, sonst Traktandum, sonst die ganze Seite. */
export function markScope(doc: Document, mark: Pick<SourceMark, "block" | "element">): HTMLElement | null {
  if (mark.block) return doc.querySelector<HTMLElement>(`[data-block-id="${CSS.escape(mark.block)}"]`);
  if (mark.element) return doc.getElementById(`protocol-element-${mark.element}`);
  return doc.querySelector<HTMLElement>("main") ?? doc.body;
}

/**
 * Markiert die Stelle in `scope`. `allowSection`: ohne gefundenen Ausschnitt den Abschnitt selbst markieren
 * (nur wenn der Abschnitt eine echte Stelle ist - Block/Traktandum, nicht die ganze Seite).
 */
export function applySourceMark(scope: HTMLElement, quote: string | null,
  { allowSection, preciseScope = false }: { allowSection: boolean; preciseScope?: boolean }): MarkResult {
  const cleanups: (() => void)[] = [];
  const clear = () => {
    while (cleanups.length) cleanups.pop()?.();
  };
  let found: MarkResult["found"] = "none";
  let target: HTMLElement | null = null;
  const range = quote ? findQuoteRange(scope, quote) : null;
  if (range) {
    found = "quote";
    if (supportsHighlight()) {
      const registry = (CSS as unknown as { highlights: Map<string, unknown> }).highlights;
      const HighlightCtor = (window as unknown as { Highlight: new (...ranges: Range[]) => unknown }).Highlight;
      registry.set(HIGHLIGHT, new HighlightCtor(range));
      cleanups.push(() => registry.delete(HIGHLIGHT));
    }
    const start = range.startContainer.parentElement;
    // Block/Traktandum bekannt: der ganze Abschnitt ist die Stelle (Rahmen, Fokus), der Satz ist hervorgehoben
    target = allowSection || preciseScope ? scope : start?.closest<HTMLElement>("li, tr, p, td, dd, h1, h2, h3, h4, label, article, section, [role='row'], div") ?? start;
  } else if (quote) {
    const field = inputWithQuote(scope.ownerDocument.body, quote);
    if (field) {
      const at = normalizeForMatch(field.value).norm.indexOf(normalizeForMatch(quote).norm);
      field.focus({ preventScroll: true });
      // Auswahl ist ungefähr (Leerraum zusammengezogen) - genau genug, um die Stelle zu zeigen
      if (at >= 0) field.setSelectionRange(at, Math.min(field.value.length, at + quote.length));
      bringIntoView(field);
      return { found: "field", clear };
    }
  }
  if (!target && allowSection) {
    target = scope;
    found = "section";
  }
  if (!target) return { found, clear };
  target.classList.add(TARGET_CLASS);
  cleanups.push(() => target?.classList.remove(TARGET_CLASS));
  if (!target.hasAttribute("tabindex")) {
    // Fokus auf die markierte Stelle; nur vorübergehend fokussierbar, nicht im Tab-Fluss
    target.setAttribute("tabindex", "-1");
    cleanups.push(() => target?.removeAttribute("tabindex"));
  }
  const onKey = (event: KeyboardEvent) => {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    event.preventDefault();
    clear();
  };
  target.addEventListener("keydown", onKey); // a11y-ok: Listener nur auf der markierten Stelle (kein Kürzel), Escape entfernt die Markierung
  cleanups.push(() => target?.removeEventListener("keydown", onKey));
  bringIntoView(target);
  target.focus({ preventScroll: true });
  return { found, clear };
}
