// Strich-Icons der Profilseite (Pfade aus dem Design «hocX Benutzerprofil»), rein dekorativ.
const PATHS = {
  user: "M15.5 8a3.5 3.5 0 11-7 0 3.5 3.5 0 017 0zM5 20c.7-3.6 3.5-5.8 7-5.8s6.3 2.2 7 5.8",
  bell: "M6 16.5V11a6 6 0 0112 0v5.5l1.5 2h-15zM10 20.5a2 2 0 004 0",
  shield: "M12 3l7.5 3v5.5c0 4.6-3.1 8.1-7.5 9.5-4.4-1.4-7.5-4.9-7.5-9.5V6zM9 12l2 2 4-4",
  data: "M4 6c0-1.4 3.6-2.5 8-2.5s8 1.1 8 2.5-3.6 2.5-8 2.5S4 7.4 4 6zM4 6v12c0 1.4 3.6 2.5 8 2.5s8-1.1 8-2.5V6M4 12c0 1.4 3.6 2.5 8 2.5s8-1.1 8-2.5",
  key: "M14.5 9.5a4 4 0 11-8 0 4 4 0 018 0zM13.3 12.3L20 19M17 16l2-2",
  laptop: "M5 5h14v10H5zM2.5 19h19",
  logout: "M15 4h4v16h-4M10 8l-4 4 4 4M6 12h10",
  download: "M12 4v11m0 0l-4-4m4 4 4-4M5 20h14",
  calendar: "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4",
  check: "M5 12.5l4 4L19 7",
  file: "M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5M10 16h5",
  link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1",
} as const;

export type ProfileIconName = keyof typeof PATHS;

export function ProfileIcon({ name, size = 16, className }: { name: ProfileIconName; size?: number; className?: string }) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
