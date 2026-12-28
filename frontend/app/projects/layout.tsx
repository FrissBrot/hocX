import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/projects.css";

// Projekte (1.19 P2/P4): Liste, Projektakte; die eingebettete Nachkalkulation braucht die Finanz-Texte und -Stile.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="projects">{children}</AreaIntlProvider>;
}
