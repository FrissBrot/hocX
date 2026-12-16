import { SVGProps } from "react";

export type ActionIconKey = "edit" | "delete" | "close" | "add" | "copy" | "upload" | "download" | "link" | "hide" | "postpone" | "lock" | "list" | "grid" | "history" | "chevronDown" | "chevronRight" | "device" | "folder" | "reverse" | "protocol" | "task" | "calendar" | "check" | "eyedropper" | "image" | "receipt" | "people";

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
      width={16}
      height={16}
      aria-hidden="true"
      {...rest}
    >
      {children}
    </svg>
  );
}

const ICONS: Record<ActionIconKey, (props: IconProps) => React.ReactElement> = {
  // Verlauf, Hinzufügen-Menü der Ablage (Design 53288f050355)
  history: (props) => (
    <Icon {...props}>
      {/* Gleiche Form wie nav-icons «history» (Design c4b6e59fe9a5 «Einstellungen Symbole») */}
      <path d="M4.3 12a7.7 7.7 0 102.3-5.5L4.5 8.6" />
      <path d="M4.5 4.5v4.1h4.1" />
      <path d="M12 8v4.3l2.8 1.8" />
    </Icon>
  ),
  // Block «Personen anzeigen» (1.17, P4)
  people: (props) => (
    <Icon {...props}>
      <circle cx="9" cy="8" r="3.2" />
      <path d="M3.5 19a5.5 5.5 0 0111 0" />
      <path d="M15.5 5.2a3 3 0 010 5.6" />
      <path d="M17.5 14a5 5 0 013 5" />
    </Icon>
  ),
  chevronDown: (props) => (
    <Icon {...props}>
      <path d="m6 9 6 6 6-6" />
    </Icon>
  ),
  // Widgets «Meine Pendenzen» / «Termine & Fristen» (Design 6accd39c2348): Sprung, Quelle, leer
  chevronRight: (props) => (
    <Icon {...props}>
      <path d="M9 6l6 6-6 6" />
    </Icon>
  ),
  protocol: (props) => (
    <Icon {...props}>
      <rect x="5" y="4" width="14" height="17" rx="2" />
      <path d="M9 3.2h6v2.6a1 1 0 0 1-1 1h-4a1 1 0 0 1-1-1V3.2z" />
      <path d="M8.5 11h7M8.5 14.5h7M8.5 18h4.5" />
    </Icon>
  ),
  task: (props) => (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M8.2 12.3l2.6 2.6 5-5.2" />
    </Icon>
  ),
  calendar: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="5" width="17" height="16" rx="2" />
      <path d="M3.5 10h17M8 3v4M16 3v4" />
    </Icon>
  ),
  check: (props) => (
    <Icon strokeWidth={3} {...props}>
      <path d="M5 12.5l4.2 4.2L19 7" />
    </Icon>
  ),
  device: (props) => (
    <Icon {...props}>
      <path d="M4 5h16v11H4zM8 20h8M12 16v4" />
    </Icon>
  ),
  folder: (props) => (
    <Icon {...props}>
      <path d="M3 6h6l2 2h10v11H3z" />
    </Icon>
  ),
  list: (props) => (
    <Icon {...props}>
      <path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01" />
    </Icon>
  ),
  grid: (props) => (
    <Icon {...props}>
      <path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z" />
    </Icon>
  ),
  edit: (props) => (
    <Icon {...props}>
      <path d="M4 20h4.2L18.4 9.8a2 2 0 0 0 0-2.8l-1.4-1.4a2 2 0 0 0-2.8 0L4 15.8V20z" />
      <path d="M13.5 6.5l4 4" />
    </Icon>
  ),
  delete: (props) => (
    <Icon {...props}>
      <path d="M5 7h14" />
      <path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
      <path d="M7 7l1 13a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1l1-13" />
      <path d="M10 11v6M14 11v6" />
    </Icon>
  ),
  close: (props) => (
    <Icon {...props}>
      <path d="M6 6l12 12M18 6L6 18" />
    </Icon>
  ),
  add: (props) => (
    <Icon {...props}>
      <path d="M12 5v14M5 12h14" />
    </Icon>
  ),
  // Beleg an einer Buchung (1.16): Quittung mit gezacktem Rand
  receipt: (props) => (
    <Icon {...props}>
      <path d="M6 3.5h12v17l-2-1.3-2 1.3-2-1.3-2 1.3-2-1.3-2 1.3z" />
      <path d="M9 8h6M9 11.5h6M9 15h3.5" />
    </Icon>
  ),
  upload: (props) => (
    <Icon {...props}>
      <path d="M12 15V4M7.5 8.5L12 4l4.5 4.5" />
      <path d="M5 19h14" />
    </Icon>
  ),
  download: (props) => (
    <Icon {...props}>
      <path d="M12 4v11M7.5 10.5L12 15l4.5-4.5" />
      <path d="M5 19h14" />
    </Icon>
  ),
  link: (props) => (
    <Icon {...props}>
      <path d="M9.5 14.5l5-5" />
      <path d="M8 11l-2 2a3.5 3.5 0 0 0 5 5l2-2M16 13l2-2a3.5 3.5 0 0 0-5-5l-2 2" />
    </Icon>
  ),
  hide: (props) => (
    <Icon {...props}>
      <path d="M3 3l18 18" />
      <path d="M10.6 6.1A9.8 9.8 0 0 1 12 6c5 0 8.5 4.2 9.5 6-.4.8-1.3 2-2.5 3.2M6.6 6.6C4.6 7.9 3.2 9.8 2.5 12c1 1.8 4.5 6 9.5 6 1.6 0 3-.4 4.3-1.1" />
      <path d="M9.9 9.9a3 3 0 0 0 4.2 4.2" />
    </Icon>
  ),
  // Vertagen: Pfeil nach vorn über einen Bogen (auf später verschieben)
  postpone: (props) => (
    <Icon {...props}>
      <path d="M4 17a8 8 0 0 1 14-5.3" />
      <path d="M19 6v5.5h-5.5" />
    </Icon>
  ),
  copy: (props) => (
    <Icon {...props}>
      <rect x="8" y="8" width="12" height="12" rx="2" />
      <path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1" />
    </Icon>
  ),
  // Farbe vom Bildschirm aufnehmen (Farbwähler, 1.13)
  eyedropper: (props) => (
    <Icon {...props}>
      <path d="M14.5 6.5l3 3" />
      <path d="M16 5l1.6-1.6a2 2 0 0 1 2.8 2.8L18.8 7.8l.7.7-1.4 1.4-4.2-4.2 1.4-1.4.7.7z" />
      <path d="M13.5 8.5L5.6 16.4 5 19l2.6-.6 7.9-7.9" />
    </Icon>
  ),
  // Farbe aus dem Logo/Bild wählen (Farbwähler, 1.13)
  image: (props) => (
    <Icon {...props}>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <circle cx="9" cy="10" r="1.6" />
      <path d="M20.5 15.5l-5-5-9 9" />
    </Icon>
  ),
  lock: (props) => (
    <Icon {...props}>
      <rect x="5" y="11" width="14" height="10" rx="2" />
      <path d="M8 11V7a4 4 0 0 1 8 0v4" />
    </Icon>
  ),
  // Storno (Gegenbuchung, 1.13): Pfeil zurück
  reverse: (props) => (
    <Icon {...props}>
      <path d="M9 14 4 9l5-5" />
      <path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11" />
    </Icon>
  ),
};

export function ActionIcon({ name, ...rest }: { name: ActionIconKey } & IconProps) {
  const Component = ICONS[name];
  return <Component {...rest} />;
}
