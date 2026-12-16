import { ProfilePage } from "@/components/profile/profile-page";
import { ProfileAssignments } from "@/components/profile/profile-assignments";

// «Mein Profil › Angaben» als eigener Bildschirm auf dem Smartphone (1.11); am Computer wie /profile.
// Darunter die eigenen Funktionen und Zuweisungen (1.17, P3).
export default function Page() {
  return (
    <ProfilePage section="profile" account>
      <ProfileAssignments />
    </ProfilePage>
  );
}
