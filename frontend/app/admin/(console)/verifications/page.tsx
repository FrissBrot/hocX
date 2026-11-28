import { AdminVerificationRequests, type AdminVerificationRequest, type VerificationCounts } from "@/components/admin/admin-identity-verification";
import { backendFetchWithSession } from "@/lib/api/server";

export default async function AdminVerificationsPage() {
  const [requests, counts] = await Promise.all([
    backendFetchWithSession<AdminVerificationRequest[]>("/api/admin/identity-verification-requests?status=pending"),
    backendFetchWithSession<VerificationCounts>("/api/admin/identity-verification-requests/counts"),
  ]);

  return (
    <>
      <section className="panel">
        <AdminVerificationRequests initialRequests={requests ?? []} initialCounts={counts ?? null} />
      </section>
    </>
  );
}
