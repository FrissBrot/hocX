import "@/app/styles/person.css";
import type { ReactNode } from "react";

/** SVG-Rahmen der Symbole der Personenseite (Design «Personenseite», 1.17); die Pfade stehen dort,
 * wo sie gebraucht werden, damit das Bundle der Seite klein bleibt. */
export function PersonSvg({ size = 16, children }: { size?: number; children: ReactNode }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {children}
    </svg>
  );
}

const PATHS = {
  person: <><circle cx="12" cy="8" r="3.5" /><path d="M5 20c.8-3.6 3.6-5.5 7-5.5s6.2 1.9 7 5.5" /></>,
  calendar: <><rect x="3.5" y="5" width="17" height="16" rx="2" /><path d="M3.5 10h17M8 3v4M16 3v4" /></>,
  key: <><circle cx="8" cy="15" r="3.5" /><path d="M10.5 12.5L19 4M16 7l2.5 2.5M14 9l2 2" /></>,
  fines: <><rect x="3" y="6.5" width="18" height="11" rx="2" /><circle cx="12" cy="12" r="2.5" /><path d="M6.5 9.5v5M17.5 9.5v5" /></>,
  copy: <><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V5.5A1.5 1.5 0 0014.5 4h-9A1.5 1.5 0 004 5.5v9A1.5 1.5 0 005.5 16H8" /></>,
} satisfies Record<string, ReactNode>;

export type PersonIconName = keyof typeof PATHS;

export function PersonIcon({ name, size = 16 }: { name: PersonIconName; size?: number }) {
  return <PersonSvg size={size}>{PATHS[name]}</PersonSvg>;
}

/** Karte der Personenseite: Symbol, Titel, Aktionen rechts, Inhalt. Ohne Hooks, damit auch
 * Serverkomponenten (Funktionen und Zuweisungen) sie nutzen können. */
export function PersonCard({ id, icon, title, actions, editing, children, testId, titleRef }: {
  id: string;
  icon: ReactNode;
  title: string;
  actions?: ReactNode;
  editing?: boolean;
  children: ReactNode;
  testId?: string;
  titleRef?: React.Ref<HTMLHeadingElement>;
}) {
  return (
    <section id={id} className={`card section-card pp-card${editing ? " pp-card-editing" : ""}`} aria-labelledby={`${id}-title`} data-testid={testId}>
      <header className="pp-card-head">
        <span className="pp-card-icon">{icon}</span>
        <h2 id={`${id}-title`} ref={titleRef} tabIndex={titleRef ? -1 : undefined} className="pp-card-title">{title}</h2>
        {actions ? <span className="pp-card-actions">{actions}</span> : null}
      </header>
      {children}
    </section>
  );
}
