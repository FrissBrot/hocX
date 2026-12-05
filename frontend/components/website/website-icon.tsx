// Strich-Icons der Landing Page v3 (24er-Raster, wie im Design «hocX Landing Page v3»). Immer
// dekorativ: der Text steht daneben, deshalb aria-hidden und kein Titel.
const PATHS = {
  doc: "M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5M10 16h5",
  todo: "M5 12.5l4 4L19 7",
  cal: "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4",
  cash: "M3 17l5-5 4 4 8-8M15 8h5v5",
  photo: "M3 20l7-14 4 8 2-3 5 9z",
  server: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01",
  lang: "M20.5 12a8.5 8.5 0 11-17 0 8.5 8.5 0 0117 0zM3.5 12h17M12 3.5c2.3 2.4 3.4 5.2 3.4 8.5s-1.1 6.1-3.4 8.5c-2.3-2.4-3.4-5.2-3.4-8.5s1.1-6.1 3.4-8.5z",
  gift: "M4 11h16v9H4zM3 7h18v4H3zM12 7v13M12 7c-1.5-3-5-3-5-1s3 1 5 1zm0 0c1.5-3 5-3 5-1s-3 1-5 1z",
  users: "M9 11a4 4 0 100-8 4 4 0 000 8zM2 21c.7-3.8 3.5-6 7-6s6.3 2.2 7 6M16 3.5a4 4 0 010 7.5M18 15c2 .6 3.4 2.6 4 6",
  list: "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01",
  search: "M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4",
  key: "M8 12a4 4 0 118 0 4 4 0 01-8 0zM14.8 14.8L20 20M17 17l2-2",
  phone: "M8 3h8v18H8zM11 18h2",
  download: "M12 4v11m0 0l-4-4m4 4l4-4M5 20h14",
  arrow: "M5 12h14M13 6l6 6-6 6",
  check: "M5 12.5l4.5 4.5L19 7.5",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z",
  lock: "M6 11h12v9H6zM9 11V8a3 3 0 016 0v3",
  // hocX Nonprofit (Tätigkeitsbereiche, «nicht berechtigt»)
  tent: "M12 4L3 20h18zM12 4v16M9 20l3-6 3 6",
  heart: "M12 20s-7.5-4.6-7.5-10A4.3 4.3 0 0112 7.3 4.3 4.3 0 0119.5 10c0 5.4-7.5 10-7.5 10z",
  pulse: "M3 12h4l2-5 4 10 2-5h6",
  sport: "M20.5 12a8.5 8.5 0 11-17 0 8.5 8.5 0 0117 0zM5 7.5c3.5 1 5.5 4 5.5 9M19 7.5c-3.5 1-5.5 4-5.5 9",
  music: "M9 18V5l11-2v13M9 18a3 3 0 11-6 0 3 3 0 016 0zM20 16a3 3 0 11-6 0 3 3 0 016 0z",
  leaf: "M5 19c0-8 5-14 15-14 0 10-6 15-14 15M5 19l8-8",
  home: "M4 11l8-7 8 7M6 9.5V20h12V9.5M10 20v-5h4v5",
  cross: "M7 7l10 10M17 7L7 17",
} as const;

export type WebsiteIconName = keyof typeof PATHS;

export function WebsiteIcon({ name, className }: Readonly<{ name: WebsiteIconName; className?: string }>) {
  return (
    <svg className={className ? `ws-icon ${className}` : "ws-icon"} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} />
    </svg>
  );
}
