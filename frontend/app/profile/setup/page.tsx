import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import { ProfilePage } from "@/components/profile/profile-page";
import { SetupOverview } from "@/components/setup/setup-overview";
import "@/app/styles/setup-overview.css";

// «Mein Profil › Einrichtung» (1.11): die persönlichen Schritte (zweiter Faktor, Kalender,
// Benachrichtigungen …) für Konten ohne settings.manage; Admins sehen sie in den Einstellungen.
export default function Page() {
  return (
    <ProfilePage section="setup">
      <AreaIntlProvider area="profileSetup">
        <SetupOverview personal />
      </AreaIntlProvider>
    </ProfilePage>
  );
}
