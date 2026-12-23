import type { ReactNode } from "react";

// Gemeinsame Bausteine der Seite «Datenschutz» (Design 2026-11-30): Karten mit Kopf, Fakten-Liste
// (dl) und Hinweisfläche mit optionaler Aktion. Optik in app/styles/privacy-settings.css.

export type PrivacyTone = "success" | "warning" | "info" | "neutral";

/** Karte mit Titel (h3), optionalem Zähler, Beschreibung und Aktionen rechts im Kopf. */
export function PrivacyCard({ id, title, count, description, actions, children, className }: {
  id?: string;
  title?: string;
  count?: number | null;
  description?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card privacy-card${id ? " settings-anchor" : ""}${className ? ` ${className}` : ""}`} id={id} data-search-anchor={id}>
      {title || actions ? (
        <div className="privacy-card-head">
          <div className="privacy-card-heading">
            {title ? (
              <h3 className="privacy-card-title">
                {title}
                {count !== undefined && count !== null ? <span className="privacy-card-count">{count}</span> : null}
              </h3>
            ) : null}
            {description ? <p className="muted privacy-card-desc prose">{description}</p> : null}
          </div>
          {actions ? <div className="privacy-card-actions">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

/** Schlüssel-Wert-Liste (Stand, Version, Inhalt des Exports …). */
export function PrivacyFacts({ items, stacked = false }: { items: { label: string; value: ReactNode; muted?: boolean }[]; stacked?: boolean }) {
  return (
    <dl className={stacked ? "privacy-facts privacy-facts-stacked" : "privacy-facts"}>
      {items.map((item) => (
        <div key={item.label} className="privacy-fact">
          <dt>{item.label}</dt>
          <dd className={item.muted ? "muted" : undefined}>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Dauerhafter Hinweis mit Titel und Aktion (StatusBanner kann keine Knöpfe tragen). */
export function PrivacyCallout({ tone, title, children, action, className }: { tone: PrivacyTone; title?: string; children: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={`privacy-callout privacy-callout-${tone}${className ? ` ${className}` : ""}`}>
      <div className="privacy-callout-text">
        {title ? <strong className="privacy-callout-title">{title}</strong> : null}
        <span>{children}</span>
      </div>
      {action ? <div className="privacy-callout-action">{action}</div> : null}
    </div>
  );
}

export type PrivacyIconName = "contract" | "visibility" | "retention" | "export" | "refresh";

const PATHS: Record<PrivacyIconName, string> = {
  contract: "M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5M10 16h5",
  visibility: "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zM12 15a3 3 0 100-6 3 3 0 000 6z",
  retention: "M12 7v5l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0z",
  export: "M4 7.5L12 3l8 4.5v9L12 21l-8-4.5zM4 7.5l8 4.5 8-4.5M12 12v9",
  refresh: "M20 12a8 8 0 01-14.3 4.9M4 12a8 8 0 0114.3-4.9M18.5 3v4.5H14M5.5 21v-4.5H10",
};

export function PrivacyIcon({ name, className }: { name: PrivacyIconName; className?: string }) {
  return (
    <svg className={className} width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
