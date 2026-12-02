import { Suspense } from "react";

import { AdminPrivacyBreaches } from "@/components/admin/admin-privacy-breaches";

// Verzeichnis der Datenschutzverletzungen (1.10, nur Owner): Filter und geöffneter Eintrag stehen in
// der URL (useSearchParams braucht eine Suspense-Grenze).
export default function AdminPrivacyBreachesPage() {
  return (
    <Suspense fallback={null}>
      <AdminPrivacyBreaches />
    </Suspense>
  );
}
