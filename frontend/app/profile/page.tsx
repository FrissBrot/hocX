import { ProfilePage } from "@/components/profile/profile-page";
import { ProfileAssignments } from "@/components/profile/profile-assignments";

export default function Page() {
  return (
    <ProfilePage section="profile">
      <ProfileAssignments />
    </ProfilePage>
  );
}
