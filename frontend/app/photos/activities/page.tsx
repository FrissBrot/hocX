import { redirect } from "next/navigation";

// Die Aktivitätenliste steht seit 1.12 unter Termine (Design 53288f050355); alte Links und
// Lesezeichen führen dorthin. Die Fotos einer Aktivität bleiben unter /photos/activities/[id].
export default function PhotoActivitiesPage() {
  redirect("/events/activities");
}
