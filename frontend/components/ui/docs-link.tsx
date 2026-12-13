"use client";

import { ReactNode, useSyncExternalStore } from "react";

import { DocsPage, docsUrl } from "@/lib/docs";

const noSubscribe = () => () => {};

/**
 * Doku-Adresse erst nach der Hydration: die Doku-Domain steht nur im Browser
 * (`window.__HOCX_CONFIG__`), der Server rendert deshalb ohne Link. Über den Server-Snapshot
 * stimmt das erste Client-Rendering mit dem Server-HTML überein (sonst Hydration-Fehler).
 */
export function useDocsUrl(page: DocsPage | undefined, anchor?: string): string | null {
  return useSyncExternalStore(noSubscribe, () => (page ? docsUrl(page, anchor) : null), () => null);
}

/** Link in die Benutzer-Doku (neuer Tab); ohne konfigurierte Doku-Domain nichts. */
export function DocsLink({ page, anchor, children }: { page: DocsPage; anchor?: string; children: ReactNode }) {
  const href = useDocsUrl(page, anchor);
  if (!href) return null;
  return (
    <a className="docs-link" href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}
