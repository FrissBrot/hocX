import "@/app/styles/website-roadmap.css";

// Eigenes CSS nur für die Roadmap (Klassen ws-rm-*), die Website-Grundlage kommt aus
// app/website/layout.tsx.
export default function WebsiteRoadmapLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
