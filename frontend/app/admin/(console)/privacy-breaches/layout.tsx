import "@/app/styles/admin-privacy-breaches.css";

// Datenschutzverletzungen: eigenes Bereichs-CSS nur für /admin/privacy-breaches
// (DESIGN.md Abschnitt 10/11, scripts/check-css-scopes.py).
export default function PrivacyBreachesLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
