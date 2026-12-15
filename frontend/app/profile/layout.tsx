import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/profile.css";
import "@/app/styles/password-pair.css";

// «Mein Profil» (Design «hocX Benutzerprofil»): Texte stehen in den globalen Namespaces
// settings/security/nav; dazu die Kontaktdaten unter «Angaben» (1.17, lib/i18n/message-scopes.ts).
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="profile">{children}</AreaIntlProvider>;
}
