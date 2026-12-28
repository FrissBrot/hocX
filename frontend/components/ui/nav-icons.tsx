import { SVGProps } from "react";

export type NavIconKey =
  | "dashboard"
  | "protocols"
  | "todos"
  | "agenda"
  | "fines"
  | "finances"
  | "statistics"
  | "lists"
  | "participants"
  | "partners"
  | "events"
  | "projects"
  | "projectTypes"
  | "submissions"
  | "files"
  | "photos"
  | "video"
  | "share"
  | "templates"
  | "elements"
  | "cycles"
  | "users"
  | "documents"
  | "studio"
  | "tenant"
  | "activity"
  | "tools"
  | "storage"
  | "search"
  | "plug"
  | "globe"
  | "building"
  | "gauge"
  | "shield"
  | "link"
  | "spark"
  | "assistant"
  | "history"
  | "lock"
  // Zeiterfassung (1.19 P7): Meine Zeit (Uhr mit Haken), Einstellungen › Zeit (Uhr mit Reglern)
  | "time"
  | "timeSettings";

type IconProps = Omit<SVGProps<SVGSVGElement>, "viewBox" | "fill">;

function Icon({ children, ...rest }: IconProps & { children: React.ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      width={18}
      height={18}
      aria-hidden="true"
      {...rest}
    >
      {children}
    </svg>
  );
}

const ICONS: Record<NavIconKey, (props: IconProps) => React.ReactElement> = {
  dashboard: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="3.5" width="7.5" height="7.5" rx="1.5" />
      <rect x="13" y="3.5" width="7.5" height="7.5" rx="1.5" />
      <rect x="3.5" y="13" width="7.5" height="7.5" rx="1.5" />
      <rect x="13" y="13" width="7.5" height="7.5" rx="1.5" />
    </Icon>
  ),
  protocols: (props) => (
    <Icon {...props}>
      <rect x="5" y="4" width="14" height="17" rx="2" />
      <path d="M9 3.2h6v2.6a1 1 0 01-1 1h-4a1 1 0 01-1-1V3.2z" />
      <path d="M8.5 11h7M8.5 14.5h7M8.5 18h4.5" />
    </Icon>
  ),
  todos: (props) => (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M8.2 12.3l2.6 2.6 5-5.2" />
    </Icon>
  ),
  agenda: (props) => (
    <Icon {...props}>
      <path d="M4.5 6.5a2 2 0 012-2h11a2 2 0 012 2v8a2 2 0 01-2 2H11l-4 3.3v-3.3h-.5a2 2 0 01-2-2v-8z" />
      <path d="M8.5 9h7M8.5 12.2h4.5" />
    </Icon>
  ),
  fines: (props) => (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5v5.2" />
      <circle cx="12" cy="16.2" r="0.9" fill="currentColor" stroke="none" />
    </Icon>
  ),
  finances: (props) => (
    <Icon {...props}>
      <rect x="3" y="6.5" width="18" height="12.5" rx="2" />
      <path d="M3 10.2h18" />
      <circle cx="16.5" cy="14.3" r="1.15" fill="currentColor" stroke="none" />
    </Icon>
  ),
  statistics: (props) => (
    <Icon {...props}>
      <rect x="4" y="12.5" width="3.2" height="7.5" rx="0.8" />
      <rect x="10.4" y="7.5" width="3.2" height="12.5" rx="0.8" />
      <rect x="16.8" y="4" width="3.2" height="16" rx="0.8" />
    </Icon>
  ),
  lists: (props) => (
    <Icon {...props}>
      <path d="M9 6.5h11M9 12h11M9 17.5h11" />
      <circle cx="4.3" cy="6.5" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="4.3" cy="12" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="4.3" cy="17.5" r="1.1" fill="currentColor" stroke="none" />
    </Icon>
  ),
  participants: (props) => (
    <Icon {...props}>
      <circle cx="9" cy="8.2" r="3.2" />
      <path d="M3.3 19.8c0-3.4 2.6-6.1 5.7-6.1s5.7 2.7 5.7 6.1" />
      <path d="M15.8 9a2.9 2.9 0 010 5.7" />
      <path d="M14.8 14.1c2.6 0.5 4.6 2.7 4.6 5.7" />
    </Icon>
  ),
  partners: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="7.5" width="17" height="12" rx="2" />
      <path d="M8.5 7.5V5.5a1.5 1.5 0 011.5-1.5h4a1.5 1.5 0 011.5 1.5v2" />
      <path d="M3.5 12.5h17" />
      <path d="M10.5 12.5v1.5h3v-1.5" />
    </Icon>
  ),
  // Projekte (1.19): Mappe mit Reitern
  projects: (props) => (
    <Icon {...props}>
      <path d="M3.5 7.5a2 2 0 012-2h4l2 2h7a2 2 0 012 2v8a2 2 0 01-2 2h-13a2 2 0 01-2-2z" />
      <path d="M8 13h8" />
      <path d="M8 16h5" />
    </Icon>
  ),
  // Projektarten (1.19): Mappe mit Zahnrad-Punkt
  projectTypes: (props) => (
    <Icon {...props}>
      <path d="M3.5 7.5a2 2 0 012-2h4l2 2h7a2 2 0 012 2v3" />
      <path d="M3.5 7.5v9a2 2 0 002 2h6" />
      <circle cx="17" cy="17" r="2.5" />
      <path d="M17 13v1.5M17 19.5V21M13 17h1.5M19.5 17H21" />
    </Icon>
  ),
  events: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="5" width="17" height="16" rx="2" />
      <path d="M3.5 10h17M8 3v4M16 3v4" />
    </Icon>
  ),
  submissions: (props) => (
    <Icon {...props}>
      <path d="M12 3.2v10.2" />
      <path d="M8.4 9.8L12 13.4l3.6-3.6" />
      <path d="M4 15.2v3a2 2 0 002 2h12a2 2 0 002-2v-3" />
    </Icon>
  ),
  files: (props) => (
    <Icon {...props}>
      <path d="M14 3.5H7.5a2 2 0 00-2 2v13a2 2 0 002 2h9a2 2 0 002-2V8l-4.5-4.5z" />
      <path d="M14 3.5V8h4.5" />
      <path d="M9 13h6M9 16.5h6" />
    </Icon>
  ),
  photos: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <circle cx="8.7" cy="9.7" r="1.7" fill="currentColor" stroke="none" />
      <path d="M4.5 16.8l4.9-5.2a1.4 1.4 0 012.05-.03l2.4 2.55a1.4 1.4 0 002.03-.02l3.15-3.33" />
    </Icon>
  ),
  video: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="6" width="12.5" height="12" rx="2" />
      <path d="M16 10.4l4.5-2.6v8.4L16 13.6" />
      <path d="M8.6 9.6v4.8l3.8-2.4-3.8-2.4z" />
    </Icon>
  ),
  share: (props) => (
    <Icon {...props}>
      <circle cx="6" cy="12" r="2.4" />
      <circle cx="17.5" cy="5.5" r="2.4" />
      <circle cx="17.5" cy="18.5" r="2.4" />
      <path d="M8.1 10.8l7.4-3.9M8.1 13.2l7.4 3.9" />
    </Icon>
  ),
  templates: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="3.5" width="17" height="17" rx="2" />
      <path d="M3.5 9h17M9 9v11.5" />
    </Icon>
  ),
  elements: (props) => (
    <Icon {...props}>
      <path d="M5.5 4.5h4.6v1.9a1.4 1.4 0 002.8 0V4.5h4.6a1 1 0 011 1v4.6h-1.9a1.4 1.4 0 000 2.8h1.9v4.6a1 1 0 01-1 1h-4.6v-1.9a1.4 1.4 0 00-2.8 0v1.9H5.5a1 1 0 01-1-1v-4.6h1.9a1.4 1.4 0 000-2.8H4.5V5.5a1 1 0 011-1z" />
    </Icon>
  ),
  cycles: (props) => (
    <Icon {...props}>
      <path d="M4.3 12a7.7 7.7 0 0113.6-4.9l1.8 1.9" />
      <path d="M19.7 5.6v3.8h-3.8" />
      <path d="M19.7 12a7.7 7.7 0 01-13.6 4.9l-1.8-1.9" />
      <path d="M4.3 18.4v-3.8h3.8" />
    </Icon>
  ),
  users: (props) => (
    <Icon {...props}>
      <circle cx="12" cy="8" r="3.6" />
      <path d="M5 20.5c0-3.9 3.1-7 7-7s7 3.1 7 7" />
    </Icon>
  ),
  documents: (props) => (
    <Icon {...props}>
      <path d="M7 3h6.5L18 7.5V20a1 1 0 01-1 1H7a1 1 0 01-1-1V4a1 1 0 011-1z" />
      <path d="M13.5 3v4.2a0.8 0.8 0 00.8.8H18" />
      <path d="M9 13.2h6M9 16.6h6" />
    </Icon>
  ),
  studio: (props) => (
    <Icon {...props}>
      <path d="M12 3.5a8.5 8.5 0 100 17c1 0 1.7-.7 1.7-1.6 0-.5-.2-.9-.5-1.2-.3-.3-.5-.7-.5-1.2 0-.9.8-1.6 1.7-1.6h2a4.1 4.1 0 004.1-4.1C20.5 6.9 16.7 3.5 12 3.5z" />
      <circle cx="7.6" cy="11.4" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="9.9" cy="7.6" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="14.3" cy="7.6" r="1.1" fill="currentColor" stroke="none" />
    </Icon>
  ),
  tenant: (props) => (
    <Icon {...props}>
      <circle cx="12" cy="12" r="2.9" />
      <path d="M12 3.3v2.3M12 18.4v2.3M4.6 4.6l1.6 1.6M17.8 17.8l1.6 1.6M3.3 12h2.3M18.4 12h2.3M4.6 19.4l1.6-1.6M17.8 6.2l1.6-1.6" />
    </Icon>
  ),
  activity: (props) => (
    <Icon {...props}>
      <path d="M3 12.5h3.4l2-5.4 3.2 10.8 2.4-8.4 1.6 3h5.4" />
    </Icon>
  ),
  tools: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="9.5" width="17" height="10" rx="2" />
      <path d="M8 9.5V7a2 2 0 012-2h4a2 2 0 012 2v2.5" />
      <path d="M3.5 14h17" />
    </Icon>
  ),
  storage: (props) => (
    <Icon {...props}>
      <path d="M4 6.2c0-1.5 3.6-2.7 8-2.7s8 1.2 8 2.7-3.6 2.7-8 2.7-8-1.2-8-2.7z" />
      <path d="M4 6.2v5.8c0 1.5 3.6 2.7 8 2.7s8-1.2 8-2.7V6.2" />
      <path d="M4 12v5.8c0 1.5 3.6 2.7 8 2.7s8-1.2 8-2.7V12" />
    </Icon>
  ),
  // Eigene Symbole je Einstellungs-Menüpunkt (Design c4b6e59fe9a5 «Einstellungen Symbole»)
  search: (props) => (
    <Icon {...props}>
      <circle cx="10.5" cy="10.5" r="6.8" />
      <path d="M20.5 20.5l-5.1-5.1" />
      <path d="M7.8 10.5h5.4" />
    </Icon>
  ),
  plug: (props) => (
    <Icon {...props}>
      <path d="M9 3.5v4M15 3.5v4" />
      <path d="M6.5 7.5h11v3.2a5.5 5.5 0 01-11 0z" />
      <path d="M12 16.2v4.3" />
    </Icon>
  ),
  globe: (props) => (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M3.5 12h17" />
      <path d="M12 3.5c2.4 2.4 3.6 5.2 3.6 8.5s-1.2 6.1-3.6 8.5c-2.4-2.4-3.6-5.2-3.6-8.5s1.2-6.1 3.6-8.5z" />
    </Icon>
  ),
  building: (props) => (
    <Icon {...props}>
      <path d="M5 20.5V5a1.5 1.5 0 011.5-1.5h7A1.5 1.5 0 0115 5v15.5" />
      <path d="M15 9.5h3a1.5 1.5 0 011.5 1.5v9.5" />
      <path d="M3.5 20.5h17" />
      <path d="M8.5 7.5h3M8.5 11h3M8.5 14.5h3" />
    </Icon>
  ),
  gauge: (props) => (
    <Icon {...props}>
      <path d="M4.6 17.5a8 8 0 1114.8 0" />
      <path d="M12 13.5l3.6-3.6" />
      <circle cx="12" cy="13.5" r="1.2" fill="currentColor" stroke="none" />
    </Icon>
  ),
  shield: (props) => (
    <Icon {...props}>
      <path d="M12 3.5l7 2.8v5.4c0 4.3-2.9 7.6-7 8.8-4.1-1.2-7-4.5-7-8.8V6.3z" />
      <path d="M9 12l2.1 2.1 3.9-4" />
    </Icon>
  ),
  link: (props) => (
    <Icon {...props}>
      <path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1" />
      <path d="M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1" />
    </Icon>
  ),
  spark: (props) => (
    <Icon {...props}>
      <path d="M11 4l1.8 4.9 4.9 1.8-4.9 1.8L11 17.4l-1.8-4.9-4.9-1.8 4.9-1.8z" />
      <path d="M18 15.5v4M16 17.5h4" />
    </Icon>
  ),
  // KI-Assistent (1.16): Sprechblase mit Fragezeichen
  assistant: (props) => (
    <Icon {...props}>
      <path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-7l-4 3.5V16H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z" />
      <path d="M10 9.2a2 2 0 1 1 2.6 1.9c-.4.1-.6.5-.6.9v.3M12 13.8v.2" />
    </Icon>
  ),
  history: (props) => (
    <Icon {...props}>
      <path d="M4.3 12a7.7 7.7 0 102.3-5.5L4.5 8.6" />
      <path d="M4.5 4.5v4.1h4.1" />
      <path d="M12 8v4.3l2.8 1.8" />
    </Icon>
  ),
  lock: (props) => (
    <Icon {...props}>
      <rect x="5" y="10.5" width="14" height="10" rx="2" />
      <path d="M8 10.5V8a4 4 0 018 0v2.5" />
      <path d="M12 14.5v2.5" />
    </Icon>
  ),
  time: (props) => (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 1.8" />
      <path d="M15.5 18.5l1.6 1.6 3.2-3.4" />
    </Icon>
  ),
  timeSettings: (props) => (
    <Icon {...props}>
      <path d="M19.8 10.5A8 8 0 1010.5 19.8" />
      <path d="M11.5 7.5V11.5l2.5 1.5" />
      <path d="M15 16h6M15 19.5h6" />
      <circle cx="17.5" cy="16" r="1.2" />
      <circle cx="19" cy="19.5" r="1.2" />
    </Icon>
  ),
};

export function NavIcon({ name, ...rest }: { name: NavIconKey } & IconProps) {
  const Component = ICONS[name];
  return <Component {...rest} />;
}
