import { SVGProps } from "react";

// Symbole der Studio-Arbeitsfläche (Design 45feb388e3e2 «Document Studio Arbeitsfläche»): Werkzeugleiste,
// senkrechte Reiter, Symbolschienen, Zoomleiste, Elementkacheln und Legende der Struktur. 24er-Raster,
// Strich 1.75, runde Enden, `currentColor`, immer `aria-hidden` (Beschriftung trägt der Knopf).

type IconProps = Omit<SVGProps<SVGSVGElement>, "viewBox" | "fill">;

function Icon({ children, size = 18, ...rest }: IconProps & { children: React.ReactNode; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.75} strokeLinecap="round" strokeLinejoin="round" width={size} height={size} aria-hidden="true" focusable="false" {...rest}>
      {children}
    </svg>
  );
}

const PATHS = {
  back: <path d="M15 6l-6 6 6 6" />,
  undo: (
    <>
      <path d="M9 14L4 9l5-5" />
      <path d="M4 9h10.5a5.5 5.5 0 010 11H11" />
    </>
  ),
  redo: (
    <>
      <path d="M15 14l5-5-5-5" />
      <path d="M20 9H9.5a5.5 5.5 0 000 11H13" />
    </>
  ),
  panelLeft: (
    <>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <path d="M9.5 4.5v15" />
    </>
  ),
  panelRight: (
    <>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <path d="M14.5 4.5v15" />
    </>
  ),
  collapseLeft: (
    <>
      <path d="M4.5 4.5v15" />
      <path d="M15 8l-4 4 4 4" />
      <path d="M11 12h8.5" />
    </>
  ),
  collapseRight: (
    <>
      <path d="M19.5 4.5v15" />
      <path d="M9 8l4 4-4 4" />
      <path d="M13 12H4.5" />
    </>
  ),
  more: (
    <>
      <circle cx="5.5" cy="12" r="1" />
      <circle cx="12" cy="12" r="1" />
      <circle cx="18.5" cy="12" r="1" />
    </>
  ),
  download: (
    <>
      <path d="M12 4.5v10" />
      <path d="M8 10.5l4 4 4-4" />
      <path d="M5 19.5h14" />
    </>
  ),
  check: <path d="M5.5 12.5l4 4 9-9" />,
  save: (
    <>
      <path d="M5 4.5h11l3 3v12H5z" />
      <path d="M8 4.5v5h7v-5" />
      <path d="M8 19.5v-6h8v6" />
    </>
  ),
  grip: (
    <>
      <circle cx="9" cy="6.5" r="1" />
      <circle cx="15" cy="6.5" r="1" />
      <circle cx="9" cy="12" r="1" />
      <circle cx="15" cy="12" r="1" />
      <circle cx="9" cy="17.5" r="1" />
      <circle cx="15" cy="17.5" r="1" />
    </>
  ),
  minus: <path d="M6 12h12" />,
  plus: (
    <>
      <path d="M12 6v12" />
      <path d="M6 12h12" />
    </>
  ),
  fitWidth: (
    <>
      <path d="M3.5 12h17" />
      <path d="M7 8.5L3.5 12 7 15.5" />
      <path d="M17 8.5l3.5 3.5-3.5 3.5" />
    </>
  ),
  elements: (
    <>
      <rect x="4" y="4" width="6.5" height="6.5" rx="1.5" />
      <rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5" />
      <rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5" />
      <rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5" />
    </>
  ),
  structure: (
    <>
      <rect x="4" y="3.5" width="7" height="5" rx="1.2" />
      <rect x="13" y="10" width="7" height="4.5" rx="1.2" />
      <rect x="13" y="16" width="7" height="4.5" rx="1.2" />
      <path d="M7.5 8.5v9.7h5.5M7.5 12.2h5.5" />
    </>
  ),
  data: (
    <>
      <ellipse cx="12" cy="6" rx="7" ry="2.6" />
      <path d="M5 6v12c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6V6" />
      <path d="M5 12c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6" />
    </>
  ),
  own: <path d="M12 4l2.4 4.9 5.4.8-3.9 3.8.9 5.4L12 16.4l-4.8 2.5.9-5.4-3.9-3.8 5.4-.8z" />,
  document: (
    <>
      <path d="M14 3.5H7a2 2 0 00-2 2v13a2 2 0 002 2h10a2 2 0 002-2V8.5z" />
      <path d="M14 3.5v5h5" />
    </>
  ),
  sections: (
    <>
      <path d="M9 6.5h10.5M9 12h10.5M9 17.5h10.5" />
      <path d="M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01" />
    </>
  ),
  design: (
    <>
      <path d="M12 3.5a8.5 8.5 0 100 17c1.2 0 1.8-.9 1.4-2l-.3-.8a1.6 1.6 0 011.5-2.2h1.9a3.9 3.9 0 003.9-3.9C20.4 7.2 16.6 3.5 12 3.5z" />
      <circle cx="7.8" cy="11" r="1" />
      <circle cx="10.5" cy="7.3" r="1" />
      <circle cx="15" cy="7.6" r="1" />
    </>
  ),
  chevronDown: <path d="M6 9l6 6 6-6" />,
  chevronRight: <path d="M9 6l6 6-6 6" />,
  // Elementkacheln (nach Knotentyp)
  heading: (
    <>
      <path d="M6 5v14M18 5v14M6 12h12" />
    </>
  ),
  text: <path d="M5 6.5h14M5 10.5h14M5 14.5h14M5 18.5h9" />,
  richText: (
    <>
      <path d="M5 6.5h14M5 10.5h9M5 14.5h14M5 18.5h7" />
      <path d="M17 13l2 2-2 2" />
    </>
  ),
  list: (
    <>
      <path d="M9.5 6.5h10M9.5 12h10M9.5 17.5h10" />
      <circle cx="5" cy="6.5" r="1" />
      <circle cx="5" cy="12" r="1" />
      <circle cx="5" cy="17.5" r="1" />
    </>
  ),
  image: (
    <>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <circle cx="9" cy="10" r="1.6" />
      <path d="M20.5 16l-4.5-4.5L6 19.5" />
    </>
  ),
  table: (
    <>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <path d="M3.5 9.5h17M3.5 14.5h17M10 9.5v10" />
    </>
  ),
  columns: (
    <>
      <rect x="3.5" y="4.5" width="7.5" height="15" rx="1.5" />
      <rect x="13" y="4.5" width="7.5" height="15" rx="1.5" />
    </>
  ),
  divider: (
    <>
      <path d="M4 12h16" />
      <path d="M8 7h8M8 17h8" strokeOpacity={0.5} />
    </>
  ),
  spacer: (
    <>
      <path d="M12 5v14" />
      <path d="M9 8l3-3 3 3M9 16l3 3 3-3" />
      <path d="M5 5h14M5 19h14" />
    </>
  ),
  pageBreak: (
    <>
      <path d="M6 3.5v5h12v-5M6 20.5v-5h12v5" />
      <path d="M3.5 12h2M9 12h2M13 12h2M18.5 12h2" />
    </>
  ),
  toc: (
    <>
      <path d="M5 6.5h9M5 12h9M5 17.5h9" />
      <path d="M18 6.5h1M18 12h1M18 17.5h1" />
    </>
  ),
  qr: (
    <>
      <rect x="4" y="4" width="6" height="6" rx="1" />
      <rect x="14" y="4" width="6" height="6" rx="1" />
      <rect x="4" y="14" width="6" height="6" rx="1" />
      <path d="M14 14h2v2h-2zM18 18h2v2h-2zM14 18h2M18 14h2" />
    </>
  ),
  verify: (
    <>
      <path d="M12 3.5l7 3v5.3c0 4.1-3 7.5-7 8.7-4-1.2-7-4.6-7-8.7V6.5z" />
      <path d="M8.8 12.2l2.2 2.2 4.3-4.4" />
    </>
  ),
  container: <rect x="4" y="4" width="16" height="16" rx="2" strokeDasharray="3 2.5" />,
  headerFooter: (
    <>
      <rect x="4" y="3.5" width="16" height="17" rx="2" />
      <path d="M4 8h16M4 16h16" />
    </>
  ),
  pageNumber: (
    <>
      <path d="M14 3.5H7a2 2 0 00-2 2v13a2 2 0 002 2h10a2 2 0 002-2V8.5z" />
      <path d="M10 13.5l2-1.5v5" />
    </>
  ),
  // Legende der Struktur
  conditional: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M9.7 9.5a2.4 2.4 0 014.6.9c0 1.6-2.3 2-2.3 3.4" />
      <path d="M12 16.8h.01" />
    </>
  ),
  repeat: (
    <>
      <path d="M17 3.5l3 3-3 3" />
      <path d="M4 11.5V10a3.5 3.5 0 013.5-3.5H20" />
      <path d="M7 20.5l-3-3 3-3" />
      <path d="M20 12.5V14a3.5 3.5 0 01-3.5 3.5H4" />
    </>
  ),
  hidden: (
    <>
      <path d="M3.5 12s3-6 8.5-6c1.6 0 3 .5 4.2 1.2M20.5 12s-3 6-8.5 6c-1.6 0-3-.5-4.2-1.2" />
      <path d="M4 20L20 4" />
    </>
  ),
  warning: (
    <>
      <path d="M12 4l8.5 15h-17z" />
      <path d="M12 10v4M12 16.8h.01" />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="10.5" width="14" height="10" rx="2" />
      <path d="M8.5 10.5V7.5a3.5 3.5 0 017 0v3" />
    </>
  ),
  duplicate: (
    <>
      <rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2" />
      <path d="M15.5 8.5V6a2 2 0 00-2-2H6a2 2 0 00-2 2v7.5a2 2 0 002 2h2.5" />
    </>
  ),
  // Kontextleiste am Element (Designer D2): Ausrichtung, Farbe, «Mehr», Ersetzen
  alignLeft: <path d="M4 6h16M4 10h10M4 14h16M4 18h10" />,
  alignCenter: <path d="M4 6h16M7 10h10M4 14h16M7 18h10" />,
  palette: (
    <>
      <path d="M12 3.5a8.5 8.5 0 100 17c1.2 0 1.8-.8 1.8-1.7 0-1.3-1-1.6-1-2.6 0-.9.7-1.5 1.6-1.5h2.2a3.9 3.9 0 003.9-3.9C20.5 6.6 16.7 3.5 12 3.5z" />
      <circle cx="7.5" cy="11" r="1" />
      <circle cx="10" cy="7.5" r="1" />
      <circle cx="14.5" cy="7.5" r="1" />
    </>
  ),
  sliders: (
    <>
      <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
      <circle cx="16" cy="7" r="2" />
      <circle cx="10" cy="17" r="2" />
    </>
  ),
  swap: <path d="M7 7h12l-3-3M17 17H5l3 3" />,
  remove: (
    <>
      <path d="M4.5 7h15M9.5 7V4.5h5V7" />
      <path d="M6.5 7l1 12.5a1.5 1.5 0 001.5 1.5h6a1.5 1.5 0 001.5-1.5l1-12.5" />
    </>
  ),
} as const;

export type StudioIconName = keyof typeof PATHS;

export function StudioIcon({ name, ...rest }: { name: StudioIconName; size?: number } & IconProps) {
  return <Icon {...rest}>{PATHS[name]}</Icon>;
}

/** Symbol einer Elementkachel nach dem Knotentyp des Bibliothekseintrags. */
export function nodeTypeIcon(type: string, role?: string): StudioIconName {
  switch (type) {
    case "text":
      return role === "title" || role === "heading" || role === "subtitle" ? "heading" : "text";
    case "rich_text":
      return "richText";
    case "list":
      return "list";
    case "image":
    case "watermark":
      return "image";
    case "table":
      return "table";
    case "row":
    case "column":
    case "grid":
      return "columns";
    case "divider":
      return "divider";
    case "spacer":
      return "spacer";
    case "page_break":
      return "pageBreak";
    case "toc":
      return "toc";
    case "qr_code":
      return "qr";
    case "verify_note":
      return "verify";
    case "header":
    case "footer":
      return "headerFooter";
    case "page_number":
      return "pageNumber";
    case "metadata":
      return "sections";
    case "data_block":
      return "data";
    case "component_ref":
      return "own";
    default:
      return "container";
  }
}
