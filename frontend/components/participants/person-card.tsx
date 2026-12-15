import "@/app/styles/person.css";
import type { ReactNode } from "react";

/** Symbole der Personenseite (Design «Personenseite», 1.17); reine Pfade, kein Client-Code. */
const PATHS = {
  person: <><circle cx="12" cy="8" r="3.5" /><path d="M5 20c.8-3.6 3.6-5.5 7-5.5s6.2 1.9 7 5.5" /></>,
  phone: <path d="M6.5 3.5h3l1.5 4-2 1.5a11 11 0 005.9 5.9l1.5-2 4 1.5v3a2 2 0 01-2 2A16.5 16.5 0 014.5 5.5a2 2 0 012-2z" />,
  home: <path d="M4 11l8-6.5 8 6.5M6 9.5V20h12V9.5" />,
  cake: <><path d="M4.5 20.5h15v-7a2 2 0 00-2-2h-11a2 2 0 00-2 2z" /><path d="M4.5 16c2 0 2-1.5 3.75-1.5S10.25 16 12 16s2-1.5 3.75-1.5S17.75 16 19.5 16M12 11.5V8M12 5.5v-.01" /></>,
  badge: <><circle cx="12" cy="9" r="5" /><path d="M9 13.5L8 20.5l4-2 4 2-1-7" /></>,
  calendar: <><rect x="3.5" y="5" width="17" height="16" rx="2" /><path d="M3.5 10h17M8 3v4M16 3v4" /></>,
  key: <><circle cx="8" cy="15" r="3.5" /><path d="M10.5 12.5L19 4M16 7l2.5 2.5M14 9l2 2" /></>,
  fines: <><rect x="3" y="6.5" width="18" height="11" rx="2" /><circle cx="12" cy="12" r="2.5" /><path d="M6.5 9.5v5M17.5 9.5v5" /></>,
  users: <><circle cx="9" cy="8.5" r="3" /><path d="M3.5 19c.6-3 2.8-4.6 5.5-4.6s4.9 1.6 5.5 4.6" /><path d="M15.5 6a3 3 0 010 5.6M17.5 14.6c1.6.6 2.7 2 3 4.4" /></>,
  copy: <><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V5.5A1.5 1.5 0 0014.5 4h-9A1.5 1.5 0 004 5.5v9A1.5 1.5 0 005.5 16H8" /></>,
  eye: <><path d="M2.8 12s3.4-6.5 9.2-6.5 9.2 6.5 9.2 6.5-3.4 6.5-9.2 6.5S2.8 12 2.8 12z" /><circle cx="12" cy="12" r="2.8" /></>,
  history: <><path d="M4 12a8 8 0 102.3-5.6L4 8.5" /><path d="M4 4v4.5h4.5M12 8v4.5l3 2" /></>,
  lock: <><rect x="5" y="10.5" width="14" height="9.5" rx="2" /><path d="M8 10.5V8a4 4 0 018 0v2.5" /></>,
  info: <><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5M12 8v.01" /></>,
} satisfies Record<string, ReactNode>;

export type PersonIconName = keyof typeof PATHS;

export function PersonIcon({ name, size = 16 }: { name: PersonIconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}

/** Karte der Personenseite: Symbol, Titel, Aktionen rechts, Inhalt. Ohne Hooks, damit auch
 * Serverkomponenten (Funktionen und Zuweisungen) sie nutzen können. */
export function PersonCard({ id, icon, title, actions, editing, children, testId, titleRef }: {
  id: string;
  icon: PersonIconName;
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
        <span className="pp-card-icon"><PersonIcon name={icon} /></span>
        <h2 id={`${id}-title`} ref={titleRef} tabIndex={titleRef ? -1 : undefined} className="pp-card-title">{title}</h2>
        {actions ? <span className="pp-card-actions">{actions}</span> : null}
      </header>
      {children}
    </section>
  );
}
