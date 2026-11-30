import { ConnectionsContent, loadConnections } from "@/components/connections/connections-content";
import { ProfilePage } from "@/components/profile/profile-page";

// «Mein Profil › Verbindungen»: alles, was ausserhalb von hocX mit dem eigenen Konto Daten abruft.
// Die Daten werden sofort angefragt (parallel zum Profilkopf), ConnectionsContent wartet darauf.
export default function Page() {
  const data = loadConnections();
  // Leitet requireSession zum Login um, tut das ProfilePage auch: hier nur «behandelt» markieren.
  data.catch(() => undefined);
  return (
    <ProfilePage section="connections">
      <ConnectionsContent data={data} />
    </ProfilePage>
  );
}
