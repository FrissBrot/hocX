import "@/app/styles/admin-legal.css";

// Rechtliches der Konsole: eigenes Bereichs-CSS nur für /admin/legal laden
// (DESIGN.md Abschnitt 10, scripts/check-css-scopes.py).
export default function LegalLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
