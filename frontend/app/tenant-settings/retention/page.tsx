import { redirect } from "next/navigation";

// Die Aufbewahrung ist seit 1.10 ein Bereich der Seite «Datenschutz» (Design 2026-11-30); alte Links
// und Lesezeichen landen dort im passenden Bereich.
export default function TenantRetentionPage() {
  redirect("/tenant-settings/privacy?tab=retention");
}
