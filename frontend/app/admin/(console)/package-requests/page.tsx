import { AdminPackageRequests, type AdminPackageRequestList } from "@/components/admin/admin-package-requests";
import { adminIsOwner } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";

// Paket-Anfragen der Organisationen (1.17 B2): Assistent- und Speicherpakete buchen oder ablehnen.
// Lesen alle Admins, entscheiden nur Owner (require_admin_write im Backend).
export default async function AdminPackageRequestsPage() {
  const [list, isOwner] = await Promise.all([
    backendFetchWithSession<AdminPackageRequestList>("/api/admin/package-requests"),
    adminIsOwner(),
  ]);
  return (
    <section className="panel">
      <AdminPackageRequests initialList={list ?? { items: [], open: 0 }} canDecide={isOwner} />
    </section>
  );
}
