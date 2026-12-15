import type { ReactNode } from "react";

import { PersonSvg } from "@/components/participants/person-card";

/** Symbole nur für Kontaktdaten und Funktionen (Design «Personenseite», 1.17) */
const PATHS = {
  phone: <path d="M6.5 3.5h3l1.5 4-2 1.5a11 11 0 005.9 5.9l1.5-2 4 1.5v3a2 2 0 01-2 2A16.5 16.5 0 014.5 5.5a2 2 0 012-2z" />,
  home: <path d="M4 11l8-6.5 8 6.5M6 9.5V20h12V9.5" />,
  cake: <><path d="M4.5 20.5h15v-7a2 2 0 00-2-2h-11a2 2 0 00-2 2z" /><path d="M4.5 16c2 0 2-1.5 3.75-1.5S10.25 16 12 16s2-1.5 3.75-1.5S17.75 16 19.5 16M12 11.5V8M12 5.5v-.01" /></>,
  badge: <><circle cx="12" cy="9" r="5" /><path d="M9 13.5L8 20.5l4-2 4 2-1-7" /></>,
  users: <><circle cx="9" cy="8.5" r="3" /><path d="M3.5 19c.6-3 2.8-4.6 5.5-4.6s4.9 1.6 5.5 4.6" /><path d="M15.5 6a3 3 0 010 5.6M17.5 14.6c1.6.6 2.7 2 3 4.4" /></>,
  history: <><path d="M4 12a8 8 0 102.3-5.6L4 8.5" /><path d="M4 4v4.5h4.5M12 8v4.5l3 2" /></>,
  lock: <><rect x="5" y="10.5" width="14" height="9.5" rx="2" /><path d="M8 10.5V8a4 4 0 018 0v2.5" /></>,
  info: <><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5M12 8v.01" /></>,
} satisfies Record<string, ReactNode>;

export type ExtraIconName = keyof typeof PATHS;

export function ExtraIcon({ name, size = 16 }: { name: ExtraIconName; size?: number }) {
  return <PersonSvg size={size}>{PATHS[name]}</PersonSvg>;
}
