import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/time.css";

// Zeiterfassung (1.19 P7): «Meine Zeit», Freigaben, Auswertung
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="time">{children}</AreaIntlProvider>;
}
