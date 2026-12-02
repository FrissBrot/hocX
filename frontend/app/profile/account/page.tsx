import { ProfilePage } from "@/components/profile/profile-page";

// «Mein Profil › Angaben» als eigener Bildschirm auf dem Smartphone (1.11); am Computer wie /profile.
export default function Page() {
  return <ProfilePage section="profile" account />;
}
