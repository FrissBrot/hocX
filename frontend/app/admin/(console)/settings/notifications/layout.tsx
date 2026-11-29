import "@/app/styles/admin-notifications.css";

// Benachrichtigungen & E-Mail: eigenes Bereichs-CSS nur für diese Route laden
// (DESIGN.md Abschnitt 10, scripts/check-css-scopes.py).
export default function NotificationsLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
