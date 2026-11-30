import type { Metadata } from "next";

import { AppleProfileLanding } from "@/components/connections/apple-profile-landing";

// Ziel des QR-Codes im Assistenten «Pendenzen in Apple Erinnerungen» (#t=<Einmal-Ticket>). Das Ticket
// steht nur im Fragment (erreicht keinen Server, kein Log); die Seite schickt es per Formular-POST an
// /api/public/caldav-profile; das Backend leitet per 303 auf einen kurzlebigen GET-Download um, worauf
// Safari das Konfigurationsprofil zur Installation anbietet.
// proxy.ts lässt die Route ohne Sitzung durch - das iPhone ist oft nicht angemeldet. Die Seite selbst
// zeigt keine Daten.
export const metadata: Metadata = { robots: { index: false, follow: false }, referrer: "same-origin" };

export default function AppleProfilePage() {
  return <AppleProfileLanding />;
}
