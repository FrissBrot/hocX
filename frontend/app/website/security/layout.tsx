import "@/app/styles/website-security.css";

// Eigenes CSS nur für die Sicherheitsseite (Klassen ws-sec-*), die Website-Grundlage kommt aus
// app/website/layout.tsx.
export default function WebsiteSecurityLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
