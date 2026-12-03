import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/media.css";
import "@/app/styles/photos.css";
import "@/app/styles/uploads.css";

// Termine › Aktivitäten (seit 1.12, Design 53288f050355): die Liste kommt aus dem Fotobereich
// (TimeMarkersView) und braucht dessen Texte und Bereichs-CSS.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="eventActivities">{children}</AreaIntlProvider>;
}
